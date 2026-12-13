# Desktop GUI 整合實作計畫

狀態：Q43–Q50 已逐輪確認。使用者另要求新增匯出頁，來源／範圍／trigger 已納入規劃；匯出目的地依 Q51 待確認，整合計畫尚未最終定案。PR #6 目前是規劃 draft；尚未建立可執行 GUI、安裝 Qt 或執行 GUI 驗收。本次不以空殼 GUI.py 宣稱功能完成。

## 1. 目標與已確認決策

| 決策 | 定案 |
| --- | --- |
| 入口與程式位置 | 根目錄 GUI.py 啟動，GUI 模組位於 gui/，使用 Qt5 或類似框架。具體框架選 PySide6／Qt Widgets。 |
| Q43 資料範圍 | 選定本地資料工作目錄，預設讀其中 places.json 及清單快照，可分別指定路徑。所有／所屬清單只代表已載入本地資料。 |
| Q44 快照版本 | 每個 listId 以 capturedAt 最新完成版為主，可切換舊及未完成快照。地點反向所屬清單預設依各清單最新完成版。 |
| Q45 平台優先順序 | Windows > macOS > Linux；Linux 驗證不能替代另外兩個平台。 |
| Q46 執行模型 | 每次一個背景爬取任務，執行中仍可瀏覽資料，不啟動第二個爬取任務。 |
| Q47 停止 | 合作式安全停止，在安全檢查點保存成果並清理；瀏覽器／API 請求可能要先返回，不保證立即停止，不強殺程序。 |
| Q48 評論 | 首版提供唯讀評論列表，預設數量與現有預設相同，目前是 70。 |
| Q49 任務中關閉視窗 | 提供取消關閉／繼續執行與安全停止後關閉；預設選項是安全停止後關閉，視窗等任務保存與清理結束才關閉。 |
| Q50 載入更多 | 可載入更多已保存本地評論；需要更多 Apify 資料時必須由使用者手動重新啟動爬取。翻頁與瀏覽不觸發 Apify。 |

已新增獨立「匯出」頁需求，包含來源、範圍與執行 trigger；目的地尚待 Q51 確認。原先不整合 MongoDB 的決策目前仍有效，不能僅因新增匯出頁就啟用 DB 操作。其他範圍不包含資料編輯、Google Maps 回寫、任務佇列、平行爬取、安裝程式或獨立執行檔打包。首版使用原始碼入口 `python GUI.py`。現有底層依賴可能包含 Mongo driver，但 GUI 不建立連線或啟用 exportMongo。

## 2. 已查明的基底與限制

規劃分支已同步 main `ab59bba`。PR #5 已合併，本地 places.json 包含累積 reviews；PR #4（批次）仍未合併，不能假設 main 已有 run journal、--new-run 或 --run-id。實作／合併前須依當時 main 再檢查。

- capture_list、enrich_snapshot 目前沒有 progress callback 或 cancel token；GUI 的即時事件與安全停止需要在共用後端補可選 hooks，不只是把既有同步函式塞進 thread。
- capture 會原子更新 partial.json；enrich 會逐 URL 保存成功結果，但現有 stdout 報告只在階段結束後產生。
- QThread.quit/requestInterruption 不能中斷不檢查 token 的同步工作；強殺 thread／process 不保證 Python finally、Selenium quit 或最新狀態落盤。
- Windows 的一般 process terminate 不等同 KeyboardInterrupt，因此停止設計不依賴 POSIX signal 或強制結束。
- places.json.listIds 沒有清單名稱、檔案路徑或成員資料；必須讀取實際快照，不能僅憑 listIds 建立所屬清單。
- 舊快照的 placeId 可能仍為 null；地點字典主 URL 也可能在合併時消失。雙向導覽須使用保留的 URL 別名與一致的已知 placeId，不按名稱猜測。

## 3. 畫面與導覽

主視窗頂部固定顯示資料工作目錄及載入狀態；主要導覽是「爬取」、「所有地點」、「所有清單」、「匯出」，另提供詳細頁及返回功能。一般檢視與評論均為唯讀。

### 爬取頁

