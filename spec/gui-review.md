# GUI / CLI 實作一致性檢查（feat/new-gui）

## 範圍與結果

| 已確認範圍 | 程式證據／驗證 |
| --- | --- |
| 既有 CLI、GUI 入口、操作對等 | main.py；gmap_utils/services.py；gui/app.py、dialogs.py；既有 CLI 測試及 test_gui_services.py |
| 三欄唯讀 Viewer、狀態、搜尋、排序、評論分頁 | query.py；gui/app.py；mongomock 實際匯出後查詢與 CLI 整合測試 |
| 根目錄 .env、自動匯出、進階預設、override、秘密遮蔽 | config.py、.env.example、.gitignore；設定 round-trip、priority、保留未知內容、config show 測試 |
| Continue 重新抓 Map、快取重用及 partial-only | services.py、personal_list_crawler.py、place_store.py；相同 listId、舊檔保留、partial 不匯出、失敗不 enrich 測試 |
| 獨立匯出、錯誤保留資料、原有 standalone 指令 | services.py、mongo_cli.py；匯出與爬取隔離、錯誤退出碼測試 |
| 單一工作、取消、日誌與進度 | task_manager.py、services.py、gui/app.py；worker 單一任務及 capture checkpoint 取消測試 |

## 離線驗收結果

執行 `python -m unittest discover -s tests -v`，152 個測試：151 通過、1 跳過
（四視窗建構 smoke test，沒有可用的 Tk 顯示伺服器）。修改前基準 134 個測試全數通過；
既有測試更新共用服務 mock 邊界及經使用者確認的自動匯出預設，原本行為仍驗證。

`python -m compileall -q main.py src/gmap_utils` 與 `git diff --check` 通過。
使用者實際的 Windows 路徑未掛載；本次從 GitHub main 的指定基準建立工作副本，
未對真實 Selenium、Apify 或 MongoDB 發起整合測試或付費請求。
因此不能宣稱 Windows GUI 實機驗收通過。Windows 可執行
`python -m tkinter`、`python -m unittest discover -s tests -v`、`python main.py gui` 驗證。
取消是合作式，不能保證在進行中的外部請求或 MongoDB 匯出立即停止。
GUI 的單一寫入背景任務限制不當作跨多個獨立 CLI 程序的全域鎖。
保留原先清單位置及重複來源位置的完整性契約；新快照不附加舊位置。
