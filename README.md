# gmap-utils

gmap-utils 將公開的 Google Maps 分享清單擷取成 JSON，並可透過 Apify 補齊地點詳情、營業資訊、評分與評論。資料可以留在本機，也可以匯出至 MongoDB，供命令列或 Tkinter 桌面介面查詢。

## 快速開始

需要 Python 3.10 以上。在專案根目錄建立虛擬環境。

```sh
python -m venv .venv
```

在 Windows PowerShell 執行 `.\.venv\Scripts\Activate.ps1` 啟用環境。在 macOS 或 Linux 執行 `source .venv/bin/activate`。啟用後安裝專案。

```sh
python -m pip install -e .
```

也可使用專案提供的 Conda 環境，內含 Python 3.14。

```sh
conda env create -f environment.yml
conda activate gmap-utils
```

擷取清單需要可連網的 Chrome 和 Selenium WebDriver。將下方的佔位文字換成公開的 Google Maps 清單分享網址。這個指令會在本機建立清單快照 `my-list.json` 和共用的 `places.json`。

```sh
python main.py capture "<清單分享網址>" -o my-list.json --no-export-mongo
```

省略 `-o` 會自動使用帶 UTC 時間戳記的 `list-*.json`。加上 `--headless` 可在背景啟動 Chrome。每次新建清單會產生新的 `listId`，也可用 `--list-id` 指定已在本機地點庫註冊的清單。

## 常用操作

### 補齊地點與評論

先設定 Apify Token，再以完整的清單快照為輸入。Apify 呼叫可能產生費用，`--max-reviews 30` 將每個地點本次抓取的評論上限設為 30，設為 `0` 則只抓地點詳情。詳情與評論寫入 `places.json`。

```sh
python main.py config set APIFY_TOKEN
python main.py enrich my-list.json --language zh-TW --max-reviews 30 --no-export-mongo
```

預設略過已有非空詳情的地點。調整語言或評論上限時仍會沿用快取，可加上 `--rich-detail` 強制重新抓取。若要依序執行擷取與補齊，可使用 `python main.py all "<清單分享網址>" --no-export-mongo`。

### 繼續處理未完成的清單

擷取時會持續寫入 `*.partial.json`。只有確認清單完整、筆數一致且各地點網址皆可取得，才會寫出正式快照。遇到未完成或中斷時，可用下列方式繼續。

```sh
python main.py continue my-list.partial.json --no-enrich -o my-list-retry.json --no-export-mongo
python main.py continue my-list.partial.json --no-capture --no-export-mongo
```

第一個指令以原網址及原 `listId` 從頭擷取，另存新快照並保留來源。第二個指令只對已取得的地點抓取詳情，結果僅寫入本機地點庫。省略 `--no-enrich` 和 `--no-capture` 時，`continue` 會先重新擷取，再補齊地點詳情。

### 匯出與查詢 MongoDB

設定連線資訊後，可手動匯出已完成的快照及其對應的本機地點庫。若有自訂地點庫，請加上 `--places <檔案路徑>`。下例使用 `gmap_utils` 作為資料庫名稱。

```sh
python main.py config set MONGODB_URI
python main.py config set MONGODB_DATABASE gmap_utils
python main.py config test
python main.py export my-list.json
```

`export` 匯出單一清單、相關地點與評論。`full_dump_place` 匯出本機地點庫中的所有地點與評論，保留資料庫的清單。兩個子命令也可透過 `python export-mongo.py` 執行，直接使用本機 JSON。

```sh
python main.py list
python main.py list -l "<listId>" --filter open --sort rating --desc
python main.py place "<placeId>" --offset 0 --limit 20
```

`list` 顯示已發布的清單，指定 `-l` 後可查清單內的地點、用 `--search` 搜尋名稱，並依順位、名稱、評分或評論數排序。`place` 接受 Google Maps 的 `placeId`、MongoDB 的地點 `_id` 或已儲存的地點網址。

自動匯出預設開啟。清單擷取完成後會先嘗試發布清單，Apify 階段結束後再同步已寫入本機的詳情。若匯出失敗，本機 JSON 仍可用 `export` 重試。僅在本機作業時，可在指令加上 `--no-export-mongo`，或將 `AUTO_EXPORT_MONGO` 設為 `false`。

### 桌面介面

```sh
python main.py gui
```

桌面介面需要 Tkinter 與圖形顯示環境。可在介面內設定服務連線、新增清單、繼續抓取、手動匯出，以及查看背景任務進度。連上 MongoDB 後，可瀏覽已發布的清單、依營業狀態篩選地點、查看營業時間及分頁評論。選取清單後，可從「清單檔案」還原已封存的原始快照，或另存該清單的地點庫。

## 設定

可將 `.env.example` 複製為專案根目錄的 `.env`，或用 `python main.py config set` 個別設定。作業系統環境變數優先於 `.env`，當次指令的選項可覆蓋對應的執行設定。用 `python main.py config show` 查看檔案設定和受環境變數覆蓋的欄位。透過 CLI 設定 Token 或 MongoDB URI 時，請依提示輸入。參見 [環境變數範本](.env.example)。

