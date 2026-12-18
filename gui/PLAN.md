# Desktop GUI 整合實作計畫

狀態：Q43–Q52 已確認；使用者於 2026-12-13 指示「按照計畫實作」，已依本計畫完成程式並更新 Draft PR #6。匯出頁為 JSON → MongoDB，沿用既有 exporter；爬取與匯出共用一個互斥背景任務槽。Linux offscreen Qt、子程序與本地真實 MongoDB 已驗證；Windows／macOS 與可見桌面驗收尚未執行。實際覆蓋與限制見 [REVIEW.md](REVIEW.md)，操作與平台驗收見 [TESTING.md](TESTING.md)。

## 1. 目標與已確認決策

| 決策 | 定案 |
| --- | --- |
| 入口與程式位置 | 根目錄 GUI.py 啟動，GUI 模組位於 gui/，使用 Qt5 或類似框架。具體框架選 PySide6／Qt Widgets。 |
| Q43 資料範圍 | 選定本地資料工作目錄，預設讀其中 places.json 及清單快照，可分別指定路徑。所有／所屬清單只代表已載入本地資料。 |
| Q44 快照版本 | 每個 listId 以 capturedAt 最新完成版為主，可切換舊及未完成快照。地點反向所屬清單預設依各清單最新完成版。 |
| Q45 平台優先順序 | Windows > macOS > Linux；Linux 驗證不能替代另外兩個平台。 |
| Q46 執行模型 | 每次一個背景爬取任務，執行中仍可瀏覽資料；依後續 Q52，爬取與匯出合併為一個互斥任務槽。 |
| Q47 停止 | 合作式安全停止，在安全檢查點保存成果並清理；瀏覽器／API 請求可能要先返回，不保證立即停止，不強殺程序。 |
| Q48 評論 | 首版提供唯讀評論列表，預設數量與現有預設相同，目前是 70。 |
| Q49 任務中關閉視窗 | 提供取消關閉／繼續執行與安全停止後關閉；預設選項是安全停止後關閉，視窗等任務保存與清理結束才關閉。 |
| Q50 載入更多 | 可載入更多已保存本地評論；需要更多 Apify 資料時必須由使用者手動重新啟動爬取。翻頁與瀏覽不觸發 Apify。 |

Q51 明確變更原先「GUI 暫不處理 MongoDB」界線：新增匯出頁將既有 JSON 寫入 MongoDB；地點／清單／評論瀏覽仍使用本地 JSON，不新增 DB 資料瀏覽畫面。爬取頁仍保存 JSON，DB 寫入由匯出頁明確觸發，不因新增本頁就自動啟用 main 的 exportMongo。範圍仍不包含資料編輯、Google Maps 回寫、任務佇列、平行爬取、安裝程式或獨立執行檔打包。首版使用原始碼入口 `python GUI.py`。

## 2. 已查明的基底與限制

規劃分支已同步 main `ab59bba`。PR #5 已合併，本地 places.json 包含累積 reviews；PR #4（批次）仍未合併，不能假設 main 已有 run journal、--new-run 或 --run-id。實作／合併前須依當時 main 再檢查。

- 基底 main 的 capture_list、enrich_snapshot 沒有 progress callback 或 cancel token；本 PR 已在共用後端增加可選 cancel_requested／on_progress hooks，exporter 亦沿用同一控制範圍。未傳入時保留 CLI 行為。
- capture 會原子更新 partial.json；enrich 會逐 URL 保存成功結果，但現有 stdout 報告只在階段結束後產生。
- QThread.quit/requestInterruption 不能中斷不檢查 token 的同步工作；強殺 thread／process 不保證 Python finally、Selenium quit 或最新狀態落盤。
- Windows 的一般 process terminate 不等同 KeyboardInterrupt，因此停止設計不依賴 POSIX signal 或強制結束。
- places.json.listIds 沒有清單名稱、檔案路徑或成員資料；必須讀取實際快照，不能僅憑 listIds 建立所屬清單。
- 舊快照的 placeId 可能仍為 null；地點字典主 URL 也可能在合併時消失。雙向導覽須使用保留的 URL 別名與一致的已知 placeId，不按名稱猜測。

