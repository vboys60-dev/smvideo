# T02 ffmpeg 技術驗證（spike）結果

> 目的：在寫 renderer（T23）之前，用實驗確定 copy 切點、串接、硬體編碼、進度、取消、音訊掃描與外掛字幕的實際行為。
> 每一項都寫「採用的指令＋實測數據＋結論」。最後一節是**給 T23 的實作建議**。
> 需要 Mac 的部分標「**等待使用者**」，檢查清單在第 9 節。
> 實驗腳本與 SRT 樣本（`spikes/`）已從 repo 刪除；下文的 `spikes/…` 路徑都指 git 歷史中的版本，要重跑時先 `git checkout 3b234de -- spikes`。

## 0. 環境與重現方式

| 項目 | 值 |
|---|---|
| ffmpeg／ffprobe | `ffmpeg version 6.1.1-3ubuntu5`（Ubuntu 套件，含 libx264；`/usr/local/bin/ffmpeg` 是容器的包裝腳本，會 preload 一個字幕相關的 .so 再執行 `/usr/bin/ffmpeg`，不影響本文的量測） |
| 機器 | Linux 容器，4 vCPU、16GB RAM，Python 3.13 |
| 沒有的 | `h264_videotoolbox`、QuickTime、剪映（→ 第 9 節） |
| Mac 目標 | Homebrew ffmpeg（版本請在 Mac 檢查結果中回報） |

**測試素材**（`python spikes/gen_media.py`，產生到 `spikes/.out/media/`，已 gitignore）：

| 檔案 | 內容 |
|---|---|
| `src_gop1.mp4` | 640x360、**29.97fps**、GOP 30 影格（≈1 秒）、B-frame 2、AAC 48k，300 秒 |
| `src_gop8.mp4` | 640x360、30fps、GOP 240 影格（8 秒）、B-frame 3、AAC 48k，300 秒 |
| `src_pcm.mov` | 同 gop1 的畫面，音訊 `pcm_s16le`（mp4 裝不下，必須轉 AAC） |

畫面是 testsrc2＋影格編號＋左上角「標記方塊」（平常黑、每 51 影格變白 9 影格），聲音在同一時間出現 1kHz 音頻。

**量測方法**（`spikes/common.py`）：
- **實際切點**：用 `framemd5` 把輸出的每一格對回來源的影格（來源每一格都不同），得到「輸出第一格是來源哪一格」。copy 模式解碼出來的影格和來源逐位元相同；重新編碼的量測改用無損 `-qp 0`，時間戳行為和 `-crf 20` 相同。
- **A/V 偏移**：輸出上，聲音標記（silencedetect 的 `silence_end`）減畫面標記（左上角變白的第一格）。正值＝聲音較晚。
- **忽略 edit list 的播放器**：同樣的量測加上 demuxer 選項 `-ignore_editlist 1`，模擬不支援 edit list 的播放器／剪輯軟體。
- ⚠️ 量測陷阱（T12／T41 也要注意）：`ffmpeg -i X -af silencedetect …` **預設會先減掉檔案的 start_time**，時間就不是檔案時間軸。要加 `-copyts` 才能和 ffprobe 的時間比較。一開始沒加，量出假的 -66ms 偏移。

**腳本一覽**（全部在 `spikes/`，各自可單獨執行）：

| 腳本 | 項目 | 執行時間（本容器） |
|---|---|---|
| `gen_media.py` | 產生素材 | ≈1 分鐘 |
| `a_copy_cut.py` | (a) | ≈5 分鐘 |
| `b_concat.py`、`b2_reencode_aligned.py` | (b) | ≈10 分鐘＋1 分鐘 |
| `e_progress.py` | (e) | ≈20 秒 |
| `f_audio_scan.py --hours 2` | (f) | 產生音檔 3 分鐘＋掃描 35 秒 |
| `g_srt_samples.py` | (g) | 1 秒 |
| `mac/mac_check.sh` | Mac 檢查（第 9 節） | ≈1 分鐘 |

原始數據存成 JSON：`spikes/.out/results/*.json`。

---

## (a) 輸入端 `-ss`＋`-c copy` 的實際切點

### 指令變體
```
V1 ss_T                 ffmpeg -ss T -i SRC -t 20 -map 0:v:0 -map 0:a:0 -c copy -map_metadata -1 out.mp4
V2 ss_T_make_zero       V1 ＋ -avoid_negative_ts make_zero
V3 ss_T_make_zero_noedl V2 ＋ -use_editlist 0
V4 ss_kf(+1ms)_make_zero  -ss 改成 kf（或 kf+0.001），其餘同 V2
V5 ss_kf+1ms_make_zero_noedl  V4 ＋ -use_editlist 0      ← 採用
```
PCM 來源把 `-c copy` 換成 `-c:v copy -c:a aac -b:a 192k`。kf＝不大於 T 的最大關鍵影格。

