# MongoDB export 驗證方式

## 已驗證與限制

本功能不需要付費 Apify 測試才能驗證 DB 行為。離線 suite 使用 mock 瀏覽器／Apify 與 mongomock；同一組 DB 契約測試也可在真實 MongoDB 執行。真實爬取評論的欄位與資料量仍取決於 actor 回傳；缺 reviewId 會保留本地並報匯出錯誤，不猜測去重。

## 安裝與離線測試

```sh
python -m pip install -e '.[test]'
python -m unittest discover -s tests -v
```

只修改及寫入各測試自己的 temporary directory／模擬 DB，不呼叫付費 actor。

## 真實 MongoDB 契約測試

準備可連線的專用測試 MongoDB（單機或 Atlas），帳號可在測試資料庫建立集合與索引、讀寫、列出及刪除集合。測試使用隨機的 `gmap_export_test_*` database，名稱不超過 Atlas 的 38 bytes 限制；結束時逐一刪除本輪測試集合，不需要 `dropDatabase` 權限。不要以正式權限不明的連線執行。

POSIX shell：

```sh
MONGODB_TEST_URI='mongodb://127.0.0.1:27017' python -m unittest discover -s tests -p 'test_mongodb_export.py' -v
```

PowerShell：

```powershell
$env:MONGODB_TEST_URI = 'mongodb://127.0.0.1:27017'
python -m unittest discover -s tests -p 'test_mongodb_export.py' -v
Remove-Item Env:MONGODB_TEST_URI
```

此測試實際驗證部分唯一索引、nullable placeId、地點轉向、評論去重與兩種計數、成員刪除、舊版保護、中斷／部分寫入修復、lease 與 compare-and-set；測試過程的錯誤由 fault injection 重現，資料實際寫進 MongoDB。

清單租約回歸測試會在舊程序通過租約檢查後、實際插入或刪除前，模擬租約到期，讓新程序完成新版匯入，再恢復舊程序。驗證新版空清單不會混入舊項目、新版相同位置不受覆寫、舊程序清理不會刪除新版成員。另驗證無版本的既有清單可讀取並於重跑時遷移。這些測試不需要 sleep，也可套用於真實 MongoDB。

清單成員依 `listVersion` 隔離，`lists.publishedVersion` 指定已發布版本。驗收及計數請用 `get_list_items`，或只計算該版本的成員；中斷程序可能留下未發布的資料列，不能直接以整個集合的數量代表目前清單。

## 手動 CLI 驗收：不爬取

1. 設定 `MONGODB_URI` 及專用的 `MONGODB_DATABASE=gmap_export_manual_test`。可放專案根目錄 `.env`；URI 含密碼時不要貼到命令紀錄或提交 Git。
2. 建立全新的測試目錄（腳本拒絕覆蓋既有目錄）：

   ```sh
   python examples/mongodb_export_fixture.py mongo-test
   ```

   會產生 3 個合成地點，每個各 1 則評論，Google 來源總數都是 1000。清單引用 A、B、A 三個位置。URL 只是合成 fixture，不需開啟地圖。

3. 單清單匯出：

   ```sh
   python export-mongo.py export mongo-test/list.json --places mongo-test/places.json
   ```

   預期：2 places、2 reviews、3 清單位置；lists 的 exportStatus=completed。A 的 reviewsCount=1000、storedReviewsCount=1。重複 A 的兩個位置引用同一 place。

4. 原樣重跑：數量不增加，報告均為 skipped，退出碼 0。來源 JSON 不被修改。
5. 全地點匯出：

   ```sh
   python export-mongo.py full_dump_place --places mongo-test/places.json
   ```

   預期：新增 C 及其評論，合計 3 places／3 reviews；lists 與清單成員不變。

6. 驗證 main 最後串接。fixture 中引用地點都已有詳情，預設 enrich 只會略過，不需 Apify Token：

   ```sh
   python main.py enrich mongo-test/list.json --places mongo-test/places.json --exportMongo
   ```

   預期 enrichment skipped=2，DB 匯出 skipped，退出碼 0；不啟動 actor。

## 更新及中斷案例

- 複製 fixture 清單為新檔，capturedAt 改為較新時間、items 只留位置 1 的 A。匯出後清單只有 1 項，但 3 places／3 reviews 保留。再匯出原舊檔，清單不能被還原。
- 新檔評論文字改為新版，地點 scrapedAt 前進；匯出後文字更新、評論仍只有一則，發布時間保留。把時間維持相同而改文字，應回報衝突並保留 DB。
- 在專用大量 fixture 的匯出途中按 Ctrl+C；若錯過短暫時間窗，不能聲稱已驗證中斷。writing/failed 清單不可當完整清單查詢；lease 釋放或 30 秒到期後，重跑同命令補齊。可重現的中斷與回應遺失案例另由契約測試覆蓋。
- 拿掉一則 reviewId 後匯出，原始資料仍在 JSON、其餘評論繼續、匯出非零，清單標未完成；補回正確來源 ID 後重跑可修復。不得猜 ID。
- DB 評論數重算失敗時標 pending；修復前不能宣稱計數即時正確。使用提供的查詢函式會阻止未完成／計數待修復的讀取。

## 回報資料

記錄命令、退出碼、分項報告、各 collection 數量及狀態即可；不要附含密碼的 URI。`places.json` 可能含評論作者與地點資料，提供樣本前先去識別化。不要為測試清空既有 places；使用專用測試 database 隔離。