## 3. 畫面與導覽

主視窗頂部固定顯示資料工作目錄及載入狀態；主要導覽是「爬取」、「所有地點」、「所有清單」、「匯出」，另提供詳細頁及返回功能。一般檢視與評論均為唯讀。

### 爬取頁

- 選擇 capture／enrich／all；只顯示或啟用該模式有效的參數。
- 表單提供 URL／輸入快照、輸出位置、listId、places 檔案、評論爬取上限、語言及 richDetail；瀏覽器固定顯示。
- 開始、停止、狀態／已處理數、日誌、結果檔位置；停止中不接受新的開始。
- capture 以已發現／已成功／失敗與可知的預期總數呈現；未知總數及 Apify 等待階段顯示等待／階段狀態，不虛構百分比。爬取完成和 JSON 保存完成也須區分。
- 付費及快取選項以欄位說明解釋實際用途；不另外新增重複的付費確認流程。工作啟動與參數變更由使用者明確操作。

### 匯出頁：JSON → MongoDB

這是獨立的 DB 寫入入口，重用既有 export_snapshot/full_dump_place。爬取頁原本就產出 JSON；此頁不再新增一套本地 JSON 另存流程，也不為匯出補爬 Apify。

| 區塊 | 具體設計 |
| --- | --- |
| 來源 | 預設目前資料工作目錄，顯示並可另選 places.json；單清單模式另選完成快照，顯示檔案路徑、listId、名稱、capturedAt 及完成狀態。 |
| 範圍：單清單 | 使用 export_snapshot，匯出指定完成快照、它引用的地點及評論；不帶入其他清單的地點。舊快照仍受既有 DB 版本規則保護，不能覆蓋新清單。 |
| 範圍：全部地點 | 使用 full_dump_place，匯出來源 places.json 中全部地點及評論；不匯出所有清單，也不修改 lists/[list_id]。不要求選清單快照。 |
| DB 目標 | 顯示 MongoDB 連線來源與目標 database，沿用 MONGODB_URI/MONGODB_DATABASE 及現有環境變數優先規則；database 可明確指定。URI 以遮蔽形式呈現，不將密碼或完整敏感 URI 放入偏好／日誌／任務報告。 |
| 範圍摘要 | 執行前顯示實際來源及本地候選清單／地點／評論數；不受表格搜尋、可見列或評論前 70 筆截斷。來源候選數不冒充 DB 實際新增數。 |
| Trigger | 「開始匯出」；先驗證來源與目標，明確點擊後才執行。不因切頁、預覽、選清單或完成爬取就自動寫 DB。 |
| 執行狀態 | 背景顯示來源驗證、DB 寫入、評論與計數、清單完成等可取得階段及分項結果；沒有實際進度事件時不偽造百分比。 |
| 結果 | 呈現 places/reviews/items 的新增、更新、略過、衝突、失敗及清單完成狀態；可按相同來源手動重試，重用既有冪等與版本保護。 |

沿用既有 MongoDB 定案，不重寫匯出規則：

- 未完成清單不提供單清單匯出；無詳情的有效最小地點可以匯出。
- 地點／評論依來源時間更新，舊資料與空詳情不清空新版，有衝突保留 DB 並回報。
- places 不刪除；評論不因本次來源未出現就刪除；新版清單移除的成員直接刪除，屬單清單更新。
- 保留部分成功寫入，不跨 collections 回滾。本次寫入未完成時不可宣稱該版本已完整匯出，發布／查詢狀態沿用後端規則，成功重跑補齊；full_dump_place 不改既有清單狀態。
- 只讀來源 JSON，匯出不改寫來源、不呼叫 Selenium/Apify。需要更多評論時仍要回爬取頁手動啟動。
- 匯出也採合作式安全停止：待當前 DB 請求返回，在安全邊界保留已寫成果、清理連線與 lease，再結束。沿用 Q33/Q47/Q49，不將強殺當回滾；exporter 已補可選停止／進度 hooks。
- 依 Q52，爬取／匯出互斥：任一任務執行或停止中，兩頁的開始按鈕都不能建立第二個任務；資料瀏覽仍可使用。

