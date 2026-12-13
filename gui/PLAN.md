# Desktop GUI 計畫（訪談草案）

本 PR 目前只提交規劃，不代表 GUI 已實作或可啟動。使用者要求 GUI 程式放在 `gui/`，根目錄提供 `GUI.py`；實作時才新增可執行入口，現在不放空殼假裝功能完成。

## 已確認範圍

- 使用 Qt5 或類似桌面框架；目前建議 PySide6／Qt Widgets，尚未加入 GUI 依賴。
- 根目錄 `GUI.py` 啟動；GUI 模組均放 `gui/`。
- 提供爬取 trigger 與各種參數選項。
- 所有地點、所有清單檢視；清單項目可連到地點，地點可顯示所屬清單並連回。
- 暫不整合 MongoDB：本地檔案資料來源，不加入 DB 設定、exportMongo 開關或 DB 查詢。
- 使用者本次要求規劃及獨立 draft PR，未要求開始功能實作。變更需求依既有 spec/agents.md 的 grill-me 流程定案。

## 已查明現況

規劃分支已同步 main `ab59bba`，其中 PR #5 已合併，包含本地累積評論格式；PR #4（批次）仍未合併，不能把其分支內能力當成 main 已有功能。GUI 仍不整合 MongoDB。

- main.py 提供 capture、enrich、all。
- capture 建立清單 JSON，完成或未完成都有明確狀態；每次結果檔獨立，同一邏輯清單可沿用 listId。
- places.json 保存共用地點及 listIds，但 listIds 沒有快照檔路徑／完整清單內容，因此清單檢視需要另讀快照檔。
- 地點以原始 URL 別名查找，placeId 可空；舊快照的 placeId 不會因後來 enrichment 自動回填。
- 雙向導覽應在載入時建立反向索引，用 URL 別名及已知 placeId 關聯；不能只按快照 placeId 或地點名稱猜測。
- 既有停止主要由 KeyboardInterrupt 處理。GUI 執行／停止策略尚需配合作業系統與實際 worker 介面確認，不可把強殺 QThread 當成安全取消。

## 第一輪決策（已確認）

| 問題 | 前置條件 | 狀態 | 建議／理由（非定案） |
| --- | --- | --- | --- |
| Q43 所有資料的來源範圍 | GUI 不使用 Mongo；places.json 無完整清單內容 | 已確認 | 選資料工作目錄，讀 places.json 並掃描清單 JSON，也可分別指定路徑；所屬清單只代表已載入本地資料，不宣稱是 Maps 帳號的全部收藏。 |
| Q44 同 listId 多份快照 | 現有 capture 每次輸出獨立檔 | 已確認 | 每個 listId 以 capturedAt 最新完成版為主要檢視，另外切換舊／未完成快照；反向所屬清單預設依最新完成版，不把已移除的歷史關係當目前關係。 |
| Q45 主要驗收 OS | 桌面啟動、安裝及取消具平台差異 | 已確認 | 使用者指定優先順序 Windows > macOS > Linux；依此安排跨平台設計與驗收，Linux 實測不能代替 Windows／macOS 驗收。 |

依下一輪答案再展開：執行中操作／取消／關閉視窗、缺失與損壞來源、資料刷新、詳細頁展示及必要驗收。只有會改變使用者可見行為的歧義再問，不逐一詢問 widget 或模組命名。

## 執行／停止的已查證限制

- 目前後端沒有 progress callback 或 cancel token；capture 可從原子寫入的 partial.json 觀察最近檢查點，enrich 只有結束報告。
- QThread.quit/requestInterruption 不能自行中斷目前同步函式。強制終止 thread 不保證 JSON、file lock 或 Selenium 清理。
- Windows 無法把一般子程序 terminate 等同 CLI KeyboardInterrupt；規劃不能承諾跨平台強殺也有正常清理。
- 建議由獨立 worker process 執行共用後端，以 Qt 訊息／事件更新視窗，另加入合作式停止檢查；不能為 GUI 複製一套後端完成／快取規則。此為實作方向，任務併行與停止行為待 Q46/Q47 定案。
- PR #4 的遠端 run journal 尚屬未合併能力，不能先承諾 GUI 已可顯示 run ID 或接續 run。Apify 遠端取消也不是既有本機停止的行為。

## 第二輪未決事項

