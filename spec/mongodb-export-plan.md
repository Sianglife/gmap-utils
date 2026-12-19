# MongoDB export 實作計畫

狀態：使用者已確認 Q22–Q42 及整合計畫，授權提交新分支、實作與測試，完成後開 draft PR。以下為定案計畫；實作及驗收狀態另記於文件末尾。

## 1. 目標與範圍

- 獨立 `export-mongo.py` 從本地 JSON 匯出一份完成清單與引用地點；export 不呼叫 Selenium 或 Apify。
- `full_dump_place` 匯出全部本地地點及評論，不更新清單 collections。
- `main.py capture/enrich/all --exportMongo` 在流程最後匯出。完成清單可匯出，即使 Apify 部分失敗；原爬取失敗退出碼不可被 DB 成功掩蓋。capture 未完成或 Ctrl+C 不自動匯出。
- MongoDB 使用 `lists`、`places`、`reviews` 及每份清單自己的 `[list_id]` collection。查詢使用目前發布的清單版本。完整清單 JSON 另存於 `list_snapshots` GridFS；詳情與評論只保留目前內容。
- 納入爬取階段評論保存調整，所有已取得評論仍保存在既有 `places.json` 中，不新增 reviews.json。
- places 一律不刪除；評論不因本次來源未出現而刪除。新版清單移除的成員直接從 `[list_id]` 刪除。

範圍外：DB 回寫 Google Maps、GUI、完整備份／還原、評論刪除同步、付費爬取補齊、一般歷史版本查詢。原已丟棄且沒有原始備份的評論，無法由 export 還原。

## 2. 現況與差異查證

規劃基準：本地 main `41b7e75`。`mongodb_export.py` 僅有 NotImplementedError；pyproject 未包含 MongoDB driver。批次 PR #4 仍開啟，不能假設 main 已有其 run journal；實作時要核對當時基底，將評論保存接到實際使用的單筆／批次入口，不重做批次功能。

| 項目 | 既有爬取 JSON | 本方案 |
| --- | --- | --- |
| 地點識別 | 第一個匹配 URL 作字典鍵、保留 URL 別名，placeId 可空 | DB 穩定內部 ID；按已知 placeId／URL 別名匹配 |
| 相同地點合併 | 移除重複字典項、寫一筆合併結果 | DB 保留舊地點，指向主紀錄，維持已有引用 |
| 清單引用 | 原始 URL、位置、當時已知的 placeId；不回寫舊 JSON | `[list_id]` 保留 URL/位置並引用 DB 地點 ID，可解析合併指向 |
| 詳情同時間衝突 | max 採先遇到的紀錄，無衝突報告 | 保留 DB 並回報衝突 |
| 評論 | 只保留被選中的一份 details；不合併多紀錄／舊版評論 | 同一 places.json 內累積所有已取得評論，DB 拆成 reviews |

歷史 git 樣本 `93fb5c6:examples/apify_details.csv` 有 100 則評論，皆含 reviewId、reviewerId、reviewUrl、publishedAtDate；評論本身沒有 scrapedAt/lastEditedAt。這是樣本查證，不是所有 Apify 回傳的欄位保證。

## 3. 本地資料調整

保留現有 places.json 頂層 listIds/places、各地點 urls/placeId/details，以及清單快照格式。擬在同一地點紀錄內新增累積 `reviews` 區塊，每項保存原始 review、原始 URL 及 `fetchedAt`；details 暫保持現有格式相容，export 不把其內嵌評論複製到 DB places。