### 所有地點與地點詳情

- 表格列出名稱（若無則用 URL）、地址／評分（若有）、詳情狀態、已知 ID、目前所屬清單數，支援本地搜尋與排序。
- 詳情顯示可取得的地址、聯絡資訊、營業狀態／時間、評分、Google 總評論數及本地已保存評論數；缺欄位顯示未知，不以 0 或空白冒充有資料。
- 顯示 URL 別名、原始來源欄位的唯讀展開區，以及可明確點擊的 Google Maps 外部連結。
- 所屬清單可點擊到清單詳情；預設是各 listId 最新完成版。來自歷史快照的導覽保留原始返回位置，不混稱為目前成員關係。
- 不因打開詳情而補爬 Apify。

### 評論區

- 預設每頁 70 則，與目前後端預設對齊；參數來源與 CLI 預設建立一致性檢查，避免未來只修改一邊。
- 可繼續載入／分頁本地評論，按可取得的發布時間排序；無發布時間仍保留，明示未知。展示評分、文字、來源發布時間；抓取時間另標示，兩者不混用。
- 相容地點層級累積 reviews envelope 與舊 details.reviews，按 reviewId／抓取時間處理重複；來源缺 ID／內容衝突不以作者或文字猜成同一則，保留可查看的原始資料與來源提示。
- 顯示已載入／本地可用數；Google reviewsCount 不代表已下載數，也不代表 GUI 能從本地載入的數量。
- 本地沒有更多時，提示可到爬取頁調整上限並手動重新執行；不直接從「載入更多」觸發網路請求。
- 要重新取得已快取詳情／更多評論，須讓使用者在爬取頁明確設定 richDetail，沿用既有「更改評論數不使快取失效」規則。GUI 不偷偷打開強制刷新或替使用者啟動任務。
- 爬取 max_reviews 與評論頁大小是兩個參數。max_reviews=0 不會清空已保存評論，也不應讓本地評論不能查看。

### 所有清單與清單詳情

- 以 listId 分組，列表顯示名稱、來源、目前完成版本時間、狀態及項目數；可切換同 ID 的歷史／未完成快照。
- 若只找到未完成快照，標示尚無完成版並允許檢視其已有項目，不把它算成目前完成清單。
- 保留每項原始 position 與重複地點，不因地點去重而合併清單位置；issues 中失敗位置另顯示，不能把 items 的列號當作原位置。
- 點擊項目進入地點詳情。找不到共用地點時顯示原 URL 與未解析狀態，不偽造詳情／關聯；已註冊 listId 卻無快照時顯示缺少本地快照。
- 返回時恢復原先頁面、快照選擇、搜尋與捲動位置。

```mermaid
flowchart LR
    Run[爬取頁] --> Worker[單一背景 worker]
    Worker --> Files[本地 JSON 與檢查點]
    Files --> Lists[所有清單]
    Files --> Places[所有地點]
    Lists --> ListDetail[清單版本與各項位置]
    ListDetail --> PlaceDetail[地點詳情與本地評論]
    Places --> PlaceDetail
    Files --> Export[匯出頁：來源與範圍]
    Export -->|明確點擊開始，與爬取互斥| Worker
    Worker --> Destination[MongoDB：匯出任務才使用]
    PlaceDetail -->|所屬清單| ListDetail
    PlaceDetail -->|手動前往設定，不自動爬取| Run
```

## 4. 資料讀取與刷新

