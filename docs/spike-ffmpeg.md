# ffmpeg 技術驗證（T02）結論

> renderer（`core/render.py`）的指令與常數依據；改 copy／重新編碼／串接前先讀。章節與標號被程式引用，改版時保留。
> 量測環境：Linux 容器，ffmpeg 6.1.1。實驗腳本與 SRT 樣本（`spikes/`）已刪除，要重跑先 `git checkout 3b234de -- spikes`；完整實驗紀錄：`git show fa8fc58:docs/spike-ffmpeg.md`。
> Mac 目前是 ffmpeg 9.0.2。

## 0. 量測方法

素材 640x360：29.97fps GOP 1 秒、30fps GOP 8 秒、PCM 音訊 mov；每格不同，畫面標記與 1 kHz 音頻同時出現。
- 實際切點：`framemd5` 把輸出影格對回來源。
- A/V 偏移：`silencedetect` 的 `silence_end` 減畫面標記時間；另用 `-ignore_editlist 1` 模擬不支援 edit list 的播放器。
- **量測陷阱**：`ffmpeg -i X -af silencedetect` 預設會先扣掉 start_time，和 ffprobe 比較時要加 `-copyts`。

## (a) 輸入端 `-ss`＋`-c copy` 的切點

採用 `-ss {kf+0.001} -i SRC -t {b−kf} … -c copy -avoid_negative_ts make_zero -use_editlist 0`，kf＝不大於目標的最大關鍵影格。

| 變體 | 結果 |
|---|---|
| 不加 `make_zero` | 靠 edit list 隱藏 kf～T；不支援 edit list 的播放器從 kf 開始，PCM 轉 AAC 偏移達 -255ms。不採用 |
| 有 edit list | 忽略 edit list 時 A/V +11～+19ms（AAC copy）、-45ms（PCM→AAC） |
| 採用的指令 | 兩種播放器 A/V 都 0.0～0.1ms |

觀察：
1. 實際起點＝不大於 `-ss` 的最大關鍵影格（66 筆全成立）；`kf+0.001` 對任何幀率都安全。
2. 沒有 `make_zero` 不採用（上表）。
3. `make_zero` 時 `-t` 從 `-ss` 算，不是從 kf，所以 `-t = b−kf`。
4. 片段內時間：來源 kf 出現在片段的 `v_start`（ffprobe 視訊 `start_time`，B-frame 延遲，例如 0.067 秒）：`來源時間 = 片段時間 − v_start + kf`。`v_start` 與長度要實測。
5. **片尾**：`-t` 之後多 2～3 格視訊（B-frame 重排）、音訊多約 70ms，所以片段長度一律實測，不能用 `b−kf`。
6. 關鍵影格：`ffprobe -select_streams v:0 -show_entries packet=pts_time,flags -of csv=p=0`，只讀封包；同一輸出有所有影格 pts，重新編碼對齊用。

## (b) 串接與重新編碼

**copy**：逐段切檔再 concat（片段與輸出都 `-use_editlist 0`）。全片 A/V ≤ 1ms、不累積；每段比 `b−kf` 長約 0.16 秒（30fps），10 段約 +1.5～1.8 秒，是可預測的，不是誤差。concat demuxer 的 inpoint/outpoint 直接切原檔會有 non-monotonic DTS 與解碼錯誤，PCM 也不能 copy，不採用。

**重新編碼**：逐段編碼再 copy 串接，切點先對齊來源影格。

| 做法 | 結果（10 段） |
|---|---|
| 逐段、未對齊 | 總長 +21～165ms、重複影格 |
| 逐段、對齊（採用） | 影格數精確（4317/4317），固定 +21ms（首段 AAC priming），A/V 0～1ms |
| 單一 ffmpeg trim＋concat filter | 對齊後最準，但要從頭解碼整支，只適合短來源 |
| 多輸入 concat filter | 未對齊時漂移到 +234ms，不採用 |

- 重新編碼片段**不要**加 `-use_editlist 0`（每段 priming 會累積，+21ms × 段數）；最終串接仍加。
- concat 清單用絕對路徑＋`-safe 0`；中文、空白可用，單引號寫成 `'\''`。

## (c) mov_text 字軌封裝

使用者決定不封裝字軌。所有指令只 `-map` 影像與聲音。

## (d) `h264_videotoolbox`

- 偵測：1 秒試編碼（`-f lavfi -i color=black:s=1280x720:r=30:d=1 -c:v h264_videotoolbox -b:v 2M -f null -`），rc=0 才用；光看 `-encoders` 不夠。結果依 ffmpeg 路徑＋版本快取。
- 參數：`-q:v 65 -profile:v high -pix_fmt yuv420p -tag:v avc1`（Apple Silicon 固定品質），不行改 `-b:v`（來源位元率，下限 4M），再不行退回 `libx264 -preset veryfast -crf 20`。音訊 `aac 192k 48kHz 2ch`。同一支輸出所有片段同一組參數。
- Mac 實測：VT 可用；10 秒 1080p 約 1.2 秒（libx264 veryfast 約 0.6 秒）；`-q:v 65` 約 8.3 Mbps、`-q:v 55` 與 `-b:v 6M` 約 6.0 Mbps。畫質比較未做。

## (e) 進度與取消