- 處理 Apify 回傳時，先檢查單地點多個不同 placeId 的衝突；只有可安全關聯的資料才能存入該地點。
- 從所有有效回傳紀錄抽取評論，再選最新地點詳情；不能先選一筆 details 才抽評論。
- 合併相同地點 URL 別名時，同時合併累積評論，不遺失原字典項中的評論。
- 以邏輯地點＋reviewId 去重，按抓取時間更新同一則評論；保留完整來源評論及發布時間，不存每次編輯版本。
- fetchedAt 優先使用該來源紀錄有效的父層 scrapedAt；沒有時使用首次取得該批結果的觀察時間並落盤。重讀 dataset／重跑 export 不得重設時間，否則舊資料可能被誤判為新版。
- 舊檔只有 details.reviews 時，讀取並納入累積資料；若無可證實的抓取時間，保留未知，不以遷移／export 時間補成新版。
- 缺少 reviewId 的評論仍保存在本地原始資料中，匯出時逐筆報錯，不用作者／文字猜身分；其餘可識別評論繼續。
- PlaceStore 鎖與原子 JSON 寫入維持，評論累積與地點合併在同一次儲存操作完成。export 本身不改寫來源 JSON。

## 4. MongoDB schema 與索引提案

### lists：每個 listId 一筆

- `_id`：原 listId。
- `name`、`sourceUrl`、`capturedAt`、來源完整性計數及必要問題／警告。
- `snapshotHash`：辨識同版重跑或同時間不同內容。
- `exportStatus`：writing/failed/completed；`pendingCapturedAt`、匯出 token 等欄位區分已知來源版本與未完成嘗試。
- 不內嵌整份 items 或評論，避免文件無限制增長。

### places：共用地點與評論計數

- 穩定 `_id`、`urls`、可空 `placeId`、`details`、`scrapedAt`。
- details 移除 reviews；來源評論總數正規化為頂層 `reviewsCount`。
- `storedReviewsCount`：DB 實際收錄的去重評論數；`reviewsCountStatus` 表示是否已完成重算。
- `canonical` 及 `mergedInto`：主紀錄／轉向紀錄。轉向紀錄不刪除，既有引用可持續解析。
- 主紀錄的非空 placeId 與 URL 別名使用適當的部分唯一索引；未知 ID 不可因 unique null 而阻擋多個地點。
- 不保存評論全文或評論陣列。其他地點欄位保留，不因拆評論而丟失詳情。

### reviews：每個邏輯地點＋reviewId 一筆有效評論

- `_id`、`placeRef`、`reviewId`、`fetchedAt`。
- `publishedAtDate` 保留來源發布時間；`publishedAt` 保存可解析的 BSON 日期供 DB 排序，原始字串仍在 data。完整原始評論放 `data`，包含文字、評分、作者、照片及店家回覆等來源欄位。
- 唯一識別為主地點＋reviewId；索引支援按 placeRef、發布時間／抓取時間分頁查詢。
- 地點合併後，評論歸屬與計數解析到同一主地點；若已有兩筆相同 reviewId，依版本規則選有效紀錄，重複紀錄可保留轉向標記，不把它當第二則評論計數。不同內容且版本不明則報衝突。
- 一般查詢與 storedReviewsCount 只計算有效、去重紀錄，不累加轉向紀錄或同版重跑。

### [list_id]：每個清單位置一筆

- `_id`/`position`：1-based 位置，穩定支援同一快照重跑；`placeRef`、`googleMapsUrl`、既有 note、來源版本及匯出 token。
- 保留重複地點在不同位置出現，不以 placeRef 唯一化清單。
- 依 placeRef 建索引。新版成功替換後，移除不再存在的位置；刪除不連帶影響 places/reviews。
- 接受資料庫允許且不與 lists/places/reviews/system namespace 衝突的 listId；不合法時匯出前報錯，不擅自改名。

## 5. 新舊版本規則

| 對象 | 版本依據 | 寫入規則 |
| --- | --- | --- |
| 清單 | capturedAt | 較新可更新；較舊不覆蓋；同時間同內容為冪等重跑，不同內容保留 DB 並報衝突 |
| 地點詳情／來源評論總數 | scrapedAt | 較新可更新；舊資料及空詳情不清空有效新版；DB 無該筆仍可新增 |
| 個別評論 | fetchedAt | 抓取時間較新可更新，發布時間仍保留；舊資料不覆蓋新版 |
| DB 評論數 | DB 實際有效評論 | 評論去重寫入後重算，不以 Google 總數、本次輸入數或 inserted 數代替 |