- 使用資料工作目錄；預設 places 為其下 places.json，清單掃描指定目錄的 JSON，提供是否包含子目錄及手動加入快照的選項。路徑解析成絕對路徑，不受 GUI 啟動時 shell 的 cwd 影響。
- 依 schema 辨識快照，不把 places、journal、診斷／設定檔或任意 JSON 當清單；partial 快照依狀態納入版本切換，不作 enrichment 輸入。
- 最新完成版按有效 capturedAt 比較；未知時間或同時間內容不同的候選顯示衝突，不默默使用檔案修改時間替代來源版本。
- 建立只在記憶體內的 URL／placeId 查找及 place-to-list 反向索引。反向關係由最新完成版建立，來源檔案與歷史快照不被 GUI 改寫。
- 任務產生的新結果路徑即時納入資料來源；即使使用者指定在掃描範圍外，也不能爬完卻在 GUI 找不到。
- 提供手動重新載入；任務檢查點／結束／停止後自動刷新，檔案變動以 debounce 合併。保留仍可解析的選取項，不以可能變動的 primary URL 當永久 UI ID。
- JSON 讀取及反向索引建置使用背景資料載入器，只有主 Qt thread 更新 widgets；多次刷新可合併，不能讓舊載入結果覆蓋新資料工作目錄。
- 初次沒有資料顯示空狀態並可開始 capture。單檔損壞／移除不使整個 GUI 崩潰；列出來源錯誤，保留最後可讀資料時必須標示尚未刷新，不能宣稱畫面是即時完整狀態。
- 可記住工作目錄、明確加入的資料路徑及視窗／檢視偏好；不保存明文 Token，richDetail 不因上次曾使用就默默成為新工作階段的強制刷新預設。

## 5. 參數與環境契約

| 參數 | 模式 | 預設／規則 |
| --- | --- | --- |
| list_url | capture、all | 必填公開清單 URL |
| snapshot | enrich | 必填完成快照；可由已載入清單選擇 |
| output | capture、all | 預設在資料工作目錄產生獨立檔名，沿用 capture 命名／拒絕覆蓋規則 |
| list_id | capture、all | 選填，明確沿用已匯入 ID；不能因來源 URL 相同就自動換成更新模式 |
| places_path | 全部 | 資料工作目錄下 places.json，可指定其他檔 |
| max_reviews | enrich、all | 70；0 不抓新評論 |
| language | enrich、all | en，可指定 |
| richDetail | enrich、all | false；手動選擇才重新取得快取詳情 |

.env／環境變數載入沿用專案契約，既有環境變數優先；不要求 GUI 工作目錄與程式目錄相同，也不將 Token 寫入任務 JSON／日誌。參數錯誤在開始前顯示，不以 shell 命令拼接傳參。

PR #4 的 new_run/run_id 尚未納入 main；不預先建立無效控制項或假設可以恢復。實作／合併前若基底已有這些參數，需對照新增規則補齊相關流程及測試。爬取 worker 不自動啟用 exportMongo；DB 寫入改由匯出頁呼叫既有 exporter。瀏覽頁仍不使用 Mongo query helpers。

## 6. 背景任務與安全停止

採 PySide6 QProcess 啟動獨立、單次任務的 worker process；爬取 worker 呼叫共用 capture/enrich 及必要的 all 階段串接，匯出 worker 呼叫 export_snapshot/full_dump_place，不另寫完成判定、快取、版本或資料合併邏輯。依 Q52 共用唯一的背景任務槽，執行或停止中不能再啟動爬取或匯出；只有在保存／清理及 worker 結束後才釋放。