### 實測（代表性案例；完整 66 筆見 `a_copy_cut.json`）

**src_gop8.mp4，T=17.9，kf=16.0，`-t 20`**

| 變體 | 播放時第一格（來源秒） | 忽略 edit list 時第一格 | 輸出長度 | A/V（有 elst） | A/V（忽略 elst） |
|---|---|---|---|---|---|
| V1 ss_T | 17.900 | **16.000** | 20.167 | 0.0ms | +18.7ms |
| V2 make_zero | 16.000 | 16.000 | **22.052** | +0.4ms | +18.7ms |
| V3 make_zero＋noedl | 16.000 | 16.000 | 22.052 | 0.0ms | **0.0ms** |
| V4 -ss kf | 16.000 | 16.000 | 20.152 | +0.4ms | +18.7ms |
| V5 -ss kf+1ms＋noedl | 16.000 | 16.000 | 20.185 | 0.0ms | **0.0ms** |

**src_gop1.mp4（29.97fps），T=13.5，kf=13.013**：V1 播放從 13.5135（≥T 的第一格）開始、A/V +13.5ms；V2/V4 從 13.013 開始、A/V 0.0ms、忽略 elst 時 +18.3ms；V3/V5 兩種都是 0.0ms。

**src_pcm.mov（視訊 copy＋音訊轉 AAC），T=13.5，kf=13.013**

| 變體 | 第一格 | 長度 | A/V（有 elst） | A/V（忽略 elst） | 備註 |
|---|---|---|---|---|---|
| V1 | 13.5135 | 20.067 | +13.5ms | 無法配對 | T=40.25 時忽略 elst 為 **-255ms** |
| V2 | 13.013 | 20.554 | +0.3ms | 無法配對 | a_start=0.532：聲音從 T 才開始，前面 0.5 秒沒有聲音 |
| V4 | 13.013 | 20.108 | +0.3ms | **-45.4ms** | AAC priming（1024 樣本）＋edit list |
| V5 | 13.013 | 20.153 | +0.1ms | **+0.1ms** | ← 採用 |

### 其他觀察
1. **實際起點＝不大於 `-ss` 的最大關鍵影格**：66 筆全部成立（make_zero 時播放與忽略 elst 都從 kf 開始）。`-ss` 剛好等於 kf、或 kf+1ms，結果相同；29.97fps 的 kf 時間（如 16.016）也沒有因微秒捨入而退到前一個 kf。仍建議用 `kf + 0.001`，對任何幀率都安全。
2. **沒有 make_zero（V1）時**，mp4 用 edit list 把 kf～T 之間的影格藏起來：支援 edit list 的播放器從 T 開始，不支援的從 kf 開始，而且 PCM 轉 AAC 時偏移可達 -255ms。copy 串接時這些被藏的封包也會造成問題。**不採用**。
3. **make_zero 時 `-t` 是從 `-ss` 算，不是從 kf 算**：V2 長度 22.052＝(17.9−16.0)＋20＋0.15。所以要直接 `-ss kf+0.001 -t (b−kf)`。
4. **piece 內的時間對應**：來源 kf 出現在 piece 的 `v_start`（ffprobe 視訊串流 `start_time`）。
   - V5（noedl）：`v_start` = B-frame 延遲（gop8 bf3：0.066667＝2 格；gop1：0.066733）。
   - V4（有 elst）：`v_start` 0.078～0.085，隨音訊封包對齊變動，無法事先推算。
   - 驗證：`來源時間 = piece 時間 − v_start + kf`，例：8.0 − 0.085026 = 7.914974，實測 7.915；noedl 時 8.0 − 0.066667 = 7.9333，實測 7.9333。
   - 原因：make_zero 讓最早的 **dts** 變 0，而 B-frame 串流的 kf 的 dts＝pts − 2 格（`ffprobe … packet=pts_time,dts_time,flags`：kf 8.000 的 dts 是 7.933）。
5. **片尾**：`-t` 之後多出 2～3 格視訊（B-frame 重排），音訊多 ≈70ms。例：`-t 18` 時視訊長 18.10、音訊 18.07。所以 piece 的長度要**實測**（format duration），不能用 b−kf。
6. **取得關鍵影格**（§3.7 的指令）：`ffprobe -v error -select_streams v:0 -show_entries packet=pts_time,flags -of csv=p=0 SRC`，篩 `K`。300 秒（9000 封包）0.18 秒，推估 2 小時約 4～5 秒。輸出的 pts 已套用 edit list（第一個 kf＝0.0）。同一份輸出裡有**所有**封包的 pts，T12 可以一起快取，重新編碼對齊影格時會用到（見 (b)）。