- 選擇 capture／enrich／all；只顯示或啟用該模式有效的參數。
- 表單提供 URL／輸入快照、輸出位置、listId、headless、places 檔案、評論爬取上限、語言及 richDetail。
- 開始、停止、狀態／已處理數、日誌、結果檔位置；停止中不接受新的開始。
- capture 以已發現／已成功／失敗與可知的預期總數呈現；未知總數及 Apify 等待階段顯示等待／階段狀態，不虛構百分比。爬取完成和 JSON 保存完成也須區分。
- 付費及快取選項以欄位說明解釋實際用途；不另外新增重複的付費確認流程。工作啟動與參數變更由使用者明確操作。

### 匯出頁（新增需求；部分行為待確認）

已確認新增獨立頁面，提供來源、範圍及執行 trigger。它是讀取既有資料再匯出的入口，與 capture/enrich 的爬取入口分開，不能為匯出自動補爬 Apify。

| 區塊 | 畫面內容草案 | 決策狀態 |
| --- | --- | --- |
| 來源 | 預設目前資料工作目錄；清楚顯示 places.json 與所選清單快照的實際路徑，可另選來源。顯示清單名稱、版本時間及完成狀態。 | 需具備來源控制已確認；預設／可選來源為設計草案 |
| 範圍 | 建議沿用既有匯出語意：一份清單及其關聯地點／評論，或全部地點／評論（full_dump_place）。不默認等於所有清單。 | 需具備範圍控制已確認；確切選項依目的地確認 |
| 目的地 | 明確顯示檔案輸出位置／格式或 DB 目標；不能將兩種不同操作混為同一個未標示的匯出動作。 | Q51 待回答 |
| 範圍摘要 | 執行前顯示實際來源與物件數／有無評論，避免以目前表格可見列或評論前 70 筆冒充完整匯出範圍。 | 設計草案 |
| Trigger | 「開始匯出」按鈕、參數驗證、執行狀態與成功／部分失敗結果。只由明確點擊觸發，不因切頁／選資料而執行。 | 開始匯出 trigger 已確認；回報與執行細節為草案 |

本頁不會變更爬取參數或因本地資料不足而自動抓更多。匯出格式、來源完整性要求、覆蓋／更新規則，以及與爬取任務的互斥／停止行為，依 Q51 答案再細化，不先宣稱已定案或已可操作。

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
    Export -->|明確點擊開始| Destination[目的地待 Q51 確認]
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
| headless | capture、all | false，預設可見瀏覽器 |
| places_path | 全部 | 資料工作目錄下 places.json，可指定其他檔 |
| max_reviews | enrich、all | 70；0 不抓新評論 |
| language | enrich、all | en，可指定 |
| richDetail | enrich、all | false；手動選擇才重新取得快取詳情 |

.env／環境變數載入沿用專案契約，既有環境變數優先；不要求 GUI 工作目錄與程式目錄相同，也不將 Token 寫入任務 JSON／日誌。參數錯誤在開始前顯示，不以 shell 命令拼接傳參。

PR #4 的 new_run/run_id 尚未納入 main；不預先建立無效控制項或假設可以恢復。實作／合併前若基底已有這些參數，需對照新增規則補齊相關流程及測試。現有 exportMongo 明確排除，worker 不啟用，也不為瀏覽載入 Mongo query helpers。

## 6. 背景任務與安全停止

採 PySide6 QProcess 啟動獨立、單次任務的 worker process；worker 只呼叫共用 capture/enrich 及必要的 all 階段串接，不另寫完成判定、快取或資料合併邏輯。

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
- 目前 main 不支援跨次 capture resume；重新 capture 使用新輸出路徑。enrich 仍依現有 cache 規則手動重跑，不宣稱可以接回未保存 ID 的遠端 run。
- Apify 本機停止不新增遠端 abort；若批次 PR 已合併才依其既有 journal 契約恢復／顯示 ID。

## 7. 檔案與依賴