- 固定以 sys.executable 執行 gui.worker，不依賴使用者 PATH 中另一個 Python；從程式根目錄啟動 module，worker 收到已驗證的工作設定後採選定資料工作目錄。所有使用者路徑均明確解析，須測試含空白與非 ASCII 路徑。
- stdin/stdout 以結構化訊息傳遞工作設定、狀態／進度／結果與停止要求；控制接收器只設 stop event，主執行流程在安全邊界檢查。一般日誌經獨立通道顯示，避免把第三方 print 誤當事件。
- worker 不依賴 Windows console signal，不呼叫 QThread.terminate／process kill 作一般停止。
- 後端新增可選的 cancel/progress hooks，未提供時保留既有 CLI／Python API 行為。capture 在有效檢查點、開始下一個項目前檢查停止，走現有 interrupted 輸出及 Selenium 清理路徑。
- enrich 在啟動下一個 URL 前檢查停止；若 API 已回傳結果，先保存已取得資料再停止，不因停止丟掉已回傳的付費結果。
- all 的兩階段之間也檢查停止，不能在使用者停止後再自動啟動 enrichment。
- 瀏覽器等待／網路請求內尚未能檢查 event 時，GUI 保持停止中與可瀏覽，待請求返回後處理；不提供不實的停止秒數保證。
- 進度來源是後端事件及成功落盤的檢查點，不猜測 SDK 內部百分比；原子讀寫及既有 file lock 保留。

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Running: 驗證通過並開始
    Running --> Stopping: 停止或安全關閉
    Running --> Finished: 任務完成或失敗
    Stopping --> Finished: 保存並清理完成
    Finished --> Idle: 整理結果／允許新任務
```

- 關閉事件若有任務，提示「取消關閉，繼續執行」或「安全停止後關閉」，預設後者；選擇後記錄 pending-close，收到 worker 結束並整理結果才關窗。若已在停止中，不另啟動停止程序。
- 無任務時正常關閉；不加入 tray／關窗繼續背景跑的模式。
- GUI／worker 意外終止與正常安全關閉分開呈現。不能把最近寫為 running 的 partial 檔案改稱完成；顯示意外中斷及最後檢查點，保留既有檔案。
- 依 2026-12-14 的使用者決策，capture／all 支援明確勾選續跑：指定原輸出或 partial，沿用 listId／capturedAt，跳過成功位置，重試失敗及剩餘位置；清單須未增刪或排序。總數改變則停止保留 partial，完成才發布原正式檔。未選續跑仍須新輸出路徑。enrich 仍依現有 cache 規則手動重跑，不宣稱可以接回未保存 ID 的遠端 run。
- Apify 本機停止不新增遠端 abort；若批次 PR 已合併才依其既有 journal 契約恢復／顯示 ID。

## 7. 檔案與依賴

```text
GUI.py                    # root launcher，只負責啟動 gui.app
 gui/
   __init__.py
   app.py                 # QApplication、啟動及偏好設定
   main_window.py         # 導覽、返回上下文、安全關閉
   pages/jobs.py          # 爬取／匯出表單；地點、清單、詳情與評論組裝於 main_window
   models/                # Qt 表格／檢視模型
   repository.py          # JSON、版本選取、評論與雙向關聯
   tasks.py               # 爬取／匯出 QProcess 管理與任務狀態
   worker.py              # 爬取／匯出後端 worker，不建立 QApplication
   protocol.py            # 工作設定驗證
   loading.py             # 背景 JSON 載入
   PLAN.md