詳情／評論兩份內容一致時為略過；但評論若在較新來源時間再次觀察到相同內容，仍推進 fetchedAt，避免之後較舊編輯回蓋。同時間不同內容或雙方都沒有可比較時間時保留 DB、回報衝突。已知有效時間優先於未知時間；舊資料的 URL 別名等識別資訊仍可安全合併，但不能藉此覆蓋新版內容。地點與評論獨立比較：某份舊地點快照中仍可能含 DB 尚未收錄的評論，不能因地點詳情略過就整批丟棄評論。

## 6. 正常流程、失敗與中斷

單清單模式：

1. 讀取完成快照及 places.json，先驗證 schema、引用、collection 名稱、版本時間及可編碼性。沒有共用地點紀錄等輸入錯誤明確報錯，不自行爬取或捏造詳情。
2. 取得 DB 連線、確認索引；檢查清單版本，避免舊檔改動新版清單成員。
3. 對本次可更新的清單設匯出未完成狀態；以版本條件與匯出 token 防止並行／過期寫入把新內容蓋回舊版。偵測競爭即停止受影響清單並回報。
4. 解析或新增主地點，按版本更新詳情／別名，處理必要的地點轉向。
5. 逐筆 upsert 評論，保留來源本次未出現的舊評論，再按有效去重結果重算 DB 評論數。
6. 寫入清單成員，保留所有位置；相關寫入成功後才刪除本次已移除的清單項目，刪除條件不得命中新版來源的項目。
7. 全部必要寫入成功後，將清單標為 completed 並發布本次版本；否則標為未完成，回報成功／略過／失敗項目。

- 已確認允許非原子寫入：成功資料保留在 DB，不跨 collections 回滾；失敗清單可能暫時混有新舊項目，一般查詢必須排除未完成清單。
- 重跑相同命令可補齊，不重複新增，不因 DB 失敗重跑 Apify。Ctrl+C／網路中斷保留已寫成果，writing 狀態也視為未完成，重跑時修復。
- 較舊清單不能因一次 export 將 DB 較新已完成清單標成 failed；仍可獨立處理安全的地點／評論補充。
- full_dump_place 只做地點、評論及計數步驟；逐筆失敗保留其他成果，不改 lists/[list_id] 的完成狀態。
- 計數重算失敗時不可宣稱舊數字即時正確：保留舊值並標記待重算，重跑修復。
- 拆出 reviews 降低大文件風險；單則評論或非評論詳情仍超過 BSON 限制時，逐筆拒絕並回報，保留來源及 DB 原資料，不自行截斷內容。

## 7. 介面與設定提案

```sh
# 一份清單及其地點／評論
python export-mongo.py export list.json --places places.json

# 全部本地地點／評論，不處理清單
python export-mongo.py full_dump_place --places places.json

# 現有流程最後追加單清單 export
python main.py capture "PUBLIC_LIST_URL" -o list.json --exportMongo
python main.py enrich list.json --places places.json --exportMongo
python main.py all "PUBLIC_LIST_URL" -o list.json --exportMongo
```

- 腳本及 main 共用 Python 模組函式，不以 shell 子程序拼接執行命令。
- 新增 PyMongo driver；URI 由 `MONGODB_URI`，資料庫由 `MONGODB_DATABASE` 或具名選項設定。缺設定時明確報錯，不預設寫入不明資料庫。
- 沿用專案 `.env` 載入及現有環境變數優先規則；日誌不輸出含密碼的 URI。
- 對單機 MongoDB 與 Atlas 使用同一 driver，不要求 replica-set transaction；跨 collection 原子性不是本階段承諾。
- JSON 報告分別列出 places/reviews/list items 的成功、略過、衝突、失敗及清單完成狀態。退出碼：0 完成、1 有失敗／衝突、130 中斷；main 保留先前階段的失敗狀態。

