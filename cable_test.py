#!/usr/bin/env python3
"""
MiniFuse 1 導線測試工具 (Output -> 導線 -> Input loopback)

用法：
  python cable_test.py devices                 列出音訊裝置
  python cable_test.py level                   播 1 kHz 測試音，檢查輸入電平（調 Gain 用）
  python cable_test.py record  <名稱>          量測一條線（預設重複 3 次）
  python cable_test.py wiggle  <名稱>          搖線測試：播 20 秒長音，期間搖動接頭找接觸不良
  python cable_test.py compare <名稱A> <名稱B>  比對兩條線
  python cable_test.py delete  <名稱...>        刪除量測資料（移到垃圾桶）
  python cable_test.py selftest                不用硬體，用模擬資料驗證分析流程

所有結果存在 results/<名稱>/ 底下。
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy import signal
import soundfile as sf

FS = 48000
LEVEL_DBFS = -6.0           # 測試訊號電平（正弦波峰值，dBFS），可用 --level 調整
TONE_HZ = 1000.0
SWEEP_F1, SWEEP_F2 = 10.0, 23000.0   # 比分析頻帶寬，避免邊緣失準
BAND = (20.0, 20000.0)
if getattr(sys, "frozen", False):        # 打包成 .app 時，結果存到「文件/CableTester」
    RESULTS = Path.home() / "Documents" / "CableTester" / "results"
else:
    RESULTS = Path(__file__).resolve().parent / "results"


# ----------------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------------
def db(x):
    return 20.0 * np.log10(np.maximum(np.abs(x), 1e-20))


def db_pow(p):
    return 10.0 * np.log10(np.maximum(p, 1e-30))


def rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def fade(x, n):
    w = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, n))
    x = x.copy()
    x[:n] *= w
    x[-n:] *= w[::-1]
    return x


# ----------------------------------------------------------------------------
# 測試訊號
# ----------------------------------------------------------------------------
def make_stimulus(fs=FS):
    """回傳 (訊號, 區段表)。區段：靜音(量底噪) / 1 kHz(電平、THD) / 對數掃頻(頻響)"""
    amp = 10 ** (LEVEL_DBFS / 20)
    parts, segs = [], {}

    def add(name, x):
        start = sum(len(p) for p in parts)
        parts.append(x)
        segs[name] = (start, start + len(x))

    add("pre", np.zeros(int(0.5 * fs)))
    add("silence", np.zeros(int(2.0 * fs)))
    t = np.arange(int(3.0 * fs)) / fs
    add("tone", fade(amp * np.sin(2 * np.pi * TONE_HZ * t), int(0.01 * fs)))
    add("gap", np.zeros(int(0.5 * fs)))
    T = 6.0
    t = np.arange(int(T * fs)) / fs
    k = np.log(SWEEP_F2 / SWEEP_F1)
    sweep = amp * np.sin(2 * np.pi * SWEEP_F1 * T / k * (np.exp(t * k / T) - 1))
    add("sweep", fade(sweep, int(0.005 * fs)))
    add("post", np.zeros(int(1.0 * fs)))
    return np.concatenate(parts).astype(np.float32), segs


# ----------------------------------------------------------------------------
# 對齊
# ----------------------------------------------------------------------------
def find_delay(ref, rec, max_lag):
    """rec 相對 ref 的延遲（樣本數，含小數）。"""
    c = signal.correlate(rec, ref, mode="full", method="fft")
    zero = len(ref) - 1
    lo, hi = zero - max_lag, zero + max_lag
    lo = max(lo, 1)
    hi = min(hi, len(c) - 2)
    i = lo + int(np.argmax(np.abs(c[lo:hi + 1])))
    y0, y1, y2 = np.abs(c[i - 1]), np.abs(c[i]), np.abs(c[i + 1])
    denom = y0 - 2 * y1 + y2
    frac = 0.5 * (y0 - y2) / denom if denom != 0 else 0.0
    return (i - zero) + frac


def frac_shift(x, d):
    """把 x 往前移 d 個樣本（可為小數），FFT 相位旋轉。"""
    n = len(x)
    nfft = int(2 ** np.ceil(np.log2(n * 2)))
    X = np.fft.rfft(x, nfft)
    f = np.fft.rfftfreq(nfft)
    y = np.fft.irfft(X * np.exp(2j * np.pi * f * d), nfft)
    return y[:n]


# ----------------------------------------------------------------------------
# 分析
# ----------------------------------------------------------------------------
def smooth_fr(freqs, power, centers, frac_oct=6):
    """分數倍頻程平滑（功率平均）。"""
    cs = np.concatenate([[0.0], np.cumsum(power)])
    half = 2 ** (1 / (2 * frac_oct))
    out = np.empty(len(centers))
    for i, fc in enumerate(centers):
        a = np.searchsorted(freqs, fc / half)
        b = max(np.searchsorted(freqs, fc * half), a + 1)
        out[i] = (cs[b] - cs[a]) / (b - a)
    return out


FR_FREQS = np.geomspace(BAND[0], BAND[1], 240)


def analyze(rec, stim, segs, fs=FS):
    """分析一次錄音。回傳 dict（含數值與繪圖用陣列）。"""
    rec = np.asarray(rec, dtype=np.float64)
    stim = np.asarray(stim, dtype=np.float64)
    r = {}
    r["peak_dbfs"] = float(db(np.max(np.abs(rec))))

    delay = find_delay(stim, rec, max_lag=int(1.0 * fs))
    r["latency_samples"] = float(delay)
    r["latency_ms"] = float(delay / fs * 1000)
    y = frac_shift(rec, delay)          # 對齊到刺激訊號
    y = np.concatenate([y, np.zeros(max(0, len(stim) - len(y)))])[:len(stim)]

    # --- 底噪 ---
    s0, s1 = segs["silence"]
    nz = y[s0 + int(0.3 * fs): s1 - int(0.2 * fs)]
    nz = nz - np.mean(nz)
    sos = signal.butter(4, BAND, btype="bandpass", fs=fs, output="sos")
    nz_bp = signal.sosfiltfilt(sos, nz)
    r["noise_dbfs"] = float(db(rms(nz_bp) * np.sqrt(2)))       # 以正弦波滿刻度為 0 dBFS
    f_n, p_n = signal.welch(nz, fs, nperseg=16384, scaling="spectrum")
    r["_noise_f"], r["_noise_p"] = f_n, p_n

    def tone_level(f0):
        m = (f_n > f0 - 3) & (f_n < f0 + 3)
        return float(db_pow(2 * np.max(p_n[m])))

    r["hum60_dbfs"] = max(tone_level(60), tone_level(120), tone_level(180))
    r["hum50_dbfs"] = max(tone_level(50), tone_level(100), tone_level(150))

    # --- 1 kHz：電平、THD、THD+N ---
    t0, t1 = segs["tone"]
    seg = y[t0 + int(0.5 * fs): t0 + int(2.5 * fs)]
    n = len(seg)
    r["tone_dbfs"] = float(db(rms(seg) * np.sqrt(2)))
    r["gain_db"] = r["tone_dbfs"] - LEVEL_DBFS
    w = signal.windows.blackmanharris(n)
    P = np.abs(np.fft.rfft(seg * w)) ** 2
    fbin = int(round(TONE_HZ * n / fs))
    L = 5

    def band_pow(c):
        return float(np.sum(P[max(c - L, 0): c + L + 1]))

    p1 = band_pow(fbin)
    harms = [band_pow(k * fbin) for k in range(2, 11) if k * TONE_HZ < BAND[1]]
    r["thd_pct"] = float(100 * np.sqrt(sum(harms) / p1))
    r["thd_db"] = float(db_pow(sum(harms) / p1))
    lo, hi = int(BAND[0] * n / fs), int(BAND[1] * n / fs)
    mask = np.zeros_like(P, dtype=bool)
    mask[lo:hi] = True
    mask[fbin - 3 * L: fbin + 3 * L + 1] = False
    r["thdn_db"] = float(db_pow(np.sum(P[mask]) / p1))
    r["thdn_pct"] = float(100 * 10 ** (r["thdn_db"] / 20))
    r["snr_db"] = r["tone_dbfs"] - r["noise_dbfs"]

    # --- 掃頻：頻率響應 ---
    w0, w1 = segs["sweep"]
    w1 = min(w1 + int(0.3 * fs), len(stim))
    x_s, y_s = stim[w0:w1], y[w0:w1]
    nfft = int(2 ** np.ceil(np.log2(len(x_s))))
    X, Y = np.fft.rfft(x_s, nfft), np.fft.rfft(y_s, nfft)
    f = np.fft.rfftfreq(nfft, 1 / fs)
    eps = 1e-6 * np.max(np.abs(X)) ** 2
    H = Y * np.conj(X) / (np.abs(X) ** 2 + eps)
    fr = db_pow(smooth_fr(f, np.abs(H) ** 2, FR_FREQS))
    r["_fr_db"] = fr
    ref = float(np.interp(np.log(TONE_HZ), np.log(FR_FREQS), fr))
    r["_fr_rel"] = fr - ref
    m = (FR_FREQS >= 20) & (FR_FREQS <= 20000)
    r["fr_dev_db"] = float(np.max(np.abs(r["_fr_rel"][m])))
    r["fr_at_20_db"] = float(r["_fr_rel"][0])
    r["fr_at_20k_db"] = float(r["_fr_rel"][-1])

    r["_aligned"] = y
    return r


def public(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


# ----------------------------------------------------------------------------
# 音訊 I/O
# ----------------------------------------------------------------------------
def pick_device(name_hint):
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if name_hint.lower() in d["name"].lower() and d["max_input_channels"] > 0 \
                and d["max_output_channels"] > 0:
            return i
    sys.exit(f"找不到名稱含 '{name_hint}' 的輸入/輸出裝置。用 `devices` 指令查看。")


def playrec(x, args):
    import sounddevice as sd
    dev = pick_device(args.device)
    pad = np.zeros(int(1.2 * FS), dtype=np.float32)   # 留時間給延遲（實測約 260 ms）
    out = np.concatenate([x, pad])[:, None]
    y = sd.playrec(out, samplerate=FS, device=dev,
                   input_mapping=[args.in_ch], output_mapping=[args.out_ch],
                   dtype="float32", blocking=True)
    return y[:, 0]


# ----------------------------------------------------------------------------
# 指令
# ----------------------------------------------------------------------------
def fmt_metrics(m):
    return (f"  輸入電平 (1 kHz) : {m['tone_dbfs']:7.2f} dBFS   (增益 {m['gain_db']:+.2f} dB)\n"
            f"  底噪 (20–20k)    : {m['noise_dbfs']:7.2f} dBFS\n"
            f"  訊噪比 SNR       : {m['snr_db']:7.2f} dB\n"
            f"  THD  (1 kHz)     : {m['thd_pct']:.4f} %  ({m['thd_db']:.1f} dB)\n"
            f"  THD+N(1 kHz)     : {m['thdn_pct']:.4f} %  ({m['thdn_db']:.1f} dB)\n"
            f"  60 Hz 系哼聲     : {m['hum60_dbfs']:7.1f} dBFS\n"
            f"  頻響偏差 20–20k  : ±{m['fr_dev_db']:.3f} dB  (20 Hz {m['fr_at_20_db']:+.3f}, 20 kHz {m['fr_at_20k_db']:+.3f})\n"
            f"  延遲             : {m['latency_ms']:.2f} ms\n"
            f"  峰值             : {m['peak_dbfs']:7.2f} dBFS")


def sanity_warnings(m):
    w = []
    if m["peak_dbfs"] > -0.5:
        w.append("⚠️  輸入削波 (clipping)！請調低 MiniFuse 的 Input Gain 或 Output 音量旋鈕後重測。")
    if m["tone_dbfs"] < -50:
        w.append("⚠️  幾乎沒收到訊號：檢查線有沒有接好、Output/Input 聲道、INST 是否關閉、音量旋鈕是否轉到 0。")
    elif m["tone_dbfs"] < -30:
        w.append("ℹ️  收到的電平偏低，可以把 Input Gain 調高一點（目標約 -18 ~ -6 dBFS）。")
    return w


def cmd_devices(args):
    import sounddevice as sd
    print(sd.query_devices())


def cmd_level(args):
    amp = 10 ** (LEVEL_DBFS / 20)
    t = np.arange(int(1.5 * FS)) / FS
    x = fade(amp * np.sin(2 * np.pi * TONE_HZ * t), 480).astype(np.float32)
    print(f"播放 1 kHz @ {LEVEL_DBFS} dBFS ...")
    y = playrec(x, args)
    seg = y[int(0.6 * FS): int(1.4 * FS)]
    lvl = db(rms(seg) * np.sqrt(2))
    pk = db(np.max(np.abs(y)))
    print(f"輸入電平: {lvl:.2f} dBFS   峰值: {pk:.2f} dBFS")
    for s in sanity_warnings({"peak_dbfs": pk, "tone_dbfs": lvl}):
        print(s)
    if -18 <= lvl <= -3 and pk < -0.5:
        print("✅ 電平 OK。之後量測請不要再轉動任何旋鈕。")
    return lvl, pk


def cmd_record(args):
    stim, segs = make_stimulus()
    outdir = RESULTS / args.name
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("run*.wav"):          # 重錄時清掉舊資料，避免混進分析
        old.unlink()
    sf.write(outdir / "stimulus.wav", stim, FS, subtype="FLOAT")
    runs = []
    for k in range(1, args.repeats + 1):
        print(f"[{args.name}] 第 {k}/{args.repeats} 次量測（{len(stim) / FS:.1f} 秒）...")
        y = playrec(stim, args)
        sf.write(outdir / f"run{k}.wav", y, FS, subtype="FLOAT")
        r = analyze(y, stim, segs)
        runs.append(r)
        for s in sanity_warnings(r):
            print(s)
        if r["peak_dbfs"] > -0.5 or r["tone_dbfs"] < -50:
            sys.exit("量測中止。")
    summary = summarize(runs)
    meta = {"name": args.name, "fs": FS, "level_dbfs": LEVEL_DBFS, "out_ch": args.out_ch,
            "in_ch": args.in_ch, "device": args.device, "repeats": args.repeats,
            "summary": summary, "runs": [public(r) for r in runs]}
    (outdir / "metrics.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    print(f"\n=== {args.name} 結果（{args.repeats} 次平均） ===")
    print(fmt_metrics(summary))
    if args.repeats > 1:
        print(f"  重複性 (run 間頻響最大差): {summary['repeat_fr_db']:.4f} dB, "
              f"電平差 {summary['repeat_gain_db']:.4f} dB")
    fig = plot_single(args.name, runs, outdir / "report.png")
    print(f"\n已存檔: {outdir}")
    return fig


def summarize(runs):
    keys = [k for k in public(runs[0]) if isinstance(runs[0][k], float)]
    s = {k: float(np.mean([r[k] for r in runs])) for k in keys}
    frs = np.array([r["_fr_db"] for r in runs])
    gains = np.array([r["gain_db"] for r in runs])
    s["repeat_fr_db"] = float(np.max(np.ptp(frs - frs[:, [np.argmin(np.abs(FR_FREQS - 1000))]], axis=0))) \
        if len(runs) > 1 else 0.0
    s["repeat_gain_db"] = float(np.ptp(gains)) if len(runs) > 1 else 0.0
    return s


def load_cable(name):
    d = RESULTS / name
    if not (d / "metrics.json").exists():
        sys.exit(f"找不到 {d}/metrics.json，請先執行: record {name}")
    global LEVEL_DBFS
    LEVEL_DBFS = json.loads((d / "metrics.json").read_text()).get("level_dbfs", LEVEL_DBFS)
    stim, segs = make_stimulus()
    wavs = sorted(d.glob("run*.wav"))
    runs = [analyze(sf.read(w)[0], stim, segs) for w in wavs]
    return runs, stim, segs


def delete_cable(name):
    """把一條線的量測資料（含相關比對圖）移到 macOS 垃圾桶，回傳移動的檔案清單。"""
    import shutil
    import time
    trash = Path.home() / ".Trash"
    targets = []
    d = RESULTS / name
    if d.is_dir():
        targets.append(d)
    for png in RESULTS.glob("compare_*_vs_*.png"):
        a, _, b = png.stem[len("compare_"):].partition("_vs_")
        if name in (a, b):
            targets.append(png)
    stamp = time.strftime("%H%M%S")
    moved = []
    for t in targets:
        dest = trash / f"CableTest_{t.stem}_{stamp}{t.suffix}"
        shutil.move(str(t), str(dest))
        moved.append(t.name)
    return moved


def cmd_delete(args):
    for name in args.names:
        if not (RESULTS / name).is_dir():
            print(f"找不到 {name}，略過。")
            continue
        if input(f"確定刪除「{name}」？(y/N) ").strip().lower() != "y":
            continue
        print(f"已移到垃圾桶: {', '.join(delete_cable(name))}")


def null_test(a, b, stim, segs):
    """a, b 為已對齊的錄音。再做次樣本對齊 + 增益匹配後相減，回傳殘差相對 a 的 dB。"""
    s0 = segs["tone"][0]
    s1 = segs["sweep"][1]
    d = find_delay(a[s0:s1], b[s0:s1], max_lag=16)
    b2 = frac_shift(b, d)
    A, B = a[s0:s1], b2[s0:s1]
    g = float(np.dot(A, B) / np.dot(B, B))
    res = A - g * B
    return float(db(rms(res) / rms(A))), res


def cmd_compare(args):
    ra, stim, segs = load_cable(args.a)
    lv_a = LEVEL_DBFS
    rb, _, _ = load_cable(args.b)
    if abs(lv_a - LEVEL_DBFS) > 0.01:
        print(f"⚠️  兩條線的測試電平不同（{lv_a} vs {LEVEL_DBFS} dBFS），"
              "失真與 SNR 不能直接比，建議用同一個 --level 重測。")
        stim, segs = make_stimulus()
    sa, sb = summarize(ra), summarize(rb)

    same_level = abs(lv_a - LEVEL_DBFS) <= 0.01
    rows = [("增益 Out→In (dB)", "gain_db", 0.1),
            ("底噪 (dBFS)", "noise_dbfs", 3.0),
            ("SNR (dB)", "snr_db", 3.0),
            ("THD (dB)", "thd_db", 3.0),
            ("THD+N (dB)", "thdn_db", 3.0),
            ("60Hz 哼聲 (dBFS)", "hum60_dbfs", 6.0),
            ("頻響偏差 (±dB)", "fr_dev_db", 0.1),
            ("延遲 (ms)", "latency_ms", 0.05)]
    print(f"\n{'項目':<18}{args.a:>14}{args.b:>14}{'差 (A-B)':>12}")
    print("-" * 58)
    flags = []
    for label, k, thr in rows:
        diff = sa[k] - sb[k]
        level_dependent = k in ("snr_db", "thd_db", "thdn_db")
        mark = "  ←" if abs(diff) > thr and (same_level or not level_dependent) else ""
        if mark:
            flags.append((label, diff))
        print(f"{label:<18}{sa[k]:>14.3f}{sb[k]:>14.3f}{diff:>+12.3f}{mark}")

    # 頻響差
    fa = np.mean([r["_fr_rel"] for r in ra], axis=0)
    fb = np.mean([r["_fr_rel"] for r in rb], axis=0)
    frd = fa - fb
    max_frd = float(np.max(np.abs(frd)))
    rep = max(sa["repeat_fr_db"], sb["repeat_fr_db"])
    print(f"\n頻響差 (以 1 kHz 對齊) 最大: {max_frd:.4f} dB   "
          f"(單條線重複量測誤差: {rep:.4f} dB)")

    # Null test
    nab, res = null_test(ra[0]["_aligned"], rb[0]["_aligned"], stim, segs)
    print(f"Null test  {args.a} vs {args.b}: {nab:.1f} dB")
    base = []
    for name, rr in ((args.a, ra), (args.b, rb)):
        if len(rr) > 1:
            n, _ = null_test(rr[0]["_aligned"], rr[1]["_aligned"], stim, segs)
            base.append(n)
            print(f"Null test  {name} run1 vs run2（基準）: {n:.1f} dB")

    # 結論
    print("\n=== 結論 ===")
    issues = []
    if flags:
        for label, diff in flags:
            issues.append(f"{label} 差 {diff:+.3f}")
    if max_frd > max(0.1, 3 * rep):
        issues.append(f"頻響最大差 {max_frd:.3f} dB（超過量測誤差）")
    if base and nab > max(base) + 6:
        issues.append(f"Null 殘差 {nab:.1f} dB 明顯高於基準 {max(base):.1f} dB")
    if not issues:
        print("✅ 兩條線在量測誤差範圍內沒有可量測的差別。")
    else:
        print("兩條線有可量測的差別：")
        for s in issues:
            print("  • " + s)
        if any("增益" in s for s in issues):
            print("  （提示：增益差也可能是兩次量測之間旋鈕被動到，或接頭接觸電阻不同。重插一次再測可確認。）")
        if abs(nab) < 40 or max_frd > 1.0 or any("底噪" in s or "哼聲" in s for s in issues):
            print("  ⚠️  差異已達可能聽得出的程度，建議搭配 wiggle 測試檢查接頭。")
        else:
            print("  這些差異非常小，一般聽不出來。")

    out = RESULTS / f"compare_{args.a}_vs_{args.b}.png"
    fig = plot_compare(args.a, args.b, ra, rb, frd, out)
    print(f"\n比對圖: {out}")
    return fig


def cmd_wiggle(args):
    amp = 10 ** (LEVEL_DBFS / 20)
    T = args.seconds
    t = np.arange(int((T + 1.0) * FS)) / FS
    x = fade(amp * np.sin(2 * np.pi * TONE_HZ * t), 480).astype(np.float32)
    print(f"播放 1 kHz 長音 {T:.0f} 秒 —— 開始後請輕輕搖動/扭轉兩端接頭和線材 ...")
    y = playrec(x, args).astype(np.float64)
    outdir = RESULTS / args.name
    outdir.mkdir(parents=True, exist_ok=True)
    sf.write(outdir / "wiggle.wav", y, FS, subtype="FLOAT")
    return analyze_wiggle(y, args.name, outdir / "wiggle.png", tone_sec=len(x) / FS)


def analyze_wiggle(y, name, png, tone_sec=None):
    blk = int(0.01 * FS)
    # 找長音實際開始的位置（系統延遲約數百 ms），只分析長音播放期間
    nb_all = len(y) // blk
    env_all = db(np.sqrt(np.mean(y[:nb_all * blk].reshape(nb_all, blk) ** 2, axis=1)) * np.sqrt(2))
    onset = int(np.argmax(env_all > env_all.max() - 30)) * blk
    if tone_sec is None:
        tone_sec = (len(y) - int(1.2 * FS)) / FS          # cmd_wiggle 的長音長度 = 錄音 - 尾端留白
    a0 = onset + int(0.3 * FS)
    a1 = min(onset + int((tone_sec - 0.3) * FS), len(y))
    # 拿掉 1 kHz 與諧波後的殘差 → 爆音/雜訊（整段先濾波，避免濾波器起始暫態被當成爆音）
    sos = signal.butter(8, 3000, btype="highpass", fs=FS, output="sos")
    b, a = signal.iirnotch(TONE_HZ, 30, FS)
    resid_all = signal.sosfilt(sos, signal.lfilter(b, a, y))
    nb = (a1 - a0) // blk
    seg = y[a0:a0 + nb * blk]
    resid = resid_all[a0:a0 + nb * blk]
    env = db(np.sqrt(np.mean(seg.reshape(nb, blk) ** 2, axis=1)) * np.sqrt(2))
    med = float(np.median(env))
    renv = db(np.sqrt(np.mean(resid.reshape(nb, blk) ** 2, axis=1)) * np.sqrt(2))
    rmed = float(np.median(renv))
    drops = env < med - 1.0
    crackle = renv > rmed + 20
    print(f"\n=== {name} 搖線測試 ===")
    print(f"  平均電平 {med:.2f} dBFS，最低 {env.min():.2f} dBFS（掉 {med - env.min():.2f} dB）")
    print(f"  電平掉落 >1 dB 的時間: {drops.sum() * 10} ms")
    print(f"  爆音/雜訊事件 (殘差 > 中位數 +20 dB): {crackle.sum()} 個 10ms 區塊，"
          f"最大殘差 {renv.max():.1f} dBFS（平時 {rmed:.1f}）")
    if med < -50:
        print("⚠️  幾乎沒收到訊號，請檢查連接。")
    elif drops.sum() == 0 and crackle.sum() == 0:
        print("✅ 搖線過程中沒有斷訊或爆音，接頭接觸良好。")
    else:
        print("⚠️  偵測到斷訊或爆音，接頭/焊點可能接觸不良。看 wiggle.png 找出發生的時間點。")
    tt = np.arange(nb) * 0.01
    fig = _fig(11, 6)
    ax = fig.subplots(2, 1, sharex=True)
    ax[0].plot(tt, env, lw=0.8)
    ax[0].axhline(med - 1, color="r", ls="--", lw=0.7)
    ax[0].set_ylabel("1 kHz level (dBFS)")
    ax[0].set_title(f"Wiggle test: {name}")
    ax[1].plot(tt, renv, lw=0.8, color="tab:orange")
    ax[1].axhline(rmed + 20, color="r", ls="--", lw=0.7)
    ax[1].set_ylabel("Residual >3k (dBFS)")
    ax[1].set_xlabel("Time (s)")
    for a_ in ax:
        a_.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(png, dpi=120)
    print(f"  圖: {png}")
    return fig


# ----------------------------------------------------------------------------
# 繪圖
# ----------------------------------------------------------------------------
def _fig(w, h):
    """不經過 pyplot 建圖，背景執行緒安全，也能嵌進 GUI。"""
    from matplotlib.figure import Figure
    return Figure(figsize=(w, h))


FREQ_MAJOR = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000]


def _freq_axis(ax, lo=20, hi=20000):
    """頻率軸：20 / 50 / 100 / 200 / 500 / 1k / 2k / 5k / 10k / 20k 標示，中間加細格線。"""
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullFormatter, AutoMinorLocator
    ax.set_xscale("log")
    ax.set_xlim(lo, hi)
    minor = [m * d for d in (10, 100, 1000, 10000) for m in range(1, 10)
             if lo <= m * d <= hi and m * d not in FREQ_MAJOR]
    ax.xaxis.set_major_locator(FixedLocator([f for f in FREQ_MAJOR if lo <= f <= hi]))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1000:g}k" if v >= 1000 else f"{v:g}"))
    ax.xaxis.set_minor_locator(FixedLocator(minor))
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.yaxis.set_minor_locator(AutoMinorLocator())
    ax.grid(which="major", alpha=0.45)
    ax.grid(which="minor", alpha=0.15)
    ax.set_xlabel("Frequency (Hz)")


def plot_single(name, runs, png):
    fig = _fig(14, 5)
    ax = fig.subplots(1, 2)
    for i, r in enumerate(runs):
        ax[0].semilogx(FR_FREQS, r["_fr_rel"], lw=1, label=f"run{i + 1}")
        ax[1].semilogx(r["_noise_f"][1:], db_pow(2 * r["_noise_p"][1:]), lw=0.7, label=f"run{i + 1}")
    ax[0].set_title(f"{name}: frequency response (rel. 1 kHz)")
    ax[0].set_ylabel("dB")
    lim = max(0.5, max(np.max(np.abs(r["_fr_rel"])) for r in runs) * 1.2)
    ax[0].set_ylim(-lim, lim)
    ax[1].set_title(f"{name}: noise spectrum (silence)")
    ax[1].set_ylabel("dBFS")
    for a in ax:
        _freq_axis(a)
        a.legend()
    fig.tight_layout()
    fig.savefig(png, dpi=120)
    return fig


def plot_compare(na, nb, ra, rb, frd, png):
    fig = _fig(18, 5.2)
    ax = fig.subplots(1, 3)
    fa = np.mean([r["_fr_rel"] for r in ra], axis=0)
    fb = np.mean([r["_fr_rel"] for r in rb], axis=0)
    ax[0].semilogx(FR_FREQS, fa, label=na)
    ax[0].semilogx(FR_FREQS, fb, label=nb, ls="--")
    lim = max(0.5, np.max(np.abs(np.concatenate([fa, fb]))) * 1.2)
    ax[0].set_ylim(-lim, lim)
    ax[0].set_title("Frequency response (rel. 1 kHz)")
    ax[1].semilogx(FR_FREQS, frd, color="tab:red")
    l2 = max(0.1, np.max(np.abs(frd)) * 1.3)
    ax[1].set_ylim(-l2, l2)
    ax[1].set_title(f"Difference {na} - {nb} (dB)")
    for r, lab, ls in ((ra[0], na, "-"), (rb[0], nb, "--")):
        ax[2].semilogx(r["_noise_f"][1:], db_pow(2 * r["_noise_p"][1:]), lw=0.7, ls=ls, label=lab)
    ax[2].set_title("Noise spectrum (dBFS)")
    ax[0].set_ylabel("dB")
    ax[1].set_ylabel("dB")
    ax[2].set_ylabel("dBFS")
    for a in ax:
        _freq_axis(a)
    ax[0].legend()
    ax[2].legend()
    fig.tight_layout()
    fig.savefig(png, dpi=120)
    return fig


# ----------------------------------------------------------------------------
# 自我測試（無硬體）
# ----------------------------------------------------------------------------
def simulate(stim, delay, gain_db, noise_dbfs, lp_hz, hum_dbfs, seed):
    rng = np.random.default_rng(seed)
    x = np.concatenate([np.zeros(int(delay)), stim, np.zeros(int(0.6 * FS))]).astype(np.float64)
    x = frac_shift(x, -(delay - int(delay)))
    if lp_hz:
        x = signal.sosfilt(signal.butter(1, lp_hz, fs=FS, output="sos"), x)
    x = x * 10 ** (gain_db / 20)
    x = x + 0.001 * x ** 2                                        # 一點點二次諧波失真
    t = np.arange(len(x)) / FS
    x += 10 ** (hum_dbfs / 20) * np.sin(2 * np.pi * 60 * t)
    x += rng.normal(0, 10 ** (noise_dbfs / 20) / np.sqrt(2), len(x))
    return x.astype(np.float32)


def cmd_selftest(args):
    global RESULTS
    import tempfile
    RESULTS = Path(tempfile.mkdtemp()) / "results"
    stim, segs = make_stimulus()
    specs = {"good": dict(gain_db=-2.0, noise_dbfs=-100, lp_hz=None, hum_dbfs=-130),
             "bad": dict(gain_db=-2.4, noise_dbfs=-85, lp_hz=12000, hum_dbfs=-80)}
    for name, sp in specs.items():
        d = RESULTS / name
        d.mkdir(parents=True)
        runs = []
        for k in range(1, 4):
            y = simulate(stim, 123.3, seed=k + 10 * len(name), **sp)
            sf.write(d / f"run{k}.wav", y, FS, subtype="FLOAT")
            runs.append(analyze(y, stim, segs))
        s = summarize(runs)
        (d / "metrics.json").write_text(json.dumps({"summary": s}))
        print(f"\n--- 模擬 {name} ---")
        print(fmt_metrics(s))
        plot_single(name, runs, d / "report.png")
    args.a, args.b = "good", "bad"
    cmd_compare(args)
    print(f"\n(selftest 輸出位置: {RESULTS})")


# ----------------------------------------------------------------------------
def main():
    global LEVEL_DBFS
    p = argparse.ArgumentParser(description="MiniFuse 1 導線測試")
    p.add_argument("--device", default="MiniFuse", help="裝置名稱關鍵字 (預設 MiniFuse)")
    p.add_argument("--out-ch", type=int, default=1, help="輸出聲道 (1=L, 2=R)")
    p.add_argument("--in-ch", type=int, default=1, help="輸入聲道 (預設 1)")
    p.add_argument("--level", type=float, default=LEVEL_DBFS,
                   help=f"測試訊號電平 dBFS (預設 {LEVEL_DBFS}，最大 0)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("devices")
    sub.add_parser("level")
    r = sub.add_parser("record")
    r.add_argument("name")
    r.add_argument("--repeats", type=int, default=3)
    w = sub.add_parser("wiggle")
    w.add_argument("name")
    w.add_argument("--seconds", type=float, default=20)
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    sub.add_parser("selftest")
    dl = sub.add_parser("delete")
    dl.add_argument("names", nargs="+")
    args = p.parse_args()
    if args.level > 0:
        sys.exit("--level 不能大於 0 dBFS")
    LEVEL_DBFS = args.level
    {"devices": cmd_devices, "level": cmd_level, "record": cmd_record, "wiggle": cmd_wiggle,
     "compare": cmd_compare, "selftest": cmd_selftest, "delete": cmd_delete}[args.cmd](args)


if __name__ == "__main__":
    main()
