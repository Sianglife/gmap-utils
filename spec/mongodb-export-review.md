# MongoDB PR 實作／設計一致性檢查

依 spec/agents.md 的合併前檢查規則，對照 Q22–Q42 定案與本次完整流程。此文件供 draft PR 審閱，不代表已合併；PR 或目標分支有相關修改時需更新受影響的檢查。

程式證據：[MongoDB exporter](../src/gmap_utils/mongodb_export.py)、[同檔評論保存](../src/gmap_utils/place_store.py)、[版本及評論累積](../src/gmap_utils/review_data.py)、[來源時間](../src/gmap_utils/apify_details.py)、[main 串接](../main.py)、[獨立 CLI](../src/gmap_utils/mongo_cli.py)。
測試證據：[DB 契約](../tests/test_mongodb_export.py)、[本地評論](../tests/test_review_persistence.py)、[CLI／main](../tests/test_mongo_cli.py)。

## 需求到程式的對照

| 已確認需求 | 實作證據 | 驗證 |
| --- | --- | --- |
| 單清單只匯出引用地點、full_dump_place 包含全部地點／評論而不動清單 | mongodb_export.py 的 export_snapshot/full_dump_place/_snapshot/_export | scoped export、full dump collections before/after 比對 |
| lists/places/reviews/[list_id] 分工，重複位置、nullable placeId | ensure_indexes/_place/_items | 真實 DB 部分唯一索引、多個 null IDs、A/B/A 三位置 |
| places 不刪除、同地點舊 ID 保留轉向 | _place/resolve_place/_family | URL 合併、不同已知 ID 衝突、舊引用仍能解析、redirect 寫一半後修復 |
| 地點詳情無內嵌評論、兩種評論總數皆存 | _details/_place/_reviews_body | source total=1000、DB total=1；評論去重／合併／中斷重算 |
| 所有有效 actor records 的評論同檔累積、無 reviews.json | place_store.py save_details；review_data.py accumulate/review_entries | 多 chunk、跨次取得、URL 合併、舊格式、無 ID 原始資料保存 |
| 抓取時間決定新舊，發布時間保留 | apify_details.py ObservedRecords；review_data.py revision；_review | run finish provenance、raw payload 不變、舊編輯不能回蓋新觀察、publishedAtDate 保留 |
| 舊詳情／空值不覆蓋新版，版本不明衝突回報 | revision/_place/_review/_begin_list | 舊清單、同時間不同內容、無時間、placeholder、舊 parent 仍可補未見評論 |
| 清單移除直接刪除，不刪 paid places/reviews | _items，沒有 places/reviews delete 路徑 | 移除部分／全部成員後地點及評論數不減 |
| 保留部分 DB 成果、重跑不重複、未完成清單不可查 | _export 的 status/cleanup；get_list_items/get_reviews | 中斷、response lost、失敗狀態、lease 到期修復、查詢途中版本變更 |
| CLI/main 最後觸發，部分 Apify 失敗不掩蓋退出碼 | export-mongo.py、mongo_cli.py、main.py | capture/enrich/all 旗標、partial、Ctrl+C、未帶旗標、DB 錯誤 |
| 安全的來源與設定驗證、不為 export 重爬 | _load_places/_snapshot/_connection | 缺設定、保留 collection 名稱、缺 URL、來源 ID 自相矛盾、實際 CLI 無 Token 的快取 enrich |

程式路徑均位於 src/gmap_utils，測試分布於 test_review_persistence.py、test_mongodb_export.py、test_mongo_cli.py 及既有 tests。

## 複查中發現並修正的缺口

- 不只挑一筆最新 details 再抽評論；從所有有效 records 先保存評論，URL 合併也帶入已累積評論。
- 不以 import/export 的執行時間偽造舊來源版本；直接 fetch 傳遞 run finishedAt，舊 JSON 缺時間則保持未知。
- 同內容的新觀察仍推進 fetchedAt，避免較舊但內容不同的評論之後回蓋。
- 地點詳情略過不代表略過其中尚未收錄的評論；分開套用版本規則。
- DB 相同 placeId 的部分唯一索引不能讓多個 null IDs 衝突；既有索引的 options 不相容時明確報錯。
- 評論計數以 DB aggregation 去重重算，避免客戶端加總或重跑累加。寫入 lease、epoch、pending/current 防止競爭與中斷後宣稱錯誤計數。
- compare-and-set 回傳自身寫入的 revision，不在寫完後讀到另一個 writer 的版本而繼續覆蓋；有對應 interleaving 測試。
- 合併途中中斷後從 retained place family 修復；新來源較新的評論可先解決舊重複內容，再轉向舊評論紀錄。
- 查詢不只在讀取前檢查完成狀態，讀取後也檢查版本／epoch，避免跨更新讀到混合結果。
- 清理 DB lease 的失敗不能覆蓋原 KeyboardInterrupt；硬中斷留下 writing 也不可作完整資料查詢。

## 驗證結果

- Apify Client 3.6.0：完整 suite **130 項**通過。
- Apify Client 2.5.1：完整 suite **130 項**通過。
- 真實 MongoDB 8.3.17：同一組 DB 契約測試 **39 項**通過；每項建立並清理自己的隨機測試 database。
- 實際執行 standalone export、full_dump_place、main enrich --exportMongo：單清單寫入 2 places／2 reviews／3 位置；full dump 新增無關清單地點後為 3／3，清單不變；快取 enrich 不需 Token，DB 重跑均為 skipped。
- 包含安裝 test extra、CLI help 與 git diff --check；沒有執行付費 Apify actor 或連到正式 DB。

## 明確限制與整合邊界

- 沒有 cross-collection transaction；失敗清單暫不可查，已成功 DB 寫入保留。硬 kill 後 lease 最長需等待 30 秒再恢復。
- 本地 JSON 沒有保存、且沒有原始備份的歷史評論不能還原；缺 ID 或無法比較版本的資料保留並報錯，不做推測配對。
- 單則評論或非評論詳情仍可能超過 BSON 上限，會報錯而不截斷。大量資料的效能壓測不在本次驗收聲明內。
- 並行競爭保守回報衝突／pending 並重跑，不承諾任意多 writer 都無衝突完成。
- 目前 main 尚未合併批次 PR #4，這次不改該 PR。save_details 的舊呼叫仍可用；批次若提供父層 scrapedAt 可直接保存來源時間，否則整合時要傳 observed_at，不能把 dataset 重讀時間當成新觀察。相關批次恢復整合須於兩個 PR 合併時再查驗。

對目前 main 範圍，未發現尚未處理的需求實作缺口；上述限制與程式及 README 一致。待 draft PR 審查，未自行執行合併。