### 結論 (a)
- 採用 **`-ss {kf+0.001} -i SRC -t {b−kf} … -c copy -avoid_negative_ts make_zero -use_editlist 0`**。
- 實際切點＝kf，字幕重新計時用「來源 kf 在 piece 時間 `v_start` 出現」：`piece_time = src − kf + v_start`，`v_start` 和 piece 長度都在切完後用 ffprobe 實測。
- `-use_editlist 0` 讓檔案在支不支援 edit list 的播放器上都一樣：A/V 都是 0.0～0.1ms。有 edit list 時，不支援的播放器會看到 +11～+19ms（AAC copy）或 -45ms（PCM→AAC）的偏移。

---

## (b) concat：逐段切檔 vs. inpoint/outpoint；重新編碼路徑

10 個 piece（[5.3, 19.5]、[33.7, 46.2]、…、[260.2, 276.6]，每段 12.5～16.4 秒，段間 ≥ 8 秒，所以 copy 模式不會重疊），三種來源。

### copy 模式

```
C1（逐段切檔再串接）
  piece：ffmpeg -ss {kf+0.001} -i SRC -t {b-kf} -map 0:v:0 -map 0:a:0 -c copy \
           -avoid_negative_ts make_zero [-use_editlist 0] -map_metadata -1 pNN.mp4
  串接： ffmpeg -f concat -safe 0 -i list.txt -map 0:v -map 0:a -c copy [-use_editlist 0] OUT.mp4
C2（直接在原檔用 inpoint/outpoint）
  list： file 'SRC' / inpoint {kf} / outpoint {b}   × 10
  串接： ffmpeg -f concat -safe 0 -i list.txt -map 0:v -map 0:a -c copy [-avoid_negative_ts make_zero] OUT.mp4
```

「重新計時誤差」＝依 (a) 的模型預測（`O_i + v_start_i`，其中 `O_i`＝前面各 piece **實測**長度的總和）和實際位置的差，用每段內的標記量測，視訊和聲音分開算。

| 方法 | 來源 | 總長 − Σpiece 實測 | 總長 − Σ(b−kf) | 全片 A/V（min～max） | A/V 忽略 elst | 每段重新計時誤差 | 警告／解碼錯誤 |
|---|---|---|---|---|---|---|---|
| **C1 piece noedl＋out noedl** | gop8 | 0.0ms | +1802ms | -1.0～0.0 | 0.0 | 第 1 段 0，其餘 +18.2～+18.8（固定） | 0／0* |
| 〃 | gop1 | 0.0 | +1635 | -1.0～0.1 | 0.0 | -0.1～+19.6（不累積） | 0／0 |
| 〃 | pcm | 0.0 | +1537 | 0.0～0.1 | 0.0 | -0.2～+0.5 | 0／0 |
| C1 piece edl＋out edl | gop8 | 0.0 | +1753 | 0.0～1.0 | **-45.3** | 第 1 段 -45，其餘 ±0.5 | 0／0* |
| 〃 | gop1 | 0.0 | +1633 | -0.1～1.0 | +10.3 | ±0.8 | 0／0 |
| 〃 | pcm | 0.0 | +1070 | 0.0～1.0 | **-46.4** | -46（全部） | 0／3 |
| C1 piece edl＋out noedl | gop8 | +45.7 | +1799 | 0.0～1.0 | 0.3 | 第 1 段 0.7，其餘 +45.6 | 0／0* |
| C2 inpoint/outpoint | gop8 | — | +88 | **-33.0～+33.6** | -78.6 | 視訊 +54、聲音 +21（不一致） | **54／20** |
| 〃 | gop1 | — | +153 | 0.0～0.0 | +10.3 | +77（固定） | **50／19** |
| 〃（加 make_zero） | gop8 | — | +88 | -33～+34 | -78.6 | 視訊 +99、聲音 +66 | 54／20 |

\* gop8 的 C1 解碼到 null muxer 時有 1 行「non monotonically increasing dts」：在某個接縫有兩格同時間戳，也就是一格重複顯示，沒有解碼錯誤。

- C2 的警告是 `Non-monotonic DTS in output stream …; changing to …`：inpoint 前的 B-frame 和上一段尾端的時間戳互相重疊。解碼錯誤是接縫處缺參考影格。PCM 來源不能 `-c copy` 進 mp4，所以 C2 根本不能用。
- C1 每段比 b−kf 長約 0.16 秒（0.067 的 B-frame 延遲＋片尾多出的 2～3 格），10 段累積 +1.5～1.8 秒。這是**可預測、已實測**的，不是誤差。expected_duration 要用 Σpiece 實測值，和 Σ(b−kf) 比一定會超過 ±2 秒的驗收門檻。
- 全部 C1 變體在 115 個標記上 A/V 都 ≤ 1ms，**沒有累積漂移**。
- 速度：10 段切檔＋串接約 1.8 秒（PCM 要轉 AAC，約 4.5 秒）。

