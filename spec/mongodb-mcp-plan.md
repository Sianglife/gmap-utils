# MongoDB MCP server 實作計畫

使用者已確認整合計畫，並指示暫緩實作。各題決策見 [decisions.md](decisions.md)。

## 目標、範圍與現況

在 Windows Codex 桌面版透過本機 `stdio` 啟動 MCP server，讓使用者能從自己的 Google Maps 收藏找地點、比較評分及查看營業資訊。MongoDB 可以在本機或既有遠端主機。MCP 只提供清單目錄、地點搜尋與單筆詳情，使用指定資料庫的獨立唯讀帳號。

第一版涵蓋目前已發布、匯出完成的清單及其引用地點。歷史快照、清單外地點、逐則評論、收藏備註、原始 MongoDB 文件、寫入操作、爬取、遠端 MCP 傳輸及多人存取在本階段範圍之外。營業時間來自已有資料，歇業狀態代表 Google 的歇業標記。兩者都不推算即時營業狀態。

規劃基準是本地 `feat/new-gui` 的 `a0833fa`。現有 Viewer 與 CLI 共用 `gmap_utils.query`。`lists` 保存清單目錄，清單成員分散在各 `listId` collection，`places` 保存共用地點與合併後的轉址。現有單筆詳情會查評論，也未驗證清單歸屬。MCP 將共用發布版本、地點解析、排序與歇業判定等底層規則，再加上跨清單查詢和固定欄位的輸出。沿用既有 MongoDB 結構與索引。 [查詢程式](../src/gmap_utils/query.py) · [MongoDB 匯出契約](../README.md#mongodb-export)

## 啟動、設定與匯入

新增 `mcp` 選裝依賴，使用官方 Python SDK v2 與 Python 3.11 以上。`gmap-utils` 本體保留 Python 3.10 支援，Windows 端到端測試使用專案 Conda 的 Python 3.14。透過 `python -m pip install -e ".[mcp]"` 安裝後可用 `gmap-mcp serve`。Codex STDIO 設定使用該 Python 環境的 `gmap-mcp` 絕對路徑，並傳入 `serve`。進程生命週期內共用一個 `MongoClient`，結束時關閉。`stdout` 用於 MCP 協議，診斷寫入 `stderr` 並移除憑證。 [Python SDK](https://py.sdk.modelcontextprotocol.io/#requirements) · [Codex 桌面設定](https://learn.chatgpt.com/docs/extend/mcp?surface=app#configure-in-the-chatgpt-desktop-app)

Windows 預設使用 `%LOCALAPPDATA%\gmap-utils\mcp.env`，可用 `--config` 明確指定其他位置。`mcp.env` 只管理 `URI` 和 `DB_NAME`，兩者必須有值才能啟動。讀取時不載入專案 `.env`，也不繼承匯出端的 MongoDB 環境變數。部署時只在 URI 中使用目標資料庫的唯讀帳號。Codex 設定和命令列參數只放啟動資訊及必要的檔案路徑。 [MongoDB 權限角色](https://www.mongodb.com/docs/manual/reference/built-in-roles/)

使用者可直接編輯 `mcp.env`，也可執行一次性匯入。例如只匯入資料庫名稱，並另外填入新建的唯讀 URI：

```powershell
gmap-mcp import-env --from-env .env --database-key MONGODB_DATABASE
```

若來源 URI 本身就是 MCP 專用唯讀憑證，可選擇同一次匯入兩個欄位：

```powershell
gmap-mcp import-env --from-env .env --uri-key MONGODB_URI --database-key MONGODB_DATABASE
```

專案既有 `.env.example` 使用 `MONGODB_URI` 與 `MONGODB_DATABASE`。如果來源檔實際使用 `MONGO_DB_URI`、`MONGO_DAtabase` 或其他鍵名，兩個旗標可指定檔案中的實際拼字。匯入把來源 `.env` 當作唯讀輸入，直接使用檔案中已有的欄位。匯入前驗證所有選中鍵是否存在且非空，以及 URI 是否為有效的 MongoDB URI。只把所選值分別寫入 `URI` 與 `DB_NAME`。寫入採原子更新，保留未選欄位。目的欄位已有值時保留原檔，使用者可用 `--overwrite` 明確更新選中欄位。指令輸出、錯誤及日誌一律遮蔽 URI。 [專案鍵名](../.env.example)

## 工具契約

| 工具 | 輸入 | 成功結果 |
| --- | --- | --- |
| `list_lists` | 選填 `offset`、`limit` | 可見清單的 `listId` 與名稱。名稱缺漏時仍提供 ID，名稱可為 `null`。按名稱、ID 固定排序。 |
| `search_places` | 選填 `listId`、`query`、`status`、`sort`、`order`、`offset`、`limit` | 分頁的地點摘要，含 `placeRef`、`placeId`（可空）、名稱、類別、Google Maps 連結、評分、來源評論數、歇業狀態及 `sources`。 |
| `get_place` | `placeRef`、Google `placeId` 或已收錄的 `mapsUrl`，三者擇一 | 可見地點的摘要欄位及地址、存檔營業時間、MongoDB 收錄評論數。含來源清單及位置。 |

- `search_places` 的文字查詢比對名稱、`categoryName` 及 `categories` 內的類別字串。去除輸入前後空白，使用不分字母大小寫的部分比對。省略或輸入空白可瀏覽；類別缺漏仍可按名稱搜尋。
- 指定清單時，預設按清單原始位置升冪，保留重複位置。不指定清單時，預設按名稱升冪，同一 canonical `placeRef` 合併為一筆。`sources` 各項含清單 ID、名稱及排序後的 `positions`。`get_place` 回傳該地點的所有可見來源。
- 可指定名稱、評分或來源評論數及升降冪。位置排序適用指定單一清單時。沿用 Viewer 的 `all`、`open`、`temporarily-closed`、`permanently-closed`、`closed` 與 `unknown` 篩選。數值缺漏固定排最後，並以穩定 ID 或位置保證並列時的順序。
- 清單和搜尋頁預設 `offset=0`、`limit=20`，`limit` 範圍為 1–50。回傳 `items` 與 `nextOffset`；無下一頁時 `nextOffset=null`。每次呼叫查詢當時發布狀態，翻頁之間若有新匯出，可從第一頁重新讀取。
- 地點缺詳情時仍保留收藏關係、已知 Maps 連結等欄位。Google 總評論數對應 `reviewsCount`。MongoDB 收錄數對應 `storedReviewsCount`，同步未完成、仍在合併或計數缺漏時回傳 `null` 和對應狀態。未知評分、地址和營業時間可為 `null`，歇業狀態缺漏為 `unknown`。這些回應以型別化 JSON 欄位輸出。 [評論計數語意](../README.md#mongodb-export) · [SDK 結構化輸出](https://py.sdk.modelcontextprotocol.io/v2/servers/structured-output/)

## 查詢流程與失敗處理

1. 讀取完成發布的清單目錄，鎖定該次查詢的清單 ID 與發布版本。僅接受目錄中的 `listId` 作為可見清單，讀取對應版本的成員；支援既有未版本化資料。地點依照現有 canonical 與轉址規則辨識，對重複引用重用解析結果。
2. 搜尋先比對所有選中的可見清單。指定單一清單時保留符合條件的各位置，跨清單時按 canonical 地點合併並累積來源清單及位置。完成篩選、合併與全體排序後再擷取當頁。分頁限制的是回應大小，完整跨清單排行仍需要掃描對應的發布成員。
3. `get_place` 先解析指定 ID 或已知 URL，再驗證該 canonical 地點的發布清單歸屬，包括仍指向合併前 ID 的成員。地點詳情只讀 `lists`、成員和 `places`；Maps URL 用於資料庫比對。URL 不觸發頁面抓取。
4. 回傳前重查涉及的清單版本與完成狀態。跨清單查詢也重查可見目錄，避免查詢期間新增、移除或切換清單造成部分排行。查詢設定整體時限；偵測到切版、MongoDB 暫時失聯或逾時時，回傳可重試錯誤。中斷或失敗未產生完整結果時不發送成功頁。
5. 可見清單零筆符合條件時回傳空頁；指定不存在或不可見的清單或地點時回傳 `not_found`，避免透露其是否存在於發布範圍之外。無效工具參數回報輸入錯誤。認證、設定、暫時連線、匯出衝突及資料完整性問題回報對應原因，其錯誤回應含 `retryable`。MongoDB 錯誤只映射到經遮蔽的訊息。

## 實作順序與驗收

1. 新增可選 MCP 套件入口及獨立設定。完成 `.env` 選欄匯入、原子更新、缺值診斷及憑證遮蔽；加入 Codex STDIO 啟動範例。
2. 在既有查詢層上提供可重用的發布成員與 canonical 地點讀取，保留 GUI／CLI 現有介面。完成地點可見性驗證、跨清單來源合併、欄位投影與版本重查。
3. 接上三個 typed MCP 工具。用 MCP client 測試初始化、工具列舉、參數驗證、結構化結果、錯誤與 stdio 關閉流程。
4. 用合成 MongoDB 資料驗證兩個已發布清單有同一地點、單一清單重複位置、canonical 合併轉址、只存在於 `places` 的地點、未完成清單、舊版成員、未知評分與營業時間、評論數待同步、跨頁排序和查詢期間切版。用例需驗證跨清單排行榜先全體排序才分頁，並保留所有來源清單。驗證既有 Viewer、CLI 與匯出測試。
5. 在獨立的測試 MongoDB 準備合成資料，以只讀帳號驗證三個工具都能讀取，並在測試資料庫確認該帳號不能寫入。用 Windows Codex 桌面版實測「從基隆美食收藏找評分最高的五家，附營業時間和 Google Maps 連結」及「跨收藏找拉麵店，列出分別來自哪些清單」。核對結果、來源與排序，並以一筆清單外地點驗證「查無」。

規劃已定案。程式實作暫緩，測試 MongoDB 與 Codex 桌面端到端驗收尚未執行。
