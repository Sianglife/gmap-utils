# Gmap utils (3 hours)
## Personal List Crawler
### Selenium List Crawling (1.5 hours)
+ 手動實作自動化控制
#### Fetch list 
1. 開啟List頁面
2. Foucs在 class `SMP2wb fHEb6e`，click
3. 複製原始Mapurl
### Apify detail / comments (1 hour)
1. 將 原始Mapurl 放入[Map Crawler](https://apify.com/compass/crawler-google-places#search-terms) 的Google Map URL區域
2. 取得
    + 開業狀況 `permanentlyClosed`
    + `temporarilyClosed`
    + 營業時間 `openingHours`
    + 評價 `totalScore`、`reviewsCount`、`reviews`
### MongoDB export (0.5 hour)

## GUI Viewer & Editor (1 hours)
### From mongoDB fetch Data 
### config
### list
### detail

## LLM Interface(optional)

## Desktop Viewer / CLI（本階段定案）

2026-12-18 使用者確認以 Tkinter + ttk 實作本機 Viewer（Editor 與 LLM 延後），
GUI 與 CLI 共用設定、抓取任務及查詢。詳見 [gui-plan.md](gui-plan.md) 與 decisions。