- `-progress pipe:1 -nostats`：用 `out_time_us`（`out_time_ms` 其實也是微秒）；容忍負值與 `N/A`。
- `progress=end` 不代表成功（SIGTERM 也會送），以 rc=0 且未取消為準。
- 取消：SIGTERM（約 0.03 秒結束），3 秒後 SIGKILL。SIGTERM 留下可播但截短的檔、SIGKILL 留壞檔，都要刪。不要用 stdin `q`（rc=0 無法分辨）。

## (f) 單次掃描（silencedetect＋峰值）

2 小時音訊約 35 秒（主要是解碼），ffmpeg RSS 63MB、Python 16MB，峰值檔 720,000 bytes，靜音精度約 1ms。注意：raw PCM 沒有時間戳，峰值 index 0 是音訊串流的 start_time；單聲道混音用 `-ac 1`（只取左聲道會漏右聲道麥克風）。實作見 `core/audio_scan.py`。

## (g) 外掛 SRT 與剪映

BOM／CRLF 四種組合 ffmpeg 都讀得到。預設 UTF-8、無 BOM、CRLF（可設定）；使用者實測剪映匯入通過（中文無亂碼、時間對得上）。

## 9. Mac 實機狀態

已確認：VT 可用；重新編碼接點聽不到爆音（約 13 秒那一點）；剪映匯入外掛 SRT；QuickTime 看過 copy 單元片段 18 個接點。
未做：VLC 播放與載入外掛 SRT、VT 與 libx264 畫質比較、2 小時 1GB 記憶體量測、copy 版影像晚聲音約 0.067 秒是否可察覺。

## 10. 實作指令

共同旗標：`-nostdin -hide_banner -y -loglevel error -progress pipe:1 -nostats`。

### 10.1 copy 片段
```
ffmpeg -ss {kf+0.001} -i SRC -t {b-kf} -map 0:v:0 -map 0:a:0 -c copy \
  -avoid_negative_ts make_zero -use_editlist 0 -map_metadata -1 work/p001.mp4
```
- 音訊放不進 mp4（PCM 等）：`-c:v copy -c:a aac -b:a 192k -ar 48000`。
- 非 mp4／mov 容器（mkv、avi…）有 B-frame 時，ffmpeg 會把 seek 目標往前移 3/23 秒，`-ss` 要加回（`DTS_HEURISTIC_S`）；切完若實測比 `b−kf` 長很多，依實測找起點並警告。
- mpegts 等 seek 不精確的容器先無損 remux 成 `work/source.mp4` 再切。
- 切完 ffprobe：`v_start`＝視訊 `start_time`、`D`＝`format.duration`。

### 10.2 重新編碼片段
1. a、b 對齊來源影格（各取第一個 pts ≥ 該時間的影格）：a'、b'。
2. `-ss {a'-0.0005} -t {b'-a'}`，`{VENC} -pix_fmt yuv420p -tag:v avc1 -c:a aac -b:a 192k -ar 48000 -ac 2 -map_metadata -1`。VENC 見 (d)。
- 實作是兩段式 seek：輸入端提早 16 格、輸出端再裁到 a'（open-GOP 來源否則開頭少格）。
- 不加 `-use_editlist 0`；同一支輸出不混用 copy 與重新編碼片段。

### 10.3 串接（copy 與重新編碼共用）
```
ffmpeg -f concat -safe 0 -i work/list.txt -map 0:v -map 0:a -c copy -use_editlist 0 -movflags +faststart OUT.mp4
```
- `list.txt`：`ffconcat version 1.0`，每行 `file '<絕對路徑>'`。只有一段時用同一指令 remux。
- copy 片段開頭早於第一個畫面的聲音，串接時用 `-bsf:a noise=drop=…` 丟掉（`render.py`）。
- 不用 inpoint/outpoint，也不用 concat filter 串 copy 片段。

### 10.4 字幕重新計時
- 來源起點 `s_i`：copy＝kf，重新編碼＝a'。輸出時間 `out = O_i + (src − s_i) + Δ_i`。
  - `O_i`＝前面各段**實測** `format.duration` 總和。
  - copy：`Δ_i`＝該段實測 `v_start`；重新編碼：Δ＝最終輸出視訊 `start_time`（約 0.021～0.067 秒，常數）。
- 片段有效範圍 `[s_i, s_i + D_i − v_start_i]`（只扣該段自己的 `v_start`，不扣最終的 Δ）；cue 截斷取它和規劃 `[a_i, b_i]` 的交集。
- 誤差：copy ≤ 20ms、重新編碼 ≤ 1ms，不累積。

### 10.5 輸出後驗證
- copy：`format.duration` 和 Σ 片段**實測**長度比（實作容許 ±2 秒）。直接和 Σ(b−kf) 比會誤判（每段固定多約 0.16 秒）。
- 重新編碼：視訊影格數和 Σ 對齊後影格數比 ±1（`format.duration` 多約 21ms priming）。

### 10.6 編碼器與預估
`select_encoder` 用 (d) 的試編碼；時間預估用對來源 10 秒的基準測試（量 speed）。

### 10.7 進度與取消
見 (e)；取消後刪片段、未完成輸出與 `.work/`。

### 10.8 其他注意
關鍵影格與所有 pts 同一次 ffprobe 快取；規劃長度**不含**每段約 +0.16 秒的固定多出量（契約 4.5），超過 2 秒時 render 只警告，判定失敗用實測總和（10.5）；A/V 同步測試用第 0 節方法。