```

- GUI 依賴以可選的 gui extra 提供 PySide6，CLI 使用者不必因此安裝 Qt。
- GUI 模組保持在 gui/；只有共用停止／進度 hooks（包含 exporter）與必要的參數預設抽取修改既有後端，避免把 GUI 專用 widgets 依賴放進核心。
- .env、檔案鎖、來源時間、評論累積、快取與預設的現有測試保留；不能為了 GUI 改壞 standalone CLI。

## 8. 實作順序

1. 建立 repository 與 fixtures：檔案辨識、快照版本、別名與反向關聯、評論相容／分頁、損壞資料及刷新。
2. 建立 Qt 入口、主要頁面、匯出頁及詳細導覽，先以本地 fixtures 驗證讀取及雙向連結；匯出頁涵蓋 JSON 來源、單清單／全部地點範圍、MongoDB 目標及明確 trigger。
3. 加入共用後端的可選停止／進度 hooks，保留 CLI 行為並測試中斷邊界。
4. 建立 worker 訊息與 QProcess 控制器，串接 capture/enrich/all 及 export_snapshot/full_dump_place，保留既有參數、版本保護、日誌及結果刷新；爬取／匯出共用單一任務槽，驗證跨頁也不能重複啟動。
5. 完成停止、預設安全關閉、例外退出、工作目錄與偏好設定。
6. 依 Windows > macOS > Linux 進行平台驗收；依 spec/agents.md 對照完整流程、文件及所有呼叫端，更新 PR review 記錄。

## 9. 驗收計畫與交付界線

自動測試使用本地 fixtures、fake worker／crawler 與 DB adapter，不執行付費 actor；既有 exporter 的真實 DB 契約測試仍須保留：

- 多個 null placeId、URL 別名合併、重複位置、已移除歷史關係、registered ID 無檔、損壞 JSON 與空目錄。
- 最新完成版與歷史／partial 切換，清單→地點→所屬清單的返回上下文，未解析項目不亂連。
- 70 則預設、超過 70 則的本地載入、累積與舊評論格式、未知發布時間、評論瀏覽不發網路請求。
- 每個模式參數適用性、預設與 CLI 一致、爬取不暗中啟用 exportMongo、匯出目的 DB 與來源範圍、.env 位置與路徑含空白／Unicode。
- 背景執行仍能瀏覽，從爬取／匯出任一頁及重複點擊都不能啟動第二個任務；停止中仍保持互斥，保存清理結束才釋放。測試停止前／等待中／保存中／all 階段間的邊界，停止後不再開始後續工作。
- 關閉預設選項、安全等待及完成後退出、worker crash／不完整訊息／失去通道時不誤報完成，刷新不套用舊資料。
- 單清單匯出與 full_dump_place 的來源／範圍映射、非完整快照禁用、來源數與 DB 寫入數的區別；只點擊開始才連線／寫入，不觸發爬取。
- 匯出失敗／停止仍保留既有 DB 成果、清單未完成與 retry；URI 遮蔽與明確 database、一般瀏覽不讀 DB。真實 DB GUI 串接只使用明確的專用測試 database，不自動操作正式 DB。
- 所有既有 CLI／JSON／MongoDB 合約相關測試，以及 GUI 可選依賴不影響純 CLI 啟動。

可見桌面驗收：啟動 GUI.py、選工作目錄、走雙向連結與歷史快照、載入超過 70 則本地評論、操作參數與 fake 任務、觀察執行中瀏覽／停止／預設安全關閉。真實 Selenium 或 Apify 操作另列為真實服務驗證，不以 fake 通過宣稱已驗證，亦不為 GUI 驗收自動啟動付費爬取。

Windows 為主要驗收，macOS 次之，Linux 再次；若目前環境只有 Linux，須明列其他平台未實測，不能用 offscreen Qt 或 Linux 桌面代替 Windows／macOS 驗收。可見桌面測試與 offscreen 元件測試分開回報。

## 10. 匯出需求決策分支

| 問題 | 前置條件 | 狀態 | 定案／建議 |
| --- | --- | --- | --- |
| Q51 GUI 匯出目的地 | 已要求匯出頁，原不整合 MongoDB 的界線需重定義 | 已確認 | 使用者明確指定 JSON → MongoDB，爬取本來就保存 JSON。原不整合 DB 的限制對匯出頁被取代，瀏覽頁仍使用本地資料。 |
| Q52 爬取與匯出能否同時執行 | Q46 只定案單一爬取任務，Q51 新增 DB 寫入任務 | 已確認 | 共用一個背景任務槽：爬取與匯出互斥，執行中仍可瀏覽；安全停止／關閉等待目前唯一的任務保存與清理完成。 |

目前只有本計畫與決策紀錄更新；尚未開始功能實作，Qt 測試與上述驗收尚未執行。Q43–Q52 均已確認，沒有新的未決需求；完整整合計畫待最後共同理解確認。本次仍僅規劃，未授權開始 GUI 實作。
