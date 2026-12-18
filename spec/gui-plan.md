# 本機 Desktop Viewer 與 CLI 實作計畫

狀態：使用者 2026-12-18 確認三輪 25 題決策及 Tkinter + ttk 實作計畫，授權開始。
目標分支 feat/new-gui，不修改 main。Windows 本機工作目錄在本次雲端環境不可存取。

## 範圍

- 四個畫面：Dashboard、New、Continue、Settings；繁體中文。
- Viewer 只讀已發布的 MongoDB 清單及 canonical place、已完成 reconciliation 的評論。
  不修改資料、不同步回 Maps、不加入 LLM、不增加 Web Server。
- 既有 CLI 與 standalone MongoDB export 保留；新增 continue、list、place、config、gui、
  export、full_dump_place 主入口。GUI 也提供原有全部地點匯出功能。
- .env 與 OS environment 處理共用；不保存 UI 排序，不提交敏感資訊。
- 無額外 GUI pip 套件；Tkinter 是 Python 含 Tcl/Tk 的平台選配標準模組。

## 實作順序和契約

1. config：原子修改 .env、保留其他設定、驗證型別；secret 輸入遮蔽。
2. services：capture、enrich、all、continue、export、full_dump_place 共用 orchestration。
   使用已存的設定，讀取來源 snapshot，不直接改舊檔。
3. crawler：capture 每個事件 checkpoint 後回報進度、檢查取消；enrich 每個 URL 前後
   檢查取消。Continue partial 特例僅處理既有 URL，不匯出、不改快照完成標記。
4. viewer query：重用 get_list_items、resolve_place、get_reviews，排序及篩選共用。
   評分缺值不當成零；未知歇業狀態不當成正常營業；評論依既定 reconciliation 查詢。
5. GUI：ttk PanedWindow 三欄，Treeview 清單、地點，Notebook 詳情與評論，
   Toplevel 三對話框，檔案選擇及可收合進階設定。UI worker 不直接操作 widgets；
   主執行緒透過 queue、after 處理訊息。使用唯讀 query worker 防止資料庫連線阻塞 UI。
6. 測試：既有 unittest、共用設定/Continue/取消/匯出/CLI/Viewer 整合離線測試。

## 失敗、部分結果及資料保留

- Map 重新擷取未完整即終止該工作，不開始 Apify、不匯出。
- 啟用自動匯出時，Map 擷取寫出完整 JSON 後先存 MongoDB 快照並發布清單，再開始 Apify。補齊後同步地點詳情與評論。
- 完整快照 Apify 部分失敗仍嘗試匯出有效資料，退出碼維持 1。
- partial 只允許 Continue 特例補齊 local place store，不匯出 MongoDB。
- 取消不強制終止進行中的 API 或 MongoDB 寫入；到下一安全點停止。
  已取得 JSON/快取保留；GUI 關閉時先詢問並等任務退出。
- MongoDB 不可連線時仍可執行本機任務；匯出失敗不刪檔，提供獨立匯出。
- 重抓產生新 snapshot，保留原始 listId，不附加舊 items；原始清單若真有同 URL
  不同位置，保留各位置與既有 count 完整性契約。
- 退出碼：0 正常完成、1 失敗/部分完成、130 中斷；CLI stdout 保留結果，
  stderr 提供進度與日誌。

## 驗收

- GUI 四畫面可使用，所有主要操作有 CLI 對應，現有指令與 API 維持。
- 應用配置預設正確，OS env 優先、秘密遮蔽、不覆寫未指定變數。
- 續抓、partial 的寫入邊界、查詢版本及分頁、重試/取消均有離線測試。
- 不發出真實付費 Apify、不連接真實 MongoDB 作為離線驗收。
- 實際 Windows Tk 版面與真實 Maps/Apify/MongoDB 整合驗收獨立列出，不以離線測試取代。