```text
GUI.py                    # root launcher，只負責啟動 gui.app
 gui/
   __init__.py
   app.py                 # QApplication、啟動及偏好設定
   main_window.py         # 導覽、返回上下文、安全關閉
   pages/                 # 任務、匯出、地點、清單、詳情與評論
   models/                # Qt 表格／檢視模型
   repository.py          # JSON、版本選取、評論與雙向關聯
   tasks.py               # QProcess 管理與任務狀態
   worker.py              # 純後端 worker，不建立 QApplication
   protocol.py            # 工作設定及事件訊息
   PLAN.md
```

- GUI 依賴以可選的 gui extra 提供 PySide6，CLI 使用者不必因此安裝 Qt。
- GUI 模組保持在 gui/；只有共用停止／進度 hooks 與必要的參數預設抽取修改既有後端，避免把 GUI 專用 widgets 依賴放進核心。
- .env、檔案鎖、來源時間、評論累積、快取與預設的現有測試保留；不能為了 GUI 改壞 standalone CLI。

## 8. 實作順序

1. 建立 repository 與 fixtures：檔案辨識、快照版本、別名與反向關聯、評論相容／分頁、損壞資料及刷新。
2. 建立 Qt 入口、主要頁面、匯出頁及詳細導覽，先以本地 fixtures 驗證讀取及雙向連結；匯出執行依 Q51 定案的目的地另列實作步驟。
3. 加入共用後端的可選停止／進度 hooks，保留 CLI 行為並測試中斷邊界。
4. 建立 worker 訊息與 QProcess 控制器，串接 capture/enrich/all 參數、單任務限制、日誌及結果刷新。
5. 完成停止、預設安全關閉、例外退出、工作目錄與偏好設定。
6. 依 Windows > macOS > Linux 進行平台驗收；依 spec/agents.md 對照完整流程、文件及所有呼叫端，更新 PR review 記錄。

## 9. 驗收計畫與交付界線

自動測試使用本地 fixtures、fake worker／crawler，不執行付費 actor：

- 多個 null placeId、URL 別名合併、重複位置、已移除歷史關係、registered ID 無檔、損壞 JSON 與空目錄。
- 最新完成版與歷史／partial 切換，清單→地點→所屬清單的返回上下文，未解析項目不亂連。
- 70 則預設、超過 70 則的本地載入、累積與舊評論格式、未知發布時間、評論瀏覽不發網路請求。
- 每個模式參數適用性、預設與 CLI 一致、不啟用 exportMongo、.env 位置與路徑含空白／Unicode。
- 背景執行仍能瀏覽、禁止第二個任務、停止前／等待中／保存中／all 階段間的邊界、停止後不再開始後續工作。
- 關閉預設選項、安全等待及完成後退出、worker crash／不完整訊息／失去通道時不誤報完成，刷新不套用舊資料。
- 所有既有 CLI／JSON 合約相關測試，以及 GUI 可選依賴不影響純 CLI 啟動。

可見桌面驗收：啟動 GUI.py、選工作目錄、走雙向連結與歷史快照、載入超過 70 則本地評論、操作參數與 fake 任務、觀察執行中瀏覽／停止／預設安全關閉。真實 Selenium 或 Apify 操作另列為真實服務驗證，不以 fake 通過宣稱已驗證，亦不為 GUI 驗收自動啟動付費爬取。

Windows 為主要驗收，macOS 次之，Linux 再次；若目前環境只有 Linux，須明列其他平台未實測，不能用 offscreen Qt 或 Linux 桌面代替 Windows／macOS 驗收。可見桌面測試與 offscreen 元件測試分開回報。

## 10. 新增匯出需求的決策分支

| 問題 | 前置條件 | 狀態 | 建議（非定案） |
| --- | --- | --- | --- |
| Q51 GUI 匯出目的地 | 已要求新增匯出頁，但原已確認不整合 MongoDB | 待回答 | 建議先採本地 JSON 檔案匯出，沿用不整合 MongoDB 的範圍；若使用者要接現有 MongoDB exporter，需明確變更此界線，再規劃 DB 設定與單清單／full_dump_place 入口。 |

目前只有本計畫與決策紀錄更新；尚未開始功能實作，Qt 測試與上述驗收尚未執行。既有 Q43–Q50 決策保留；新增匯出需求的目的地與其下游行為尚未收斂，不再宣稱整體沒有未決需求。
