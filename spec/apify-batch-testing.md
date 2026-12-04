# Apify 批次與中斷恢復：實際驗證

本文件是使用者實測步驟。自動測試使用 mock，不會啟動 actor；目前未宣稱真實 Apify 驗證通過。

## 前置條件

- Python 3.10+，在本 PR 的專案根目錄執行 `python -m pip install -e .`。
- 有效的 `APIFY_TOKEN`（可放專案根目錄 `.env`），可啟動 Google Maps Scraper、讀取自己的 run、dataset、key-value store，且帳戶有足夠額度。
- 網路可連 `api.apify.com`。本 Cloud 環境曾收到 proxy 403，請在可連線的本機執行真實驗證。
- 準備 2～3 個不同、可公開開啟的「單一地點完整 Google Maps URL」，不要用清單或搜尋結果 URL。直接複製地點頁的完整 URL；不要自行正規化。
- 使用獨立測試資料夾，不使用正式 `places.json`。下列每次新 run 都可能產生費用，`--max-reviews 0` 只是取消評論抓取，地點詳情仍計費。
- 先記下 Console 的既有 run 數量／最新 run ID。測試期間避免同帳戶另啟動相同 actor，以便比對。

先執行離線測試（不需要 Token）：

```sh
python -m unittest discover -s tests -v
```

## 1. 建立不依賴 Selenium 的測試快照

在專案根目錄執行下列指令，依提示貼上兩個完整 URL。它只寫本機檔案，不呼叫 Apify；使用新的資料夾名稱可隔離每輪測試。第三筆故意重複第一筆，驗證去重。

```sh
python -c "import json,pathlib; a=input('Maps URL A: ').strip(); b=input('Maps URL B: ').strip(); p=pathlib.Path('batch-test'); p.mkdir(exist_ok=False); s={'status':'completed','completed':True,'items':[{'googleMapsUrl':u} for u in [a,b,a]]}; (p/'list.json').write_text(json.dumps(s,ensure_ascii=False,indent=2),encoding='utf-8')"
```

這是專門驗證 enrichment 的最小 fixture，不代表 Selenium 已通過清單完整性驗證。不要把它冒充正式 capture 結果。

## 2. 一個批次只建立一個 run

```sh
python main.py enrich batch-test/list.json --places batch-test/places.json --max-reviews 0 --language zh-TW
```

預期：

- Console 只新增 **1 個 run**，INPUT 的 `startUrls` 有 2 筆，`maxReviews` 是 0。
- 正常且可配對時，報告 `succeeded=2`、`skipped=0`、`failed=0`、`status=completed`，退出碼 0。
- `runId` 與 Console 相同；`batch-test/list.json.apify.json` 保存相同 run ID、dataset ID、輸入及參數，不含 Token。
- 檢查 dataset 中每筆有效資料的 `inputStartUrl` 是否逐字對應兩個輸入 URL；不要以資料排列順序判斷。
- `places.json` 的 URL 與地點資料配對正確。來源 `list.json` 沒有改寫。
- 若缺少／無法配對 `inputStartUrl`，應回報 partial，資料留在 `list.json.apify.diagnostics.json` 的 `unmatchedRecords`；不要誤判成成功，也不要換用順序配對。

## 3. 快取不啟動新 run

原樣再執行第 2 節的指令。前一輪完全成功時，預期 `succeeded=0`、`skipped=2`、`failed=0`，Console 無新增 run。全部略過時甚至不需要 Token。

若上一輪 partial，本指令會重新讀取原 dataset，並不是另開 run；先處理資料欄位問題再進行其他測試。

## 4. 中斷後接回同一 run

下列指令 **會要求重新爬取並新增一個付費 run**：

```sh
python main.py enrich batch-test/list.json --places batch-test/places.json --max-reviews 0 --language zh-TW --richDetail
```

1. 等待終端印出 `Apify run RUN_ID; recovery journal: ...`，記下 ID；先確認 journal 已有 `runId`。
2. 在原 run 仍執行時按 Ctrl+C。預期本機退出碼 130；Console 的遠端 run 繼續，沒有被取消。
3. **完全照原指令（包含 `--richDetail`）再執行**。預期接回同一 ID，Console 不新增 run；最後讀取原 dataset 並保存。
4. 若遠端已完成但本機尚未處理完，仍應接回原 ID。若本機 journal 早已 `phase=completed`，再次 richDetail 屬於新一輪刷新，會另開 run，不算恢復。

