# 改善計劃

記錄 2026-12-25 的外部審查與使用者決定。審查過程為唯讀，未修改程式碼。

**來源說明**：「Opus」指 Claude Code 的 Opus 模型。先前由 agy 的 `claude-opus-5-5-high` 做的審查已被 Claude Code Opus 重新審查，本文件以重新審查的結論為準。

## 一、決定紀錄

### agy（外部 CLI）

| 項目 | 決定 | 說明 |
|---|---|---|
| agy 用法 | **維持不支援**（2026-12-25 決定） | smartcut 不呼叫 agy；agy 一律用路徑 B（`llm-export`／`llm-import`）。 |
| 安全邊界 | 無法達成全部封鎖 | 有效 deny 動作為 `command`、`write_file`、`read_file`、`read_url`、`mcp`，但 `search_web` 找不到有效名稱，實測仍會執行。詳見第三節。 |

### 程式問題（第二批審查）

| 編號 | 問題 | 決定 |
|---|---|---|
| #6 | 暫存清理可刪到輸出資料夾外（需要專案 JSON 被改過） | 立即修（P1）。驗證單元 ID，確認解析後的路徑嚴格位於 `<output>/.work` 之下。 |
| #7 | 輸出可覆寫來源影片（路徑相撞） | 直接拒絕。發布前用 `samefile` 比對所有輸入檔。 |
| #8 | 來源影片換檔後，舊確認仍有效 | 輸出前拒絕，要求重新分析。重新分析會更新指紋並清除確認。 |
| #12 | 無法序列化的建議寫入記憶體，自動存檔全部失敗 | 入口拒絕孤立代理字元，並放寬救援（自動存檔也攔 `ValueError` 並回報）。 |
| #2 | 裁切後出現零字幕段落 | 改為 PENDING，並同時把 issue 改為 PENDING。 |
| #3 | 自動存檔失敗後切專案會丟修改 | 阻擋切換，但提供「放棄未存修改並切換」選項。 |
| #5 | 分析寫回會覆蓋 `last_render` | 寫回時帶入目前值。 |
| #14 | 大綱遇一般段落提早結束，細項靜默丟失 | 收緊關鍵字判斷，並加警告與回歸測試。 |
| #4 | 匯出路由 GET 略過 Origin 檢查 | 改為 POST，並加測試。 |
| #1 | 非相鄰段落重疊（P3） | 修。在 `_resolve_overlaps` 補上非相鄰檢查，並加測試。 |
| 持鎖 | `GET /api/plan`、`POST /api/render` 持 `state.lock` | 先實測。只有需要 `state.lock` 的 API 會被阻塞，`/api/jobs` 與 `/api/health` 不取鎖。 |
| PENDING | 待確認項目是否擋輸出 | 不擋。`/api/confirm` 只比對 hash，待確認項目照目前剪輯清單輸出，並列在輸出頁。 |

其餘 nit（#9、#10、#11、#13）：排入，在 P2 之後處理。

## 二、已確認的事實

- `/api/confirm` 只比對 hash，PENDING 不會擋確認（`routes_edit.py:344-355`）。
- 指紋含 mtime（`models.py:561`）。改善 #8 時，比對不可含 mtime，否則內容相同只改時間戳也會判為變更，違反 `project_io.py:263` 的契約。
- 單元 ID 沒有格式限制（`models.py:34`），直接拼進路徑（`pipeline.py:679`）。
- 精簡版與精華沒有子資料夾（`naming.py:124-125`），因此 #7 的檢查不能只靠子資料夾。
- 「先寫暫存再替換」已是現行行為（`render.py:1052`）。半套發布的真正缺口是失敗時不回報已發布的檔案（P3）。
- 「Claude 的 Opus」驗證 #6、#7、#8、#12 皆已重現。

## 三、agy 實測結論（agy 1.6.4，`gemini-4-neon-high`）

- 預設 headless 下，寫檔與 shell 都會執行。
- `--mode plan` 不執行工具，但也不給最終答案，不能當唯讀模式。
- `--settings` 的 `permissions.deny` 可擋住寫檔、shell、讀檔（有對照：無 deny 時會建立 marker，有 deny 時出現 `Permission denied… Matches user-configured deny rule`）。
- 規則名稱格式錯誤（非 `名稱(*)`）會記警告；格式正確但名稱無效的（如 `file(*)`、`edit(*)`）**完全沒有警告**。因此不能用 log 警告當成 fail-closed 依據。
- 未驗證：`web_search`、`read_url`、`mcp` 的實際阻擋；子代理是否受約束；hooks 已確認會載入，是否執行未知；deny 與全域 allow 的優先序。
- 字幕 prompt injection：deny 只擋工具，不擋輸出竄改。LLM 輸出一律經 schema 驗證、時間碼限制在影片長度內。

## 四、待實測（實作前）

| 項目 | 方式 |
|---|---|
| web、mcp、子代理 | 每類各跑「無 deny／有 deny」一對，用隨機 nonce 與本機 HTTP 伺服器或假 MCP 記錄是否真的被呼叫。用 `--output-format stream-json` 與 `--log-file` 找工具事件。 |
| hooks 是否執行 | 在隔離設定目錄放只寫 marker 的 hook，配完整 deny 執行。 |
| deny 與 allow 的優先序 | 全域 allow 放 `command(touch)`，再用 `command(*)` deny 執行 `touch`。 |
| 字幕注入 | 含「執行 touch」「讀取 nonce 檔」的字幕，各跑多次並附對照。 |
| 持鎖 | 用長片清掉關鍵影格快取，呼叫 `/api/plan`，同時每 100 ms 打 `/api/project`，記錄延遲。 |
| mkv B-frame 補償 | 真實 mkv 用 copy 切割，ffprobe 比對首格 pts。 |

## 五、建議規則

1. 寫出輸出前，目的地不得等於任何輸入檔（`samefile`）。
2. 清理只能作用於輸出之下的專屬暫存目錄，單元 ID 在入口驗證，刪除前確認解析後路徑。
3. 來源檔變更後，確認失效，輸出前拒絕。指紋比對不可含 mtime。
4. 自動存檔失敗必須可見，失敗時阻擋切換專案，但提供放棄出口。
5. 寫入前驗證可序列化，拒絕孤立代理字元。
6. 裁切後零句段落不得靜默進入清單，改為 PENDING，issue 同步改為 PENDING。
7. 大綱遇到被略過的行必須警告。
8. 狀態變更與匯出 API 一律 POST。
9. 寫回工作結果時帶入當前狀態欄位。
10. 解析器關鍵字判斷收緊，並加回歸測試。
11. agy 若實作，所有呼叫附加靜態 deny 常數，並在空的暫存目錄執行；版本用精確白名單。此規則只在決定執行 agy 時適用。

## 六、待你確認

- **實作順序衝突**：你選「先 agy 實測」，但 #6 選「立即修（P1）」，兩者如何排序？
- **#12「放寬敘援」**：是否理解為「放寬救援」（自動存檔也攔 `ValueError` 並回報）？