### 重新編碼模式

```
R1（逐段重新編碼再 copy 串接）
  ffmpeg -ss {a} -i SRC -t {b-a} -map 0:v:0 -map 0:a:0 -c:v libx264 -preset veryfast -crf 20 -pix_fmt yuv420p \
         -c:a aac -b:a 192k -ar 48000 -ac 2 -map_metadata -1 pNN.mp4   → concat 同上
R2（單一 ffmpeg：trim/atrim＋concat filter，從頭解碼整支來源）
  -filter_complex "[0:v]trim=start=a:end=b,setpts=PTS-STARTPTS[v0];[0:a]atrim=…,asetpts=PTS-STARTPTS[a0];…;[v0][a0]…concat=n=10:v=1:a=1[v][a]"
R3（每段一個 -ss/-t 輸入＋concat filter）
「對齊」＝先把 a、b 換成「≥ 該時間的第一個來源影格時間」，聲音用同一組時間切（b2_reencode_aligned.py）
```

預期長度＝Σ(b−a)＝144.000 秒（對齊後 144.044 秒、4317 格）。

| 方法 | 來源 | 總長誤差 | 全片 A/V | 每段重新計時誤差（視訊／聲音） | 影格數 | 警告 |
|---|---|---|---|---|---|---|
| R1 未對齊 | gop8（30fps） | +21.3ms | -17.0～0.4 | +21～38／+21.4 | 2 格重複 | 9 |
| R1 未對齊 | gop1（29.97） | +165ms | -14.6～16.0 | +5.6～35.8／+21.3 | 3 格重複 | 1 |
| R1 未對齊，piece noedl | gop1 | +357ms | -14.9～21.4 | +5.9～36.1／+21.3 | — | 0 |
| **R1 對齊** | gop1 | **+21.7ms**（視訊串流長度精確） | **0.0～1.0** | **+21.0±0.3／+21.8（固定）** | **4317/4317** | 9（音訊 dts +1） |
| R2 未對齊 | gop8 | 0.0 | 0.0～17.0 | 0／0 | — | 0 |
| R2 未對齊 | gop1 | +96ms | -9.5～29.0 | **漂移到 +68／+96** | — | 0 |
| **R2 對齊** | gop1 | **+0.1ms** | 0.0～1.0† | ±0.5／±0.5 | **4317/4317** | 0 |
| R3 未對齊 | gop1 | +277ms | -17～14 | **漂移到 +234／+226** | 4 格重複 | 0 |

† 有一個標記剛好被切在段落邊界，配對出 -300ms 的假值；其餘 85 個都在 0～1ms。

- 29.97fps 未對齊時，每段畫面長度是整數影格、聲音長度是 b−a，兩者不同。concat filter 會補齊，誤差隨段數累積。**對齊到影格後，R1、R2 都不再累積。**
- R1 的固定 +21ms 是第一段 AAC priming（1024 樣本＝21.3ms）留在輸出開頭：最終輸出的視訊 `start_time`＝0.021，視訊和聲音同時往後移，A/V 本身沒有偏移。最終輸出的視訊 `start_time` 就是這個常數，可以直接量。
- re-encode piece 不要加 `-use_editlist 0`：每段的 priming 都會留下，總長 +21ms × 段數（上表 +357ms）。
- **最終串接**：re-encode piece（有 elst）＋串接時 `-use_editlist 0`（Mac 檢查腳本的素材上實測）：A/V 0.0ms，忽略 elst 時也是 0.0ms。串接時用預設，忽略 elst 時是 -45.3ms。所以 copy 與重新編碼可以**共用同一個串接指令**（都加 `-use_editlist 0`）。
- 速度（無損 ultrafast，300 秒 640x360 來源）：R1 10～11 秒、R2 12～13 秒、R3 8～10 秒。R2 一定從 0 解碼到最後一段結尾，2 小時來源只挑幾段時非常浪費；R1／R3 用輸入端 seek。
- 路徑：concat 清單用絕對路徑＋`-safe 0`。中文、空白、單引號都能用，單引號要寫成 `'\''`（實測：`01_第一單元_法服's.mp4` 串接成功）。

### 結論 (b)
- **copy 模式：C1（逐段切檔再串接），piece 與最終輸出都加 `-use_editlist 0`。** 不用 inpoint/outpoint。
- **重新編碼：R1（逐段）＋切點先對齊來源影格。** 理由：用輸入端 seek，不必解碼整支 2 小時檔案；每段一個 process，進度、取消、失敗重試都容易；串接路徑和 copy 模式相同；長度可以逐段實測。R2（對齊）最精準（0ms），但要從頭解碼，濾鏡圖隨段數變長，只當作少數幾段、來源很短時的選項。R3 不採用。
- 重新計時誤差預算：copy ≤ 20ms、重新編碼 ≤ 1ms（扣掉實測常數後），都遠低於驗收 5 的 100ms，而且不累積。