| 變數 | 預設值 | 用途 |
| --- | --- | --- |
| `APIFY_TOKEN` | 空白 | 呼叫 Apify 時使用的憑證 |
| `MONGODB_URI` | 空白 | MongoDB 連線字串 |
| `MONGODB_DATABASE` | 空白 | 匯出與查詢的資料庫名稱 |
| `AUTO_EXPORT_MONGO` | `true` | 擷取或補齊後自動同步至 MongoDB |
| `HEADLESS` | `false` | 讓 Selenium 以無視窗模式執行 Chrome |
| `MAX_REVIEWS` | `70` | 每個地點每次抓取的評論上限 |
| `APIFY_LANGUAGE` | `en` | Apify 的資料語言，例如 `zh-TW` |
| `RICH_DETAIL` | `false` | 重新抓取已有詳情的地點 |
| `PLACES_PATH` | `places.json` | 共用地點庫路徑，相對路徑以執行目錄為準 |

使用 `python main.py --help` 查看所有子命令，或用 `python main.py <子命令> --help` 查看個別選項。

## 專案架構

```text
gmap-utils/
├── main.py                         # CLI 與桌面介面的入口
├── export-mongo.py                 # 獨立 MongoDB 匯出入口
├── pyproject.toml                  # 套件中繼資料與相依套件
├── environment.yml                 # Conda 環境
├── .env.example                    # 設定範本
├── src/gmap_utils/
│   ├── __init__.py
│   ├── config.py                   # 共用設定與 .env 讀寫
│   ├── services.py                 # CLI／GUI 共用任務流程
│   ├── task_manager.py             # GUI 背景任務、進度與取消
│   ├── personal_list_crawler.py    # 清單快照、完整性驗證與 Apify 補齊
│   ├── selenium_list_crawler.py    # 操作 Chrome、讀取清單及地點網址
│   ├── apify_details.py            # 呼叫 Apify Google Maps Actor
│   ├── place_store.py              # 本機地點合併、JSON 寫入與檔案鎖
│   ├── review_data.py              # 評論累積與來源版本比較
│   ├── mongodb_export.py           # 匯出、索引、地點合併與快照發布
│   ├── mongo_cli.py                # 獨立匯出指令解析
│   ├── query.py                    # MongoDB 查詢與 JSON 還原
│   └── gui/
│       ├── __init__.py
│       ├── app.py                  # 清單、地點、評論與任務介面
│       ├── dialogs.py              # 擷取、續抓與設定對話框
│       └── styles.py               # Tkinter／ttk 樣式
├── examples/
│   ├── fetch_list_urls.py          # 將公開清單的地點網址寫成文字檔
│   ├── apify_details.py            # 查詢單一地點、儲存 CSV 並印出 JSON
│   └── mongodb_export_fixture.py  # 產生離線匯出測試資料
├── tests/                          # 單元測試、流程測試與 GUI 冒煙測試
├── spec/                           # 設計決策、實作計畫與驗證紀錄
├── *.json                          # 版控中的擷取快照及未完成快照
├── .gitignore
├── LICENSE
└── README.md
```

CLI 與 GUI 透過 `services.py` 執行擷取、補齊與匯出。查詢走 `query.py`，由 MongoDB 讀取已發布的清單和地點資料。

| 資料 | 內容 |
| --- | --- |
| 清單快照 | 清單 ID、來源網址、擷取時間、完成狀態、錯誤與按原順序排列的項目。相同地點可出現在多個位置。 |
| `places.json` | 以 `listIds` 登記本機清單 ID，並在 `places` 共用地點紀錄。每筆紀錄保存網址別名、可取得的 `placeId`、詳情與累積評論。 |
| MongoDB | `lists` 存清單中繼資料，以 `listId` 命名的集合存各順位與地點參照，`places` 與 `reviews` 分別存地點及評論。GridFS 的 `list_snapshots` 保存原始 JSON。 |

MongoDB 單清單匯出要求快照的 `status` 為 `completed`、`completed` 為 `true`，且快照中的每個網址都能在地點庫找到。地點的 `reviewsCount` 是來源回報的評論總數，`storedReviewsCount` 是實際匯入的評論數。

## 測試

```sh
python -m pip install -e ".[test]"
python -m unittest discover -s tests
```

預設使用測試替身與 `mongomock`，可離線執行。GUI 測試在 Tkinter 或圖形顯示環境不可用時會跳過。若要產生獨立的匯出測試資料，可執行 `python examples/mongodb_export_fixture.py export-fixture`，參數須是尚未存在的目錄。使用實際 MongoDB 的驗證方式見 [MongoDB 匯出測試說明](spec/mongodb-export-testing.md)。

## 授權

[MIT License](LICENSE)
