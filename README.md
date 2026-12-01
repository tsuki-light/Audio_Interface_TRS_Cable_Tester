# Cable Tester 導線測試

用 USB 錄音介面做 loopback（Output → 待測導線 → Input），量測並比對音訊導線的品質。
程式會播放測試訊號並同步錄音，自動對齊延遲，分析電平、底噪、失真、頻率響應，並可比對兩條線是否有可量測的差異。

在 Arturia MiniFuse 1 上開發與實測，其他有輸入與輸出的音訊介面也可以使用（在程式中選擇裝置即可）。

![比對範例](docs/compare_example.png)

## 功能

- **單條線量測**：靜音段量底噪與 50/60 Hz 哼聲、1 kHz 量電平與 THD / THD+N、對數掃頻量 20 Hz–20 kHz 頻率響應。每條線預設重複量 3 次，以得知量測本身的誤差。
- **兩條線比對**：逐項比較、頻響差異曲線，以及 Null test（兩次錄音做次樣本對齊、增益匹配後相減）。差異必須明顯大於量測誤差才會判定為「有差別」。
- **搖線測試**：播放 20 秒 1 kHz 長音，期間搖動接頭與線身，自動偵測斷訊與爆音，用來找接觸不良。
- **GUI 與命令列**兩種用法，所有錄音與圖表都會存檔。

## 安裝

### 方式一：下載 App（macOS，Apple Silicon）

1. 到 [Releases](https://github.com/tsuki-light/Audio_Interface_TRS_Cable_Tester/releases) 下載 `CableTester-macOS-arm64.zip`，解壓縮後把 `CableTester.app` 拖到「應用程式」。
2. 這個 App 沒有經過 Apple 公證，第一次開啟時 macOS 會阻擋。在 App 上按右鍵 →「打開」；或到「系統設定 → 隱私權與安全性」按「強制打開」。
3. 第一次量測時，macOS 會詢問麥克風權限，請允許（程式要從介面的輸入錄音）。

App 版的量測結果存在 `~/Documents/CableTester/results/`。

### 方式二：從原始碼執行（macOS / Windows / Linux）

需要 Python 3.10 以上。

```bash
git clone https://github.com/tsuki-light/Audio_Interface_TRS_Cable_Tester.git
cd Audio_Interface_TRS_Cable_Tester
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt     # Windows：.venv\Scripts\pip install -r requirements.txt
.venv/bin/python cable_test_gui.py            # 啟動 GUI
```

macOS 也可以直接雙擊 `導線測試.command`，第一次執行會自動建立環境。
從原始碼執行時，結果存在專案內的 `results/`。

## 硬體設定

```
[ 介面 Output L ] ──── 待測導線 ────▶ [ 介面 Input 1 ]
```

1. **關閉 Direct Monitor**（輸出接回輸入，開著會形成回授）。
2. **INST 關、48V 關**，使用 Line 模式。
3. 先做「電平檢查」，用 Input Gain 把輸入電平調到綠色區間（−18 ~ −3 dBFS）。
4. **調好後所有旋鈕都不要再動**，所有要比對的導線都用同一組設定量測。

## 使用方式

### GUI

1. **裝置設定**：選擇音訊介面、輸出／輸入聲道、測試電平（預設 −6 dBFS）。
2. **電平檢查**：播放測試音並顯示輸入電平。
3. **量測導線**：輸入名稱（例如 `cableA`），按「開始量測」，約 13 秒 × 重複次數。換線後再量下一條。
4. **搖線測試**（選用）：播放長音的同時搖動接頭。
5. **比對**：在「已量測的導線」選 A、B，按「比對」。清單也可以查看、刪除（移到垃圾桶）既有資料。

右下角的紀錄可以選取、複製或儲存成文字檔。

### 命令列

```bash
python cable_test.py devices                   # 列出音訊裝置
python cable_test.py level                     # 電平檢查
python cable_test.py record cableA             # 量測（預設重複 3 次）
python cable_test.py record cableB
python cable_test.py compare cableA cableB     # 比對
python cable_test.py wiggle cableA             # 搖線測試
python cable_test.py delete cableA             # 刪除資料
python cable_test.py selftest                  # 用模擬資料驗證分析流程（不需要硬體）

# 共用選項（放在子指令前面）
python cable_test.py --level -6 --out-ch 1 --in-ch 1 --device MiniFuse record cableA
```

## 量測指標

| 指標 | 意義 |
|---|---|
| 增益 Out→In | 整條路徑（輸出 → 導線 → 輸入）的電平變化。比對導線時主要看兩條線的差 |
| 底噪 | 不播放訊號時錄到的雜訊（20 Hz–20 kHz） |
| SNR | 1 kHz 訊號與底噪的差 |
| THD / THD+N | 1 kHz 的諧波失真／失真加雜訊 |
| 60 Hz 哼聲 | 交流電造成的嗡嗡聲（60 / 120 / 180 Hz 最大值） |
| 頻響偏差 | 20 Hz–20 kHz 相對 1 kHz 的最大偏差 |
| Null test | 兩條線錄音相減後的殘差，與同一條線重複量測的殘差（基準）比較 |

## 結果解讀與注意事項

- **測試電平**是程式送出的數位訊號大小（dBFS）。太接近 0 dBFS 時 DA/AD 的失真會上升，建議 −6 dBFS。要比對的導線請用相同的測試電平。
- **增益是負值是正常的**。例如 MiniFuse 1 的輸出最大 +12 dBu、Line 輸入最大 +22 dBu，所以 Gain 最小時增益約 −10 dB。
- **20 kHz 附近約 −0.2 dB 的衰減**來自介面內部的 AD/DA 濾波器，不是導線造成的。
- 兩條正常的導線通常會得到「沒有可量測的差別」。這個工具最能抓出的是**有問題的線**：接觸不良、焊點不良、屏蔽斷裂（哼聲與底噪變高）、平衡線其中一芯斷線（增益多掉約 6 dB）。
- **TS（不平衡）導線**也可以測，但不平衡連接本來就比較容易收到雜訊，增益也可能跟 TRS 線不同。請只跟同類型的線比較。
- **吉他線的電容差異在一般 loopback 下量不出來**，因為介面輸出阻抗很低（約 94 Ω）。若要比較，可以在輸出端串聯一顆約 47 kΩ 的電阻模擬拾音器阻抗，所有線都用同一個轉接頭量測。

## 打包成 macOS App

```bash
./build_app.sh
```

會產生 `dist/CableTester.app` 與 `dist/CableTester-macOS-<架構>.zip`。打包出的 App 只能在相同架構（arm64 / x86_64）的 Mac 上執行。

## 檔案說明

| 檔案 | 說明 |
|---|---|
| `cable_test.py` | 量測與分析核心、命令列介面 |
| `cable_test_gui.py` | GUI（Tkinter + Matplotlib） |
| `導線測試.command` | macOS 雙擊啟動（第一次會自動安裝環境） |
| `build_app.sh`, `CableTester.spec` | 打包 macOS App |

## 授權

[MIT License](LICENSE)