---

## (c) mov_text 字軌封裝

使用者決定不封裝字軌，本項取消。

（輸出只有 1 條視訊＋1 條音訊；字幕一律是外掛 `.標題.srt`／`.逐字.srt`，可選 `.ass`。T23 的所有指令都只 `-map 0:v -map 0:a`，不帶任何字幕串流。）

---

## (d) `h264_videotoolbox`（**等待使用者**：Linux 沒有這個編碼器）

### 偵測指令（T23 的 `select_encoder`）
```
ffmpeg -nostdin -hide_banner -v error -f lavfi -i color=black:s=1280x720:r=30:d=1 \
  -pix_fmt yuv420p -c:v h264_videotoolbox -b:v 2M -f null -
```
- rc＝0 → 可用。Linux 實測：rc＝**8**，0.05 秒，stderr `Unknown encoder 'h264_videotoolbox'`。也可以先看 `ffmpeg -encoders` 有沒有這個名字（Linux：0 筆），但編進去不代表能用（例如在 VM、沒有權限、解析度超過上限），所以**一定要做 1 秒試編碼**。
- 退回：`-c:v libx264 -preset veryfast -crf 20 -pix_fmt yuv420p`。試編碼 rc＝0、0.15 秒；1080p 10 秒的 testsrc2 編碼 2.8～2.9 秒（本容器 4 vCPU，約 3.5 倍速），位元率 7.0Mbps，profile High。
- 結果依 ffmpeg 路徑＋版本快取，同一次渲染只選一次，**所有片段用同一組參數**（concat copy 的前提）。

### 建議參數（Apple Silicon，待 Mac 實測確認）
```
-c:v h264_videotoolbox -q:v 65 -profile:v high -pix_fmt yuv420p -tag:v avc1
   （或位元率模式：-b:v {來源視訊位元率，下限 4M} 取代 -q:v）
-c:a aac -b:a 192k -ar 48000 -ac 2
```
- `-q:v`（1～100，固定品質）只有 Apple Silicon 支援，畫質穩定，檔案大小不固定。`-b:v` 是平均位元率，各平台都能用，但硬體編碼器的位元率控制比較鬆，低位元率時畫質較差。M5 MacBook Air 預設用 `-q:v 65`；如果 Mac 試編碼 `-q:v` 失敗，就退回 `-b:v`。
- 10-bit 或 4:2:2 來源一律 `-pix_fmt yuv420p`。
- `-prio_speed 1`（macOS 13+）可能更快；Mac 腳本會測它能不能用。
- Mac 腳本會量 `-b:v 6M`、`-q:v 65`、`-q:v 55`、`libx264` 在 1080p 10 秒上的時間、位元率與 profile，結果請貼回來，T23 用它定預設值。

### 結論 (d)
偵測與退回的邏輯在 Linux 已驗證（試編碼失敗 rc＝8，0.05 秒內就知道）。VT 的實際參數與速度**等待使用者**跑 `spikes/mac/mac_check.sh`。

---

## (e) `-progress pipe:1` 與取消

### 指令
`ffmpeg -nostdin -hide_banner -y -loglevel error -progress pipe:1 -nostats …`（`e_progress.py`）

### 實測格式
每個區塊是多行 `key=value`，以 `progress=continue` 結尾，最後一塊是 `progress=end`。重新編碼時的 key 依序是：
```
frame, fps, stream_0_0_q, bitrate, total_size, out_time_us, out_time_ms, out_time, dup_frames, drop_frames, speed, progress
```
- 範例（最後一塊）：`frame=600 fps=308.83 … out_time_us=19989333 out_time_ms=19989333 out_time=00:00:19.989333 … speed=10.3x progress=end`
- **`out_time_ms` 的值其實是微秒**（和 `out_time_us` 一樣，是 ffmpeg 已知的命名錯誤）。一律用 `out_time_us`。
- copy 模式沒有 `frame`／`fps`／`stream_*_q`，第一塊的 `out_time_us=-66733`（**負值**）、`speed=N/A`。數值也可能是 `N/A`。解析時要容忍負值和 N/A。
- 頻率：約每 0.5 秒一塊（預設 `-stats_period 0.5`）。20 秒的編碼有 5 塊，300 秒的 copy（0.6 秒完成）有 3 塊。

### 取消（編碼 300 秒來源，3 秒後送出）