兩個地點可能很快跑完。如錯過中斷時機，本輪無法證明恢復行為；可改用較多不同地點重新測試，費用隨之增加。離線測試另有可重現的等待中斷與寫入中斷案例。

## 5. 恢復時不混用設定

在第 4 節中斷後、恢復成功前，把原指令的 `--language` 改為 `en`，或改 `--max-reviews`、`--places`、`--richDetail`，再執行。

預期：提示 `Recovery settings differ`，退出碼 1，不新增 run、不改舊 journal。恢復原設定才接回。修改同一快照內容也應被拒絕。

若只是 `places.json` 因部分結果已寫入而改變，不算設定變更，仍可恢復。移動／刪除 journal 會失去這項保護，因此不要用刪檔方式重試。

## 6. 遠端失敗／部分完成與明確重試

可在新的刷新 run 執行期間，從 Console **Abort**，待其終止後讓本機讀取結果。應保留可用且可配對的紀錄，整體 `status=partial`，退出碼 1。沒有結果時不應清空已有快取。

- 原設定再執行：同一 run ID，不新增 run。若原命令有 `--richDetail`，仍須帶上它。
- 明確另開 run 重爬全部（**再次付費**）：

```sh
python main.py enrich batch-test/list.json --places batch-test/places.json --max-reviews 0 --language zh-TW --richDetail --new-run
```

- 只重爬沒有詳情的 URL（**可能再次付費**）：

```sh
python main.py enrich batch-test/list.json --places batch-test/places.json --max-reviews 0 --language zh-TW --new-run
```

第二種情況沿用原有快取規則：即使該地點本次刷新失敗，若仍有舊詳情也會跳過。全部有詳情就不啟動 run。要強制刷新應使用 richDetail。

替換已知 run 時，舊 journal／診斷檔會封存為帶隨機識別碼的檔案。無法配對的額外紀錄也使整體保持 partial，即使所有輸入 URL 都已有可用結果；`failed` 仍只計算失敗的輸入 URL。

## 7. 啟動回應遺失：人工接回

啟動前已寫 `phase=starting`，若網路在啟動請求後中斷，或在保存 ID 前關閉程序，journal 可能沒有 `runId`。再次執行時應提示 `Start outcome unknown`，不自動重送；`--new-run` 也不能繞過未知啟動。

1. 在 Console 尋找符合時間及 **完整 INPUT** 的 run。此時可能已有 run，也可能根本沒啟動。
2. 若能確認 ID，沿用原快照、儲存路徑、語言、評論數及 richDetail 設定，加上 `--run-id`。例如原命令沒有 richDetail：

```sh
python main.py enrich batch-test/list.json --places batch-test/places.json --max-reviews 0 --language zh-TW --run-id YOUR_EXISTING_RUN_ID
```

3. 程式會驗證 actor ID 及 key-value store 的 INPUT，再接回；錯誤 actor、URL 或參數應被拒絕，原 journal 保留。
4. 若無法判斷有沒有啟動，停止操作，不猜 ID、不刪 journal 強迫新 run。這個極短故障時間窗不建議用真實網路故障刻意重現；離線測試可精確模擬「POST 已送出但回應遺失」，並驗證只送一次 POST。

## 8. 成功後強制重爬及 all 的恢復

成功完成後再次使用第 4 節 richDetail 指令，預期新增 **1 個 run**，重新取得兩個地點；這是 Q21 的預期行為。

`all` 仍先 capture，不能對同一已存在的輸出路徑重跑。若 all 在 Apify 階段中斷，使用其已完成的快照執行 `enrich`，照抄原 `--places`、評論數、語言及 richDetail；不要重跑 capture 或拿 Selenium `.partial.json` 接續 Apify。

## 回報實測結果

請記錄每個案例的命令（不含 Token）、退出碼、run ID 前後是否相同、Console 新增 run 數量、報告計數與 `inputStartUrl` 是否吻合。需要排查時可提供去識別化的 journal／診斷紀錄；它們不含 Token，但可能包含 URL、地點及評論資料，不應提交到 Git。
