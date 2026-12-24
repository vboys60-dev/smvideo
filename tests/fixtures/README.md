# 合成測試資料（PLAN T01）

在拿到真實樣本之前，用來開發與驗收的大綱 docx、逐字稿 SRT、影片與標準答案。
課程內容是虛構的，只為了涵蓋解析與剪輯的已知難點。

## 產生

需要 Python ≥ 3.11、`python-docx`、`ffmpeg`／`ffprobe`（含 libx264）。
有 LibreOffice 時會順便測試 docx 能否開啟。

```bash
python -m pip install python-docx
python tests/fixtures/gen/make_all.py                 # 全部，4 核心 Linux 約 2.5 分鐘
python tests/fixtures/gen/make_all.py --skip-video    # 只要 docx 和 SRT，幾秒鐘
python tests/fixtures/gen/make_all.py --long 2h --hd  # 效能測試用長片（另外產生，超過 1 GB）
```

其他參數：`--fps`（預設 10）、`--cache-dir`。產物放在 repo 根目錄的 `.fixtures_cache/`（不提交）：

| 檔案 | 內容 |
|---|---|
| `outline.docx` | 課程大綱（10 單元、7 主軸） |
| `transcript.srt` | 仿剪映逐字稿，UTF-8、LF、無 BOM |
| `lesson_gop1.mp4`／`lesson_gop8.mp4` | 35 分鐘 640x360，H.264＋AAC，關鍵影格間距 1 秒／8 秒 |
| `lesson_pcm.mov` | 同 GOP 1 秒的畫面，音訊 PCM |
| `lesson.mkv` | 同 GOP 1 秒的畫面，MKV 容器 |
| `long_2h_hd.mp4`／`.srt` | `--long` 才有；GOP 2 秒 |

影片畫面是 `testsrc2`。每句字幕對應一段音頻（`400 + 50 × (序號 % 12)` Hz），
句間是數位靜音，所以可以用 `silencedetect` 驗證音畫與字幕同步。

長片是把 35 分鐘的字幕重複接龍，大綱只對應第一輪，不附提交版的標準答案。

## 標準答案

`expected/*.json` 是自訂的簡單格式（毫秒整數，欄位以 `_ms` 結尾），不依賴 `smartcut` 的模型。

| 檔案 | 欄位重點 |
|---|---|
| `outline.json` | 課程、主軸、單元、細項的全部時間段與原文 `raw`、學生版編註、複查紀錄、重疊、空檔、不該出現的刪除文字 |
| `transcript.json` | 口誤／重複、離題、錯字（法符→法服）、刻意錯置段落、應判 `unknown` 的細項、重疊區字幕、首尾相接字幕、落在句子中間的大綱時間 |
| `media.json` | 影片規格、變體、靜音偵測參數與 >2 秒靜音位置 |

定義：

- `gaps`：影片長度扣掉所有單元與細項範圍的聯集（≥ 0.5 秒）。
- `item_level_gaps_over_5s`：只扣掉細項範圍，且超過 5 秒。
- `axis_mismatch_axis_nos`：主軸時間不等於其對應單元範圍的聯集。主軸 01 照需求範例，只取第一單元的一部分。
- 重複句（`kind: "repeat"`）刪哪一句都算對。

## 大綱涵蓋的難點

追蹤修訂（`w:ins`／`w:del`，含整段插入與整段刪除）、Word 自動編號（第 5、7、9 單元）、
合併儲存格、巢狀表格（第 10 單元細項）、表格內的單元核心、多段時間（頓號、`；`）、
en dash／`--`／`—`／`～`、全形與半形括號、全形冒號、`｜`、學生版編註（行內與獨立段落）、
第六／七單元重疊、未涵蓋空檔、區塊 C 的無時間編號清單（不可當成細項）。

## 修改情境

所有內容都在 `gen/scenario.py`。修改後執行
`make_all.py --update-expected`，檢查 `expected/` 的 diff 再一起提交。
沒加這個參數時，情境和已提交的答案不一致會直接失敗。
各產生器會重新讀取自己的產物做自我檢查。