| 方法 | 結束時間 | 結束碼 | 最後一塊 | 輸出檔 |
|---|---|---|---|---|
| SIGTERM | 0.033 秒 | 255 | `progress=end` | **完整可讀的 mp4**，長 30.8 秒（被截短） |
| SIGINT | 0.033 秒 | 255 | `progress=end` | 同上，30.7 秒 |
| stdin 寫入 `q`（不能加 `-nostdin`） | 0.12 秒 | **0** | `progress=end` | 完整可讀，32.5 秒 |
| SIGKILL | 0.006 秒 | -9 | `progress=continue` | **壞檔**（`moov atom not found`） |

### 結論 (e)
- 進度用 `out_time_us`。總進度＝已完成片段長度＋目前片段的 `max(0, out_time_us)/1e6`，除以總長。
- `progress=end` **不代表成功**（SIGTERM 也會送出），以 rc＝0 而且沒有被取消為準。
- 取消用 `terminate()`（SIGTERM），通常 0.03 秒內結束，3 秒後還沒結束才 `kill()`。結束後一律刪除該片段與 `.work/`：SIGTERM 留下的是**看起來完整但被截短**的檔案，SIGKILL 留下的是壞檔。
- 不要用 stdin 的 `q`：結束碼 0，和成功分不出來。所有指令都維持 `-nostdin`。

---

## (f) 單次 pass 音訊掃描（silencedetect＋峰值）

### 指令（與 §3.6 相同）
```
ffmpeg -nostdin -hide_banner -i SRC -map 0:a:0 -vn \
  -af "silencedetect=noise=-35dB:d=2,aresample=8000,pan=mono|c0=c0" \
  -f s16le -acodec pcm_s16le pipe:1
```
stdout 每次讀 64KB，每 80 個樣本取 |max|>>8 存成 int8（100 個／秒）；stderr 在另一條執行緒讀，避免管線塞住（`f_audio_scan.py`）。

### 測試音檔
lavfi 產生 2 小時、AAC 128k、48k 立體聲（69MB）。每 10 秒有 6 秒 440Hz（像一句話）＋4 秒靜音；每分鐘的 30～33 秒改成 -41dBFS 的小聲。

### 實測（4 vCPU 容器）

| 項目 | 數值 |
|---|---|
| 單次 pass（解碼＋silencedetect＋峰值） | **34.1～36.6 秒**（約 200 倍速） |
| 只跑 silencedetect（`-f null -`，改參數時重跑用） | 31.0 秒 → 時間主要花在 AAC 解碼；峰值只多 3～5 秒（純 Python 迴圈） |
| ffmpeg 最大 RSS | 63MB |
| Python 最大 RSS | 16MB |
| 峰值檔 | **720,000 bytes**（＝2h×3600×100，正好） |
| 靜音段數 | 720，與預期 720 完全一致（-41dBFS 的小聲被判為靜音，和前面 4 秒合併成 7 秒） |
| 精度 | 實際 6.000 秒開始的靜音回報 `silence_start: 5.99998`，結束回報 `10.0` |

### 結論 (f)
- 單次 pass 可行，2 小時約 35 秒、記憶體小於 100MB。M5 上應該更快（**T12 用 T01 的 `--long 2h --hd` 實際影片再量一次**：影片檔要把整支檔案讀過一遍，1～4GB 的 I/O 會加進來）。
- 注意事項（給 T12）：
  1. raw PCM 會失去時間戳：峰值 index 0 對應的是**音訊串流的 start_time**（例如 copy 切出的檔案可能是 0.021 或 -0.02），要用 ffprobe 的音訊 start_time 校正。silencedetect 的時間是檔案時間軸（不必校正）。
  2. `pan=mono|c0=c0` 只取左聲道。單聲道麥克風只錄在右聲道的檔案會變成一條直線，建議改成 `-ac 1`（混音），或者 probe 時偵測聲道能量。silencedetect 放在 pan 前面，看的是所有聲道（預設要所有聲道都安靜才算靜音），不受影響。
  3. 峰值用 |max|>>8 是線性刻度。說話聲常常只用到 0～40，GUI 可以考慮在畫圖時做 dB／平方根縮放（檔案格式不用改）。

---

## (g) 外掛 SRT 匯入剪映（**等待使用者**）

### 準備的樣本（`python spikes/g_srt_samples.py`，提交在 `spikes/samples/jianying/`）
`smartcut_check.{bom|nobom}_{crlf|lf}.{逐字|標題}.srt`，共 8 份，時間對應 Mac 腳本產生的 60 秒測試影片 `smartcut_check.mp4`：每一則逐字字幕的時間內，畫面左上角會變白、同時有 1kHz 音頻，方便用眼睛確認時間有沒有對上。內容刻意包含台語用字（佇、欲、這个、閣、無仝款）、全形標點（：、（）、——、｜）、兩行字幕、20 秒前的 4 秒空白。