| 問題 | 前置條件 | 狀態 | 建議（尚未定案） |
| --- | --- | --- | --- |
| Q46 任務是否可併行 | Q45 Windows 優先，GUI 需保持可操作 | 待回答 | 背景執行，每次一個爬取任務；任務中仍可檢視地點／清單，但不再啟動第二個任務。避免同一工作目錄多個任務互相更新。 |
| Q47 停止任務 | 既有後端沒有合作式停止 hooks，強殺無清理保證 | 待回答 | 提供合作式停止：按下後顯示停止中，於安全檢查點保存結果並結束，不再開始後續工作。正在等待的瀏覽器／API 請求可能要返回才能停止，不承諾立即完成；不強制終止程序，也不另外取消遠端 Apify run。 |
| Q48 地點詳情是否包含評論檢視 | main 已有 details.reviews 與地點層級的累積 reviews 格式 | 待回答 | 首版包含評論唯讀列表，顯示評分、文字及來源可取得的發布時間；相容當時 main 已存在的 JSON 格式，不加入評論編輯或 MongoDB 查詢。 |

關閉視窗時的處理依 Q46/Q47 答案下一輪確認，不先假設停止行為已被接受。

## 初步畫面草案

一個主視窗，三個主要頁面與可往返的詳細頁：

- **爬取**：模式、參數表單、開始／任務狀態、日誌及結果檔入口；執行方式與停止行為待定。
- **所有地點**：名稱／URL、已知 ID、是否已有詳情等摘要；選取後顯示地點詳情及所屬清單連結。
- **所有清單**：名稱、來源、版本／狀態與數量；清單詳細頁保留原始位置與重複項目，每個項目可開地點詳細頁。
- 導覽應保留來源上下文，避免從清單開地點再回來時丟失原清單選取；具體視窗結構待整合設計確認。

```mermaid
flowchart LR
    Run[爬取頁] --> Runner[背景任務介面：待定案]
    Runner --> Files[本地 JSON]
    Files --> Lists[所有清單]
    Files --> Places[所有地點]
    Lists --> ListDetail[清單詳情與各項位置]
    ListDetail --> PlaceDetail[地點詳情]
    Places --> PlaceDetail
    PlaceDetail -->|所屬清單| ListDetail
```

## 參數對照草案：沿用現有 CLI 契約

| 參數 | 模式 | 現行預設／含義 |
| --- | --- | --- |
| list_url | capture、all | 必填公開清單 URL |
| snapshot | enrich | 必填完成快照檔 |
| --output | capture、all | 未指定時由現有 capture 產生獨立檔名；不得默默覆蓋既有檔 |
| --list-id | capture、all | 選填；明確沿用已匯入的 listId |
| --headless | capture、all | false，預設可見瀏覽器 |
| --places | 全部 | 預設為選定資料工作目錄內的 places.json，可另指定 |
| --max-reviews | enrich、all | 70；0 表示不抓評論 |
| --language | enrich、all | en，可由使用者指定 |
| --richDetail | enrich、all | false；只有明確開啟才重新取得已有詳情 |

模式切換需隱藏／停用不適用欄位並提供驗證錯誤，不讓未生效選項看起來有作用。付費相關參數須清楚標示用途，不新增無需求依據的重複確認流程。Token 沿用現有 .env／環境變數契約，不自行新增明文 GUI 憑證檔。

PR #4 的 --new-run／--run-id 是待整合能力，不先顯示可執行的假按鈕；實作前依當時 main 再確認。main 現有 --exportMongo，但依 GUI 範圍排除，不在表單提供或由背景任務啟用。

## 程式位置草案（未建立功能檔）

```text
GUI.py                    # 唯一根目錄 GUI 啟動入口
 gui/
   app.py                 # QApplication 與啟動設定
   main_window.py         # 導覽及主要頁面
   pages/                 # 爬取、地點、清單與詳細頁
   models/                # 表格／檢視模型
   repository.py          # JSON 載入、版本選取及雙向關聯
   tasks.py               # 背景任務與訊息協定；待平台／停止行為定案
   PLAN.md                # 本規劃
```

GUI 呼叫共用後端／adapter，避免另寫一套爬取、快取、完成判定或別名合併規則。地點反向所屬清單是 GUI 載入資料的衍生索引，不因此改寫歷史快照或在地點 JSON 加持久化反向索引。

## 待定案後補齊

- 可審閱的畫面結構、各頁欄位及頁面間導航行為。
- 資料載入範圍、快照版本與未完成結果的呈現、未知／損壞資料的處理。
- 背景任務、進度與日誌來源、停止／關閉語意及跨平台限制。
- 實作順序、模組依賴、測試與可見桌面驗收步驟。
- 依 spec/agents.md 進行需求／程式／文件一致性檢查；規劃 PR 不宣稱 GUI 已實作或測試通過。
