# GUI 操作與驗收

## 安裝與啟動

在專案根目錄執行，Windows 可使用 Anaconda Prompt／PowerShell：

```sh
python -m pip install -e ".[gui,test]"
python GUI.py
python GUI.py --workspace "你的資料目錄"
```

`gui` 安裝 PySide6；`test` 安裝離線 DB 替身 mongomock。這兩個 extra 不會啟動爬取或連線 MongoDB。CLI 不需要安裝 Qt。使用原始碼入口，尚無 exe／app 安裝包。

若專案使用 `.venv`，PowerShell 請用同一個直譯器安裝與啟動，避免 `python` 指向未安裝套件的系統環境：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[gui,test]"
.\.venv\Scripts\python.exe GUI.py
```

Windows 啟動會先載入系統 ICU，避免 Anaconda 的同名 `icuuc.dll` 蓋過 Qt 所需版本，造成 `QtCore`／`QtGui` 的 `DLL load failed`。不需更換 Anaconda 或系統 DLL。

初版已於 Linux 執行 offscreen Qt 渲染、互動及子程序測試。2026-12-13 另於 Windows 10／Python 3.14.6（Anaconda 建立的 `.venv`）／PySide6 6.12.1 驗證原生視窗開啟、合成本地資料載入、四分頁切換與正常關閉；全套 178 項測試中 177 項通過，1 項真實 MongoDB 整合測試未啟用而略過。Windows 完整操作與 macOS 尚待驗收；以下依 **Windows → macOS → Linux** 順序執行，不以離線結果代替真實桌面。

## 先測本地瀏覽（不付費、不寫 DB）

建立一個不存在的新目錄：

```sh
python examples/mongodb_export_fixture.py "gui-fixture"
python GUI.py --workspace "gui-fixture"
```

fixture 有三個地點、一份完成清單、三個項目，其中第一個地點重複出現在兩個位置。

1. 「所有清單」開啟清單，確認原始位置 1／2／3 保留，重複地點沒有合成一列。
2. 從項目開啟地點，確認所屬清單可連回，返回會保留版本、搜尋及捲動位置。
3. 「所有地點」顯示三個地點、缺漏欄位顯示未知。可展開原始 JSON；點 Maps 按鈕才開外部瀏覽器。
4. 評論只讀本地；若來源超過 70 則，先顯示 70，再按「載入更多本地評論」。抓取時間與發布時間分開顯示。沒有更多資料時，手動到爬取頁設定；此過程不會呼叫 Apify。
5. 複製／修改 fixture 成同 listId 不同 capturedAt 的完成、partial 快照，確認版本切換可查看未完成內容，反向所屬清單只採最新完成版。registered listId 沒有快照時顯示缺檔；同時間不同內容不自選最新版。
6. 修改／暫時損壞來源 JSON，確認自動刷新與錯誤提示；若保留舊資料，必須標示尚未刷新。可另外指定地點檔、清單目錄、包含子目錄或手動加入範圍外快照。
7. 關閉後重開，確認資料／檢視偏好可恢復，richDetail 仍預設關閉。

## JSON → MongoDB 真實匯出

只對可寫入的測試 DB 操作；需要帳號建立 collection/index 及讀寫權限。可使用本地 MongoDB 或測試 Atlas。於專案根目錄 `.env` 設定（不提交）：

```dotenv
MONGODB_URI=mongodb://127.0.0.1:27017
MONGODB_DATABASE=gmap_gui_manual_test
```

環境變數優先於 `.env`。變更 `.env` 後重新啟動 GUI；頁面顯示遮蔽後的 server 與明確 database，可修改 database。詳細權限與 DB 版本／部分失敗規則見 [MongoDB 測試文件](../spec/mongodb-export-testing.md)。

1. 載入上面 fixture，在「匯出」選單清單。預覽應是 **2 個候選地點、2 則評論**，不受搜尋／評論目前可見數影響；按「開始匯出至 MongoDB」才寫入。
2. 檢查 DB：`lists` 一筆、`places` 兩筆 canonical、`reviews` 兩筆、`export-fixture-list` 三筆已發布成員。評論內有 placeRef，place 無 reviews 陣列，reviewsCount=1000、storedReviewsCount=1。
3. 以相同來源再匯出，確認冪等，不新增重複地點／評論；結果區分 places/reviews/items。
4. 選「全部地點／評論」，確認變成三個 places、三個 reviews；既有 lists 與清單成員不變。此模式不需清單快照。
5. 不完整清單不能作單清單匯出；舊版衝突保留 DB 並回報。失敗可用相同 JSON 手動重試，不需重新爬取。
6. 執行中爬取／匯出兩個開始按鈕都禁用，但可繼續瀏覽。安全停止要等待當前 DB 呼叫返回、保留已成功寫入並釋放 lease；未完成清單不標示完成。真實停止邊界也由下述控制測試驗證，不必為測試加入付費請求。

## 爬取與安全關閉（外部驗收）

只有準備好真實公開清單、Chrome／驅動及 Apify 預算後才執行：

- capture：填公開 URL，輸出留空會建立新快照；預設顯示 Chrome、產生 JSON，不寫 DB、不呼叫 Apify。
- capture／all 續跑：安全停止後，保持清單內容及排序不變，勾「續跑既有 partial」，選原 `.json` 或 `.partial.json` 並使用原 URL／places。已成功位置不再點擊，失敗位置重試，剩餘位置繼續；listId／capturedAt 不變。再次停止仍保存同檔，完成後只留下原正式檔。取消續跑勾選仍不得覆蓋舊檔；更換來源 URL／listId 或發現總數變動時拒絕／停止，保留原結果。
- enrich：選完成快照；all：先 capture，只有完整才接 enrich。預設 70、en、richDetail=false，沿用 CLI 快取規則。
- 無非空詳情的地點 enrich 會呼叫付費 Apify；已有詳情則重用。需要重新取得更多評論，手動調上限並勾 richDetail，再按開始。瀏覽、翻頁與匯出不會發起付費爬取。
- 等待請求時按「安全停止」，應維持停止中、可瀏覽且不能開新任務；請求返回後先保存，再停止後續工作。capture 保留 interrupted partial；已回傳 Apify 資料保留在 places.json。
- 任務中關窗，預設選「安全停止後關閉」；視窗必須等保存／清理與 worker 退出才消失。選取消關閉會保留任務。不能用強殺代替安全停止。
- 確認 worker 出錯不顯示成功；成功完成 capture 後已退役的 partial 不留在錯誤來源。輸出到掃描範圍外的檔案仍可查看。
- 本基底未包含尚未合併的批次 PR #4，不提供 run journal／new-run／run-id；capture partial 續跑由本次功能獨立支援，不代表恢復遠端 Apify run。

本次未執行真實 Maps／付費 Apify，也未驗證 Chrome 在 Windows／macOS 的實際清理；這些屬外部驗收，PR 保持 draft。

## 自動測試

一般測試使用本地合成 JSON、fake crawler／worker 與 mongomock；Qt 測試在無桌面環境以 offscreen 執行，有 Qt 才會執行。真實 production worker 的 cached enrich 也會執行，使用完整快取且無 APIFY_TOKEN，不發 Apify 請求。

```sh
python -m unittest discover -s tests -v
```

Linux CI 可明確指定：

```sh
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

若要用真實 MongoDB 重跑 exporter、停止／lease 清理與 production worker 兩種匯出測試，設定獨立測試連線。每例建立隨機 database，結束清理自建 collections，不操作既有資料：

```powershell
$env:MONGODB_TEST_URI = "mongodb://127.0.0.1:27017"
python -m unittest discover -s tests -v
```

```sh
MONGODB_TEST_URI=mongodb://127.0.0.1:27017 QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

fake worker 只在 tests/fixtures/，用於測試請求等待、停止清理、崩潰與損壞事件，不是 production 的模擬模式。資料不出網不等同已驗證跨平台原生 UI；實際紀錄見 [REVIEW.md](REVIEW.md)。