| 檔案 | 開頭 bytes | ffmpeg srt demuxer 讀到的 cue 數 |
|---|---|---|
| bom_crlf | `ef bb bf 31 0d 0a` | 7／7、3／3 |
| bom_lf | `ef bb bf 31 0a` | 7／7、3／3 |
| nobom_crlf | `31 0d 0a` | 7／7、3／3 |
| nobom_lf | `31 0a` | 7／7、3／3 |

ffmpeg 四種都讀得到，文字也正確，所以 BOM／換行只影響剪映這類外部軟體。

### 結論 (g)
在剪映測試以前，**暫定預設 UTF-8、無 BOM、CRLF**（PLAN §3.10 的現行設定），BOM 與換行做成可設定。剪映的實測結果在第 9 節的清單中由使用者回報，T50 再定案。

---

## 9. Mac 檢查清單（約 5 分鐘，**等待使用者**）

> 只檢查硬體編碼、播放與剪映匯入。字軌封裝已取消，不用檢查。

**1. 跑腳本（1 分鐘）**
```bash
cd <smvideo repo>
git checkout 3b234de -- spikes   # 腳本已刪除，先從歷史取回
bash spikes/mac/mac_check.sh
```
完成後 Finder 會打開 `spikes/.out/mac/`。請把 **`mac_check_result.txt` 的全部內容貼回來**，裡面有 ffmpeg 版本、VT 試編碼結果（`-b:v`、`-q:v 65`、`-prio_speed 1`）、1080p 速度與位元率。

**2. QuickTime Player（1.5 分鐘）**
- [ ] 開 `smartcut_check_copy.mp4`（copy 模式串接 3 段，長約 0:57）：從頭播到尾。接縫大約在 **0:18** 和 **0:39**，有沒有卡住、跳格、出現綠色或灰色方塊？
- [ ] 左上角白色方塊出現的時候，「嗶」聲是不是同時出現（看不出差異就算通過）？
- [ ] 拖拉時間軸到中間再播放，正常嗎？
- [ ] 開 `smartcut_check_reencode.mp4`（重新編碼 3 段，長 **0:42**，Mac 上有 VT 就會用 VT）：接縫在 **0:13** 和 **0:29**，做同樣三項檢查。

**3. VLC（1 分鐘）**
- [ ] 用 VLC 開同樣兩個檔案，重複第 2 步的檢查（播放、接縫、方塊與嗶聲同步）。

**4. 剪映專業版（1.5 分鐘）**
- [ ] 新專案，匯入 `smartcut_check.mp4`，放到時間軸。
- [ ] 文字 → 本地字幕（或「匯入字幕」），依序匯入下面 4 份逐字 SRT（每次匯入後可以刪掉再試下一份），把結果填進表格：

| 檔案 | 能匯入？ | 中文正常（沒有亂碼／缺字）？ | 第 6 則顯示成兩行？ | 第 1 則在 0:01 和白色方塊同時出現？ |
|---|---|---|---|---|
| `smartcut_check.bom_crlf.逐字.srt` | | | | |
| `smartcut_check.bom_lf.逐字.srt` | | | | |
| `smartcut_check.nobom_crlf.逐字.srt` | | | | |
| `smartcut_check.nobom_lf.逐字.srt` | | | | |

- [ ] 再匯入任一份 `…標題.srt`：三則標題（0:00、0:20、0:40 換一次）能不能顯示？`｜` 和全形括號正常嗎？

**回報**：`mac_check_result.txt` 內容＋上面勾選／表格的結果。有異常的話，附一張截圖。

---

## 10. 給 T23 的實作建議

以下指令都在本容器實測過。帶 VT 的部分等 Mac 結果回來後再確認。所有指令都加 `-nostdin -hide_banner -y -loglevel error -progress pipe:1 -nostats`。

### 10.1 copy 片段
```
ffmpeg -ss {kf+0.001} -i SRC -t {b-kf} -map 0:v:0 -map 0:a:0 -c copy \
  -avoid_negative_ts make_zero -use_editlist 0 -map_metadata -1 work/p001.mp4
```
- `kf`＝不大於規劃起點 a 的最大關鍵影格（T21 規劃好的 piece 起點）。`-t` 是從 `-ss` 算的，所以是 `b−kf`，**不是** `b−a`。
- 音訊不能放進 mp4（PCM 等）時：把 `-c copy` 換成 `-c:v copy -c:a aac -b:a 192k -ar 48000`，其他旗標不變（實測 A/V 0.1ms）。
- 切完立刻 ffprobe：`v_start`＝視訊串流 `start_time`，`D`＝`format.duration`。