## 8. 實作順序與交付

1. 整理版本比較、來源驗證、識別及資料轉換函式，定義四類 collection 與索引。
2. 擴充 PlaceStore，在同一 places.json 累積所有有效回傳評論；保留 ID 缺漏原始資料與來源時間，支援舊格式讀取及 URL 合併。
3. 將爬取評論保存接到實作當時的 enrich／批次恢復流程，確保重讀 run 不變造 fetchedAt、不漏掉多筆回傳評論。
4. 實作 DB places/reviews upsert、版本保護、轉向、計數與 full_dump_place。
5. 實作 lists/[list_id] 替換、成員刪除、未完成狀態及冪等修復；驗證競爭處理。
6. 實作 export-mongo.py 與 main --exportMongo、設定／報告／退出碼。
7. 補齊離線測試、真實 MongoDB 整合測試及操作文件，最後再做程式交付／PR；本次依使用者授權完成實作與 draft PR。

## 9. 驗收

離線測試：

- 無詳情地點、nullable placeId、URL 別名、重複位置、地點轉向與不同已知 placeId 衝突。
- 舊新／同版／缺時間比較，空值保護，評論抓取與發布時間分離。
- 多份 Apify records 的評論全部保留、跨次累積、同 ID 更新、缺 ID 保存及報錯；舊 JSON 格式相容、重播不改觀察時間。
- 兩種總數分離，評論去重後重算、地點合併後不重複計數、計數失敗可修復。
- full_dump_place 不改清單、單清單不帶入無關地點；清單移除直接刪除但 places/reviews 保留。
- 各寫入步驟錯誤／Ctrl+C／網路回應遺失後重跑，狀態不誤標完成、不重複新增；舊版與並行來源不能回蓋新版。
- BSON 超大逐筆報錯、缺配置、collection 名稱衝突、CLI 旗標與既有失敗退出碼。

實際 DB 驗收使用專用測試 database 與現有本地 fixtures，不需啟動付費 Apify：

1. 匯入含最小地點與評論的完成清單，核對四類 collection、引用及兩種計數。
2. 原樣重跑，文件與評論數量不增加；舊來源不能覆蓋新內容。
3. 匯入較新清單移除一個位置，只刪該成員，places/reviews 不減少。
4. 模擬兩個未知 ID 地點後來合併，舊引用可解析、評論不重複計數。
5. 於中途停止程序／DB，確認部分成果仍在、清單未完成；恢復後重跑補齊。
6. full_dump_place 前後比較 lists/[list_id] 不變；修改評論後驗證更新時序與發布時間保留。

執行真實 DB 寫入須有測試連線與明確測試 database；沒有環境時如實標示未驗證，不以 mock 代替實際 DB 驗收。

## 10. 決策依據與完成狀態

需求依據為 spec/decisions.md 的 Q22–Q42 及後續更正；最新版答案優先，已取消的 full_dump 全清單匯出、快照歷史、active:false、不拆評論、獨立 reviews.json 都不再納入。

使用者已確認整合計畫並授權實作與 draft PR；不得將尚未執行的測試或實際 DB 驗證宣稱通過。

## 實作與驗收紀錄

- 已實作 PlaceStore 同檔評論累積、來源觀察時間、獨立 exporter／main hook、四類 collection、版本與引用保護、分離評論與計數、失敗修復及查詢輔助函式。
- 依 agent 指引完成需求／程式／文件對照，見 mongodb-export-review.md；不是僅以測試通過取代設計檢查。
- 真實 MongoDB 驗證使用任務專用本地 MongoDB 8.3.17，不涉及正式 DB 或付費 actor。完整結果與限制記在 review 文件及 PR。
- PR #4 尚未合併，因此本分支接到目前 main 的 enrich 路徑。save_details 保持既有參數相容，另接受 observed_at，未來整合批次流程時須保留其來源時間傳遞；若父層 scrapedAt 已存在，直接沿用。不能把不存在的批次整合測試宣稱已執行。
