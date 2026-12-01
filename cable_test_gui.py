#!/usr/bin/env python3
"""MiniFuse 1 導線測試 — GUI 版（量測/分析邏輯都在 cable_test.py）"""
import os
import queue
import subprocess
import sys
import threading
import traceback
import types

import matplotlib
matplotlib.use("TkAgg")
import tkinter as tk
from tkinter import ttk, messagebox
from tkinter.scrolledtext import ScrolledText
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

import cable_test as ct


class QueueWriter:
    """把 print 輸出轉到 GUI 紀錄視窗。"""
    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(("log", s))

    def flush(self):
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("導線測試 Cable Tester")
        self.geometry("1400x820")
        self.minsize(1100, 680)
        self.q = queue.Queue()
        self.busy = False
        self.stop_flag = threading.Event()
        self.canvas = self.toolbar = None
        self._wrap_playrec()
        self._build()
        self._load_devices()
        self._refresh_cables()
        self.after(50, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ UI
    def _build(self):
        left = ttk.Frame(self, padding=10)
        left.pack(side="left", fill="y")
        right = ttk.Frame(self, padding=(0, 10, 10, 10))
        right.pack(side="left", fill="both", expand=True)
        self.buttons = []

        # 裝置設定
        f = ttk.LabelFrame(left, text="裝置設定", padding=8)
        f.pack(fill="x", pady=(0, 8))
        ttk.Label(f, text="音訊介面").grid(row=0, column=0, sticky="w")
        self.dev_var = tk.StringVar()
        self.dev_box = ttk.Combobox(f, textvariable=self.dev_var, state="readonly", width=24)
        self.dev_box.grid(row=0, column=1, columnspan=3, sticky="ew", pady=2)
        ttk.Label(f, text="輸出聲道").grid(row=1, column=0, sticky="w")
        self.out_var = tk.IntVar(value=1)
        ttk.Spinbox(f, from_=1, to=8, textvariable=self.out_var, width=4).grid(row=1, column=1, sticky="w")
        ttk.Label(f, text="輸入聲道").grid(row=1, column=2, sticky="e")
        self.in_var = tk.IntVar(value=1)
        ttk.Spinbox(f, from_=1, to=8, textvariable=self.in_var, width=4).grid(row=1, column=3, sticky="w")
        ttk.Label(f, text="測試電平 (dBFS)").grid(row=2, column=0, columnspan=2, sticky="w")
        self.level_var = tk.DoubleVar(value=ct.LEVEL_DBFS)
        ttk.Spinbox(f, from_=-40, to=0, increment=1, textvariable=self.level_var, width=6) \
            .grid(row=2, column=2, columnspan=2, sticky="w", pady=2)
        ttk.Label(f, text="⚠ 請關閉 Direct Monitor、INST、48V", foreground="#b35c00") \
            .grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))

        # 1. 電平檢查
        f = ttk.LabelFrame(left, text="1. 電平檢查", padding=8)
        f.pack(fill="x", pady=(0, 8))
        self._btn(f, "播放測試音", self.do_level).pack(fill="x")
        self.meter = tk.Canvas(f, width=280, height=22, highlightthickness=0, bg="#2b2b2b")
        self.meter.pack(fill="x", pady=(6, 2))
        self.level_lbl = ttk.Label(f, text="目標：綠色區間 (-18 ~ -3 dBFS)")
        self.level_lbl.pack(anchor="w")
        self._draw_meter(None)

        # 2. 量測
        f = ttk.LabelFrame(left, text="2. 量測導線", padding=8)
        f.pack(fill="x", pady=(0, 8))
        ttk.Label(f, text="名稱").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(value="cableA")
        ttk.Entry(f, textvariable=self.name_var, width=16).grid(row=0, column=1, sticky="ew")
        ttk.Label(f, text="重複次數").grid(row=1, column=0, sticky="w")
        self.rep_var = tk.IntVar(value=3)
        ttk.Spinbox(f, from_=1, to=10, textvariable=self.rep_var, width=4).grid(row=1, column=1, sticky="w", pady=2)
        self._btn(f, "開始量測", self.do_record).grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Separator(f).grid(row=3, column=0, columnspan=2, sticky="ew", pady=8)
        ttk.Label(f, text="搖線秒數").grid(row=4, column=0, sticky="w")
        self.sec_var = tk.IntVar(value=20)
        ttk.Spinbox(f, from_=5, to=120, textvariable=self.sec_var, width=4).grid(row=4, column=1, sticky="w")
        self._btn(f, "搖線測試（找接觸不良）", self.do_wiggle).grid(row=5, column=0, columnspan=2,
                                                          sticky="ew", pady=(4, 0))
        f.columnconfigure(1, weight=1)

        # 3. 已量測 / 比對
        f = ttk.LabelFrame(left, text="3. 已量測的導線", padding=8)
        f.pack(fill="both", expand=True)
        self.cable_list = tk.Listbox(f, height=6, exportselection=False, selectmode="extended")
        self.cable_list.pack(fill="both", expand=True)
        self.cable_list.bind("<Double-Button-1>", lambda e: self.do_view())
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        self._btn(row, "查看", self.do_view).pack(side="left", expand=True, fill="x")
        self._btn(row, "重新整理", self._refresh_cables).pack(side="left", expand=True, fill="x")
        self._btn(row, "開啟資料夾", self._open_folder).pack(side="left", expand=True, fill="x")
        self._btn(row, "刪除", self.do_delete).pack(side="left", expand=True, fill="x")
        self.cable_list.bind("<BackSpace>", lambda e: self.do_delete())
        self.cable_list.bind("<Delete>", lambda e: self.do_delete())
        g = ttk.Frame(f)
        g.pack(fill="x", pady=(4, 0))
        ttk.Label(g, text="A").grid(row=0, column=0)
        self.a_var, self.b_var = tk.StringVar(), tk.StringVar()
        self.a_box = ttk.Combobox(g, textvariable=self.a_var, state="readonly", width=12)
        self.a_box.grid(row=0, column=1, sticky="ew", padx=2)
        ttk.Label(g, text="B").grid(row=0, column=2)
        self.b_box = ttk.Combobox(g, textvariable=self.b_var, state="readonly", width=12)
        self.b_box.grid(row=0, column=3, sticky="ew", padx=2)
        g.columnconfigure(1, weight=1)
        g.columnconfigure(3, weight=1)
        self._btn(f, "比對 A / B", self.do_compare).pack(fill="x", pady=(4, 0))

        # 狀態列
        st = ttk.Frame(left)
        st.pack(fill="x", pady=(8, 0))
        self.prog = ttk.Progressbar(st, mode="indeterminate", length=150)
        self.prog.pack(side="left", fill="x", expand=True)
        self.stop_btn = ttk.Button(st, text="停止", command=self.do_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(6, 0))
        self.status = ttk.Label(left, text="就緒")
        self.status.pack(anchor="w", pady=(4, 0))

        # 右側：圖表 + 紀錄
        pw = ttk.PanedWindow(right, orient="vertical")
        pw.pack(fill="both", expand=True)
        self.plot_frame = ttk.Frame(pw)
        log_frame = ttk.Frame(pw)
        pw.add(self.plot_frame, weight=3)
        pw.add(log_frame, weight=2)
        self.placeholder = ttk.Label(self.plot_frame, text="量測或比對後，圖表會顯示在這裡",
                                     anchor="center", foreground="gray")
        self.placeholder.pack(fill="both", expand=True)
        bar = ttk.Frame(log_frame)
        bar.pack(fill="x", pady=(4, 2))
        ttk.Label(bar, text="紀錄（可選取複製，⌘C / ⌘A，或按右鍵）").pack(side="left")
        ttk.Button(bar, text="清除", command=self._log_clear).pack(side="right")
        ttk.Button(bar, text="儲存…", command=self._log_save).pack(side="right", padx=(0, 4))
        ttk.Button(bar, text="複製全部", command=self._log_copy_all).pack(side="right", padx=(0, 4))
        ttk.Button(bar, text="複製選取", command=self._log_copy_sel).pack(side="right", padx=(0, 4))
        self.log = ScrolledText(log_frame, font=("Menlo", 12), wrap="none", height=12)
        self.log.pack(fill="both", expand=True)
        self.log.tag_config("ok", foreground="#1e8e3e")
        self.log.tag_config("warn", foreground="#c5221f")
        self._make_log_readonly()

    # ---------------------------------------------------------- 紀錄區
    def _make_log_readonly(self):
        """可以選取、複製、捲動，但不能打字修改。"""
        t = self.log
        nav = {"Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next",
               "Shift_L", "Shift_R", "Meta_L", "Meta_R", "Control_L", "Control_R", "Alt_L", "Alt_R"}
        t.bind("<Key>", lambda e: None if e.keysym in nav else "break")
        for mod in ("Command", "Control"):
            t.bind(f"<{mod}-c>", lambda e: (self._log_copy_sel(), "break")[1])
            t.bind(f"<{mod}-a>", lambda e: (self._log_select_all(), "break")[1])
        for ev in ("<<Paste>>", "<<Cut>>", "<<Clear>>", "<<PasteSelection>>"):
            t.bind(ev, lambda e: "break")
        menu = tk.Menu(t, tearoff=0)
        menu.add_command(label="複製", command=self._log_copy_sel)
        menu.add_command(label="全選", command=self._log_select_all)
        menu.add_command(label="複製全部", command=self._log_copy_all)
        menu.add_separator()
        menu.add_command(label="儲存成文字檔…", command=self._log_save)
        menu.add_command(label="清除紀錄", command=self._log_clear)

        def popup(e):
            t.focus_set()
            menu.tk_popup(e.x_root, e.y_root)
            return "break"
        for ev in ("<Button-2>", "<Button-3>", "<Control-Button-1>"):
            t.bind(ev, popup)

    def _to_clipboard(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()

    def _log_copy_sel(self):
        try:
            text = self.log.get("sel.first", "sel.last")
        except tk.TclError:
            self.status.config(text="沒有選取文字")
            return
        self._to_clipboard(text)
        self.status.config(text=f"已複製 {len(text)} 個字元")

    def _log_copy_all(self):
        text = self.log.get("1.0", "end-1c")
        self._to_clipboard(text)
        self.status.config(text="已複製全部紀錄")

    def _log_select_all(self):
        self.log.tag_add("sel", "1.0", "end-1c")

    def _log_clear(self):
        self.log.delete("1.0", "end")

    def _log_save(self):
        from tkinter import filedialog
        import time
        path = filedialog.asksaveasfilename(
            title="儲存紀錄", defaultextension=".txt", initialdir=str(ct.RESULTS),
            initialfile=f"log_{time.strftime('%Y%m%d_%H%M%S')}.txt",
            filetypes=[("文字檔", "*.txt")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log.get("1.0", "end-1c"))
            self.status.config(text=f"已儲存：{os.path.basename(path)}")

    def _btn(self, parent, text, cmd):
        b = ttk.Button(parent, text=text, command=cmd)
        self.buttons.append(b)
        return b

    def _draw_meter(self, lvl, peak=None):
        c = self.meter
        c.update_idletasks()
        w, h = max(c.winfo_width(), 280), 22
        c.delete("all")
        x = lambda d: (d + 60) / 60 * w
        c.create_rectangle(x(-18), 0, x(-3), h, fill="#24452b", width=0)
        if lvl is not None:
            color = "#d93025" if (peak or lvl) > -0.5 else ("#34a853" if -18 <= lvl <= -3 else "#f9ab00")
            c.create_rectangle(0, 4, x(max(lvl, -60)), h - 4, fill=color, width=0)
        for d in (-48, -36, -24, -12, 0):
            c.create_line(x(d), h - 5, x(d), h, fill="#aaa")
            c.create_text(x(d) - 2, 7, text=str(d), fill="#ccc", anchor="e", font=("Menlo", 9))

    # ------------------------------------------------------------ helpers
    def _load_devices(self):
        try:
            import sounddevice as sd
            devs = [d["name"] for d in sd.query_devices()
                    if d["max_input_channels"] > 0 and d["max_output_channels"] > 0]
        except Exception as e:
            devs = []
            self._log(f"讀取音訊裝置失敗：{e}\n", "warn")
        self.dev_box["values"] = devs
        pick = next((d for d in devs if "minifuse" in d.lower()), devs[0] if devs else "")
        self.dev_var.set(pick)
        if not devs:
            self._log("找不到同時有輸入和輸出的音訊介面，請確認 MiniFuse 已連接。\n", "warn")

    def _refresh_cables(self):
        names = sorted(p.parent.name for p in ct.RESULTS.glob("*/metrics.json")) \
            if ct.RESULTS.exists() else []
        self.cable_list.delete(0, "end")
        for n in names:
            self.cable_list.insert("end", n)
        self.a_box["values"] = self.b_box["values"] = names
        if names:
            if self.a_var.get() not in names:
                self.a_var.set(names[0])
            if self.b_var.get() not in names:
                self.b_var.set(names[1] if len(names) > 1 else names[0])

    def _open_folder(self):
        ct.RESULTS.mkdir(exist_ok=True)
        sel = self.cable_list.curselection()
        path = ct.RESULTS / self.cable_list.get(sel[0]) if sel else ct.RESULTS
        subprocess.run(["open", str(path)])

    def _log(self, s, tag=None):
        if tag is None:
            if "✅" in s:
                tag = "ok"
            elif "⚠" in s:
                tag = "warn"
        self.log.insert("end", s, tag)
        self.log.see("end")

    def _args(self, **kw):
        return types.SimpleNamespace(device=self.dev_var.get(), out_ch=int(self.out_var.get()),
                                     in_ch=int(self.in_var.get()), **kw)

    def _wrap_playrec(self):
        orig = ct.playrec

        def wrapped(x, args):
            y = orig(x, args)
            if self.stop_flag.is_set():
                raise SystemExit("已停止。")
            return y
        ct.playrec = wrapped

    def _set_level(self):
        try:
            lv = float(self.level_var.get())
        except (tk.TclError, ValueError):
            lv = -6.0
        lv = min(lv, 0.0)
        ct.LEVEL_DBFS = lv
        return lv

    def _show_fig(self, fig):
        if fig is None:
            return
        self.placeholder.pack_forget()
        if self.canvas:
            self.canvas.get_tk_widget().destroy()
            self.toolbar.destroy()
        fig.set_layout_engine("tight")
        self.canvas = FigureCanvasTkAgg(fig, master=self.plot_frame)
        self.toolbar = NavigationToolbar2Tk(self.canvas, self.plot_frame, pack_toolbar=False)
        self.toolbar.update()
        self.toolbar.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.draw()

    # --------------------------------------------------------------- jobs
    def _run(self, label, fn, on_done=None, audio=False):
        if self.busy:
            return
        self.busy = True
        self.stop_flag.clear()
        for b in self.buttons:
            b.state(["disabled"])
        if audio:
            self.stop_btn.state(["!disabled"])
        self.prog.start(12)
        self.status.config(text=label + " …")
        self._log(f"\n──── {label} ────\n")

        def worker():
            old = sys.stdout
            sys.stdout = QueueWriter(self.q)
            result, ok = None, False
            try:
                result = fn()
                ok = True
            except SystemExit as e:
                if e.code not in (None, 0):
                    print(f"⚠️  {e.code}")
            except Exception:
                print("⚠️  發生錯誤：\n" + traceback.format_exc())
            finally:
                sys.stdout = old
            self.q.put(("done", (ok, result, on_done)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._log(payload)
                elif kind == "done":
                    ok, result, on_done = payload
                    self.busy = False
                    self.prog.stop()
                    self.stop_btn.state(["disabled"])
                    for b in self.buttons:
                        b.state(["!disabled"])
                    self.status.config(text="完成" if ok else "未完成")
                    if ok and on_done:
                        on_done(result)
        except queue.Empty:
            pass
        self.after(50, self._poll)

    def do_level(self):
        self._set_level()
        args = self._args()

        def done(res):
            lvl, pk = res
            self._draw_meter(lvl, pk)
            self.level_lbl.config(text=f"輸入 {lvl:.1f} dBFS（峰值 {pk:.1f}）")
        self._run("電平檢查", lambda: ct.cmd_level(args), done, audio=True)

    def do_record(self):
        name = self.name_var.get().strip()
        if not name or any(c in name for c in '/\\:'):
            messagebox.showwarning("名稱", "請輸入導線名稱（不能含 / \\ :）")
            return
        if (ct.RESULTS / name / "metrics.json").exists() and \
                not messagebox.askyesno("覆蓋？", f"「{name}」已經量過了，要覆蓋嗎？"):
            return
        lv = self._set_level()
        args = self._args(name=name, repeats=max(1, int(self.rep_var.get())))

        def done(fig):
            self._show_fig(fig)
            self._refresh_cables()
        self._run(f"量測 {name} @ {lv:g} dBFS", lambda: ct.cmd_record(args), done, audio=True)

    def do_wiggle(self):
        name = self.name_var.get().strip() or "wiggle"
        self._set_level()
        args = self._args(name=name, seconds=float(self.sec_var.get()))
        if not messagebox.askokcancel("搖線測試",
                                      f"按「好」後會播放 {args.seconds:.0f} 秒的 1 kHz 長音。\n"
                                      "期間請輕輕搖動、扭轉兩端接頭和線身。"):
            return
        self._run(f"搖線測試 {name}", lambda: ct.cmd_wiggle(args), self._show_fig, audio=True)

    def do_view(self):
        sel = self.cable_list.curselection()
        if not sel:
            return
        name = self.cable_list.get(sel[0])

        def job():
            runs, _, _ = ct.load_cable(name)
            s = ct.summarize(runs)
            print(f"=== {name}（{len(runs)} 次平均，測試電平 {ct.LEVEL_DBFS:g} dBFS） ===")
            print(ct.fmt_metrics(s))
            return ct.plot_single(name, runs, ct.RESULTS / name / "report.png")
        self._run(f"查看 {name}", job, self._show_fig)

    def do_compare(self):
        a, b = self.a_var.get(), self.b_var.get()
        if not a or not b:
            messagebox.showinfo("比對", "請先量測至少兩條導線。")
            return
        if a == b:
            messagebox.showinfo("比對", "A 和 B 請選不同的導線。")
            return
        self._run(f"比對 {a} vs {b}", lambda: ct.cmd_compare(types.SimpleNamespace(a=a, b=b)),
                  self._show_fig)

    def do_delete(self):
        if self.busy:
            return
        names = [self.cable_list.get(i) for i in self.cable_list.curselection()]
        if not names:
            messagebox.showinfo("刪除", "請先在清單中選擇要刪除的導線（可按住 ⌘ 或 Shift 多選）。")
            return
        if not messagebox.askyesno("刪除量測資料",
                                   "確定要刪除以下量測資料？\n\n  " + "\n  ".join(names) +
                                   "\n\n相關的比對圖也會一起刪除。\n檔案會移到「垃圾桶」，需要時可以從垃圾桶找回。",
                                   icon="warning"):
            return
        for n in names:
            try:
                moved = ct.delete_cable(n)
                self._log(f"已刪除 {n}（移到垃圾桶：{', '.join(moved)}）\n")
            except Exception as e:
                self._log(f"⚠️  刪除 {n} 失敗：{e}\n")
        self._refresh_cables()
        self.status.config(text=f"已刪除 {len(names)} 筆")

    def do_stop(self):
        self.stop_flag.set()
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

    def _on_close(self):
        if self.busy:
            self.do_stop()
        self.destroy()


if __name__ == "__main__":
    if not getattr(sys, "frozen", False):
        os.chdir(os.path.dirname(os.path.abspath(__file__)))
    App().mainloop()