### 10.2 重新編碼片段
1. 先把 a、b 對齊到來源影格：`a' = 第一個 pts ≥ a 的影格`，`b' = 第一個 pts ≥ b 的影格`（用 T12 快取的封包 pts 清單）。
2. 指令：
```
ffmpeg -ss {a'-0.0005} -i SRC -t {b'-a'} -map 0:v:0 -map 0:a:0 \
  {VENC} -pix_fmt yuv420p -tag:v avc1 \
  -c:a aac -b:a 192k -ar 48000 -ac 2 -map_metadata -1 work/p001.mp4
VENC = -c:v h264_videotoolbox -q:v 65 -profile:v high     （試編碼通過時；-q:v 不行就改 -b:v）
     | -c:v libx264 -preset veryfast -crf 20               （退回）
```
- **不要**對重新編碼的 piece 加 `-use_editlist 0`（AAC priming 會每段累積 21ms）。
- 一支輸出裡所有 piece 用同一個 VENC 與參數；**不要在同一支輸出裡混用 copy 和重新編碼的 piece**。

### 10.3 串接（copy 與重新編碼共用）
```
ffmpeg -f concat -safe 0 -i work/list.txt -map 0:v -map 0:a -c copy -use_editlist 0 -movflags +faststart OUT.mp4
```
- `list.txt`：`ffconcat version 1.0`，然後每行 `file '<絕對路徑>'`，路徑裡的 `'` 寫成 `'\''`。中文、空白路徑實測沒有問題。
- 輸出只有視訊＋音訊，不 map 任何字幕串流（字幕是外掛檔）。
- 只有一個 piece 時，直接把 piece 搬成輸出（或用同一個指令 remux）。
- **不要用 concat 的 inpoint/outpoint**，也不要用 concat filter 串 copy 片段。

### 10.4 字幕重新計時用的時間對應（給 T11 的 retime 輸入）
- piece i 的來源起點 `s_i`：copy＝`kf_i`，重新編碼＝`a'_i`。
- 輸出時間 `out = O_i + (src − s_i) + Δ_i`
  - `O_i`＝前面各 piece **實測** `format.duration` 的總和
  - copy：`Δ_i`＝piece i 的實測 `v_start`（B-frame 延遲，例如 0.0667）
  - 重新編碼：`Δ`＝最終輸出的視訊 `start_time`（實測 ≈0.021～0.067，常數）
- piece 的有效範圍是 `[s_i, s_i + D_i − v_start_i]`（只扣該段自己的視訊 `start_time`，不扣最終輸出的 `Δ`）。cue 截斷用規劃的 `[a_i, b_i]` 和這個範圍的交集。
- 實測誤差：copy ≤ 20ms、重新編碼 ≤ 1ms，不會隨段數累積。驗收 5 的門檻 100ms 很寬裕。
- copy 模式的 lead-in（`a_i − kf_i`）照 §3.7 標 `COPY_LEADIN_SPEECH`。

### 10.5 輸出後驗證
- copy：`format.duration` 和 **Σ piece 實測長度**比較，容許 ±50ms。和規劃長度 Σ(b−a) 比較時，要先加上 Σ(a−kf) 和每段約 0.16 秒的固定多出量，再套 ±2 秒。實測 10 段多出 +1.5～1.8 秒，**直接和 Σ(b−kf) 比會誤判失敗**。
- 重新編碼：比較**視訊串流**的 duration，或 `ffprobe -count_packets` 的影格數，和 Σ 對齊後的影格數，容許 ±1 格。`format.duration` 會多出約 21ms 的 AAC priming。實測 4317／4317 格。

### 10.6 編碼器選擇與時間預估
- `select_encoder`：用 (d) 的 1 秒試編碼指令，rc＝0 用 VT，否則 libx264 veryfast。依 ffmpeg 路徑＋版本快取。
- 基準測試：對來源跑 10 秒重新編碼，量 `speed`（progress 裡的 `speed=` 或實際秒數）。容器中 libx264 veryfast 在 1080p 約 3.5 倍速；Mac 的數字等第 9 節的結果。

### 10.7 進度與取消
- 解析 `out_time_us`（`out_time_ms` 其實也是微秒），容忍負值和 `N/A`，用 `max(0, …)`。
- 成功的判斷是 rc＝0 而且沒有被取消；`progress=end` 不能當作成功。
- 取消：SIGTERM（實測 0.03 秒結束），3 秒後 SIGKILL，然後刪除該片段、未完成的輸出與 `.work/`。SIGTERM 會留下被截短但可播的檔案，一定要刪。

### 10.8 給其他任務
- **T12**：關鍵影格與所有封包 pts 用同一個 ffprobe 封包指令一起快取（2 小時約 5 秒）。音訊掃描照 (f)，注意音訊 start_time 校正與單聲道問題。量測 silencedetect 時要加 `-copyts`。
- **T21**：copy 規劃的 expected_duration 要預留每段約 +0.16 秒；重新編碼的切點要對齊影格。
- **T41**：A/V 同步量測請用本 spike 的方法（`spikes/common.py` 的 `video_marks`／`audio_marks`，都已加 `-copyts`）。
