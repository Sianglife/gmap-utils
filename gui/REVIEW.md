# GUI 實作與設計一致性檢查

檢查日期：2026-12-13。依 [spec/agents.md](../spec/agents.md) 的合併前規則，對照 Q43–Q52、[PLAN.md](PLAN.md)、實際入口／呼叫鏈與最新目標分支。這份記錄描述已實作及實測範圍；PR #6 保持 draft，未宣稱完成跨平台驗收。

## 基底與範圍

- 已明確 fetch `main:refs/remotes/origin/main`，目標為 `ab59bba1f507bf12554d562b0a808257901dc397`；MongoDB PR #5 已合併，版本化 membership 發布及延遲 writer 保護仍保留。
- 批次 PR #4 仍 open／未合併，本 PR 沒有建立 main 尚不支援的 run journal、new-run 或 run-id 控制項。其日後合併若影響共用後端，須重新整合檢查。
- 使用者已授權實作；這次將原規劃 PR 更新為程式 PR，不合併、不改為 ready。

## 需求、呼叫鏈與驗證

| 項目 | 實作證據與確認 |
| --- | --- |
| 根入口、可選 Qt | GUI.py → gui.app → MainWindow；PySide6 為 gui extra。CLI/core import 不載入 Qt，GUI.py --help 不需 Qt。 |
| 來源與背景載入 | gui.repository、loading：workspace／places／快照目錄／遞迴／手動來源，JSON schema 辨識、版本索引、generation 防舊資料覆蓋、debounce 與檔案變更刷新。 |
| 最新與歷史快照 | listId + 有效 capturedAt，最新完成版才建立目前關係；可選歷史／partial。未知時間與同時間不同內容不自選新版。registered ID 無檔有標示。 |
| 雙向導覽 | 別名／一致 placeId 解析，不按名稱猜測；保留清單原始 position 與重複項目；列表、地點所屬清單及返回上下文串接。別名合併後重映射仍可解析的地點 route。 |
| 地點與評論 | 唯讀摘要、已知 ID、原始 JSON、外部 Maps 按鈕；累積與舊評論相容，預設 70，本地繼續載入，缺漏時間／ID及未決版本保留提示；不觸發網路。 |
| 爬取 trigger | CrawlPage → MainWindow.start_job → TaskController → gui.worker → capture_list／enrich_snapshot。capture/enrich/all、適用欄位、70/en/headless=false/richDetail=false 與既有規則一致。爬取不傳 exportMongo。 |
| 匯出 trigger | ExportPage → 同一 TaskController／worker → export_snapshot 或 full_dump_place；顯示明確來源、listId、版本、完整路徑、候選清單／地點／評論數及遮蔽 DB 目標。手動指定範圍外快照也加入背景載入。 |
| 匯出契約 | 單清單僅關聯地點／評論；全部地點不改 lists／成員。沿用來源時間、reviews 獨立 collection、計數、redirect、冪等及發布版本規則；來源 JSON 不改寫，不補爬。 |
| 單一任務槽 | QProcess 從程式根目錄以同一 sys.executable 啟動，JSON stdin/stdout、stderr 日誌；啟動前即占槽，爬取／匯出及停止中都互斥，worker 退出與整理結果後才釋放。 |
| 合作式停止 | operation_control／check_cancelled／progress 共用範圍。capture 在落盤邊界停止並關閉 iterator；enrich 已返回結果先保存，不開始下一 URL；all 階段間檢查。export 每地點／評論／成員及發布邊界檢查，finally 清理 DB／lease，保留成功成果。 |
| 安全關閉與失敗 | 預設安全停止後關閉、等待 worker，或取消關閉繼續；Starting 期間停止由初始 stop_on_start 傳遞。崩潰、無效／重複／截斷事件不報成功；沒有一般 kill／terminate 路徑。 |
| 敏感資料與偏好 | .env 以專案根路徑載入，環境變數優先；URI／Token 不進 job／QSettings，日誌遮蔽。偏好只保存來源、視窗、頁籤／搜尋；richDetail 不保存。 |
| 完整修改傳遞 | main.py、apify_details、personal_list_crawler、GUI 共用 DEFAULT_MAX_REVIEWS；核心公開 API 可選 hooks，未提供控制時維持 CLI 與獨立 exporter 的原有行為。 |

這次核對修正了正常完成 capture 後退役 partial 仍被當成缺檔來源、relative manual snapshot 預覽解析到啟動目錄、缺欄位顯示 None、範圍外手動來源未載入預覽、啟動期間停止未確定送達，以及子程序文字編碼可能依賴 Windows locale 等缺口。worker 強制 UTF-8 串流與即時輸出；實際 QProcess 測試使用中文含空白路徑，並覆寫繼承的 ASCII 串流設定。相關回歸涵蓋已加入測試。

## 已實際驗證

環境為 Linux／Python 3.12／PySide6 6.12.1；以下使用合成資料，沒有 Maps 或付費 Apify 請求。

- 全套 **176 項**：apify-client 3.6.0 + mongomock，175 通過、1 個 opt-in 真實 DB worker 測試略過。
- 全套 **176 項全數通過**：apify-client 2.5.1 + 本地真實 MongoDB 8（單節點）；包含既有 exporter 契約、GUI worker 兩種匯出、停止後成功成果保留、計數 pending、lease 清理及重跑。
- 真實 QProcess 的 production worker 執行完整快取 enrich，無 APIFY_TOKEN，正常略過；fake worker 另測等待、停止、Starting race、跨頁互斥、崩潰與訊息分段／錯誤。
- 直接由 GUI 匯出按鈕觸發 production worker 寫本地 MongoDB：單清單 2 地點／2 評論，再 full_dump_place 3 地點／3 評論，lists 保持一筆；自建隨機測試 collections 已清理。
- GUI.py 根入口正常啟動及關閉；Qt offscreen 渲染已檢視爬取、匯出與連結後的地點詳情。小視窗透過 scroll area 存取表單與詳情。
- CLI/core import 無 PySide6 載入；GUI.py --help 在不載入 site packages 時仍可用；git diff --check 通過。

可重現指令、資料條件與 Windows／macOS 手動步驟見 [TESTING.md](TESTING.md)。Mock／offscreen 的意義及真實 DB 的區別均明示，不把測試替身當真實外部爬取結果。

## 尚未驗證的外部條件

- Windows 與 macOS 的原生視窗、檔案選擇器、字型／縮放、QProcess 與安全關閉。
- Linux 可見桌面操作；目前僅 offscreen 渲染與自動互動。
- 真實公開 Maps 清單與 Chrome／驅動，以及進行中 Selenium／付費 Apify 請求的端到端停止。後端邊界以可控回應測試，無法代替真實站點驗收。
- Atlas／正式 MongoDB 環境、網路及權限；本次實測使用 localhost MongoDB 8。

已確認範圍的程式呼叫鏈與文件目前一致；以上為平台／外部驗收限制，不得據此宣稱完整驗收或逕行合併。目標分支或本 PR 再有影響此功能的變更，合併前需重查受影響部分。

## 淺色文字配色後續修正（2026-12-13）

使用者暫不採用深色模式，指定一般 QLabel 為黑色。STYLE 已明確設定 #000000，appTitle／pageTitle 的專屬 #153b42 仍有效。Qt offscreen 以預設及模擬白字 palette 核對實際表單標籤與標題色；本次僅修正 QLabel，輸入框、一般按鈕、表格等尚未明確設定文字色的元件仍受系統 palette 影響，不宣稱整套淺色配色已修復。這是一行樣式修正，未重跑無關的 MongoDB／爬取測試。
