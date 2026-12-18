# gmap-utils

Python utilities for working with Google Maps lists, using Selenium.

## Setup with Anaconda

From the project directory in Anaconda Prompt or a Conda-enabled terminal:

```sh
conda env create -f environment.yml
conda activate gmap-utils
```

If the environment already exists:

```sh
conda activate gmap-utils
python -m pip install -e .
```

Verify the installation:

```sh
python -c "import gmap_utils, selenium; print(selenium.__version__)"
```

The Python package is in `src/gmap_utils/`. Current decisions and pending work
are in [`spec/decisions.md`](spec/decisions.md) and [the GUI implementation plan](spec/gui-plan.md).


## 桌面 GUI / CLI（繁體中文）

GUI 使用 Python 標準函式庫 Tkinter + ttk；不需要另外安裝 GUI 套件。Windows
建議使用包含 Tcl/Tk 的 Python，先在專案根目錄測試 `python -m tkinter`。
請在同一個 Python 環境安裝專案並啟動 GUI。若使用 Conda，先執行
`conda activate gmap-utils`。若專案已有 `.venv`，可在 PowerShell 執行
`.\.venv\Scripts\Activate.ps1` 切換環境。

```powershell
python -m pip install -e .
# 選擇性：第一次使用可複製設定範本
if (!(Test-Path .env)) { Copy-Item .env.example .env }
python main.py gui
```

若已有 `.env`，不要覆蓋。GUI 的「設定」可直接建立或更新同目錄的 `.env`，
保留其他變數與註解。URI / Token 預設遮蔽；MongoDB 連線測試只執行 ping。
作業系統環境變數仍優先於檔案。設定檔不提交到 Git。

### 介面

- Dashboard：可收合的清單側欄、中央地點列表、右側基本資訊／營業時間／評論。
  只讀取標記完成且已發布的 MongoDB 清單；不編輯或刪除資料。
  地點來源沒有詳情或歇業旗標時顯示「狀態未知」。正常營業表示未被標記為歇業，
  不代表目前時間營業中。點擊順位、名稱、評分、評論欄位切換排序，排序不持久化。
- 新增清單：輸入公開網址、可選輸出路徑與既有 List ID，勾選 Apify 詳情補齊。
- 繼續抓取：選擇 JSON 或 .partial.json，獨立勾選重新擷取 Map／Apify 補齊；
  重新擷取使用同一 listId、全新快照及最新清單順序，來源檔案不會刪除或覆寫。
  不會將舊快照附加到新快照，因此不會引入重複資料；原始清單若本就有重複位置，
  仍依既有資料完整性契約保留該位置。
- 設定：MongoDB URI、Database Name、APIFY_TOKEN、自動匯出及連線測試。
  New / Continue 的收合進階區會保存 Headless、最大評論數、資料語言、強制更新及
  Places 檔案路徑的預設值；GUI 介面 zh-TW 與 Apify 預設 en 分開。
- 背景任務：一次一項擷取／補齊／匯出，底部可收合日誌與進度。取消是合作式停止，
  等候目前 Selenium 事件、Apify 請求或 MongoDB 匯出安全結束，不會強制殺死寫入程序。
  Viewer 查詢在獨立的唯讀 worker 中，不阻塞視窗。MongoDB 不可用時仍可本機抓取；
  自動匯出失敗回報錯誤但保留 JSON，可從「匯出」選單重試。

### 新增命令

```sh
python main.py gui
python main.py list
python main.py list -l LIST_ID
python main.py list -l LIST_ID --filter closed --sort rating --desc
python main.py list -l LIST_ID --search "coffee"
python main.py place PLACE_ID --offset 0 --limit 20

# Continue 預設兩階段都執行；重新捕獲保留舊快照
python main.py continue old.partial.json -o new.json
# 僅重新擷取
python main.py continue old.json --no-enrich
# 僅補齊已取得 URL 的 Apify 資料（partial 不匯出）
python main.py continue old.partial.json --no-capture --enrich

# 只匯出，不重新爬取
python main.py export completed.json
python main.py full_dump_place

python main.py config show
python main.py config set AUTO_EXPORT_MONGO false
python main.py config set APIFY_TOKEN
python main.py config test
```

`list --filter` 支援 all、open、temporarily-closed、permanently-closed、
closed（兩種歇業）、unknown；排序支援 position、name、rating、reviews。
單一地點接受 Google Place ID、MongoDB placeRef 或 Maps URL。評論使用 offset/limit。
CLI 進度與日誌輸出至 stderr，查詢與階段結果輸出至 stdout，並保留 0/1/130 退出碼。
CLI 單次旗標不更改 .env；使用 `config set` 才永久儲存設定。
`config show` 遮蔽敏感值，設定憑證請在互動提示輸入，不放在命令列歷史。
`--no-headless`、`--no-rich-detail`、`--no-export-mongo` 可覆寫已儲存預設。
獨立 `export-mongo.py` 命令仍可使用。

部分快照只能在 `continue --no-capture --enrich` 例外流程補齊已取得的 URL，
不更改完成標記且不匯出；普通 `enrich` 仍要求完整快照。帶有 Map 抓取的 Continue
在新快照不完整時不啟動 Apify。啟用自動匯出時，完整 JSON 寫好後會先存入 MongoDB
並發布清單，再開始 Apify。Apify 部分失敗時，仍會嘗試匯出已取得的詳情並保留失敗退出碼。
Apify 抓取可能付費；強制更新會重新請求所有不同 URL。

## Fetch place details

Set your Apify API token in PowerShell:

```powershell
$env:APIFY_TOKEN = "your-apify-token"
```

```python
from gmap_utils.apify_details import fetch_place_details

places = fetch_place_details(
    ["https://www.google.com/maps/place/?q=place_id:ChIJN1t_tDeuEmsRUsoyG83frY4"],
    max_reviews=70,
    language="zh-TW",
)
```

The function runs Apify's [Google Maps Scraper](https://apify.com/compass/crawler-google-places/input-schema)
and waits for completion. It returns full place records, including available
closure status, opening hours, scores, review counts, and reviews. The default
is up to 70 newest reviews per place in English; use `max_reviews=0` for details
only. You can also pass `token=` directly. Runs incur Apify charges.

Results follow dataset order and may omit unavailable fields. For more than
5,000 reviews, Apify can return multiple records for the same place. Failed runs
raise `RuntimeError`; API and dataset errors propagate to the caller.

Run the offline tests with `python -m unittest discover -s tests`.

To fetch Taipei Dome details and print the full response as formatted JSON, set
`APIFY_TOKEN` and run:

```sh
python examples/apify_details.py
```

The example also saves `examples/apify_details.csv`, overwriting it on each run.
Each place is one row; nested objects and lists (including reviews) are stored
as JSON in their cells. The CSV uses UTF-8 with a BOM for Excel compatibility.

The example also loads `APIFY_TOKEN` from the project's root `.env` file,
regardless of the working directory. Existing environment variables take priority.
Use `APIFY_TOKEN=your-apify-token` in `.env`, which is ignored by Git.

## Personal List Crawler

[`fetch_list_urls()`](src/gmap_utils/selenium_list_crawler.py) opens a public
Google Maps list, clicks its places, and yields their browser URLs as `ListItem`
events. When the available rows run out before the reported total is reached,
it scrolls the list's `scroll_panel` and waits for more rows. Two consecutive
waits without additional rows stop loading and report `LOAD_INCOMPLETE` when
the known total has not been reached. When the total is unavailable, the crawler
keeps discovering rows until two consecutive waits find no additional rows.
`ListMetadata` events report the observed count and completeness; a change
between the initial and final totals reports `LIST_CHANGED`.
Chrome starts with `--force-device-scale-factor=0.25`. The crawler reloads the
list between places and before retrying a failed place, then scrolls back to
the requested position. Reloading, row lookup, scrolling, clicking, URL-change
and detail-container visibility waits, and reading the URL all run inside the
same two-attempt limit per place. An exhausted place yields an error and
processing continues with the next known position. If the total is unknown
and further positions cannot be discovered after both attempts fail, the
crawler records `LOAD_INCOMPLETE` and preserves its results.
Browser startup, final verification, and shutdown also get two attempts;
exhausted failures are recorded in the final metadata.

`capture` consumes these events, saves progress to a JSON snapshot, and
registers the place URLs in the shared store. `enrich` reads a completed JSON
snapshot and fetches place details into that store. Capture does not call Apify.
Each captured URL is added to the snapshot before updating the shared store.
A failed shared-store write gets one retry; if both attempts fail, capture
records `EXPORT_FAILED` with the position, preserves the URL with a null
`placeId`, and continues with the next place. This leaves a partial snapshot;
the URL still counts as successfully captured.

```sh
python main.py capture "PUBLIC_LIST_URL" -o list-first.json
python main.py capture "PUBLIC_LIST_URL" --list-id "LIST_ID_FROM_FIRST_SNAPSHOT" -o list-next.json
python main.py enrich list-next.json --language zh-TW
# Fetch all distinct URLs, including previously registered places:
python main.py enrich list-next.json --language zh-TW --richDetail
```

Run both stages with `all`:

```sh
python main.py all "PUBLIC_LIST_URL" -o list-first.json --language zh-TW
python main.py all "PUBLIC_LIST_URL" -o list-next.json --language zh-TW --richDetail
```

`all` captures the list, then enriches the completed snapshot returned by
capture. It accepts the capture options (`--output`, `--list-id`, `--headless`)
and enrichment options (`--max-reviews`, `--language`, `--richDetail` or
`--rich-detail`). Both stages use the same `--places` path. Incomplete or failed
captures retain their partial snapshot and skip enrichment. The command prints
the capture status and path, followed by the enrichment JSON report when that
stage runs. Capture or enrichment failure returns exit code 1; interruption
returns 130. Normal success returns 0.

Capture defaults to a visible browser and supports `--headless`. An incomplete
capture leaves a `.partial.json` with its progress and issues. Use a fresh output
path for each run. All commands use `places.json` in the working directory by
default, or `PLACES_PATH` from `.env`. Pass `--places PATH` to override this for one run.

Capture writes a formal JSON snapshot only after completeness checks pass.
Unknown totals, mismatched counts, unconfirmed loading, and failed place URLs
leave the snapshot incomplete. The snapshot contains the issues and counts;
the CLI prints its status and path and exits with a nonzero status when
incomplete (130 when interrupted).
Any metadata event with an unavailable total records `TOTAL_UNAVAILABLE` in
both JSON capture and the TXT example, even if a later total becomes available
and matches. Crawling continues and preserves the URLs already collected.

List-name extraction gets up to two attempts and records failures as warnings.
Personal place notes are outside the capture scope. The existing `note` and
`note_warning` event fields and snapshot `note` field remain for compatibility;
the crawler does not populate them. Missing notes do not generate warnings.

### URL text-file example

```sh
python examples/fetch_list_urls.py "PUBLIC_LIST_URL"
python examples/fetch_list_urls.py "PUBLIC_LIST_URL" --output examples/my-list.txt
```

The example uses a visible browser by default. It writes one URL per line to
`examples/list_urls.txt`, beside the script regardless of the working directory,
and overwrites that file on each run. `--output` overrides the path; relative
overrides are resolved from the working directory. At the end it prints the
expected count, the number of URLs written, errors, warnings, and the list name.
Results already written are retained if crawling fails. This TXT output does not update
`places.json` and is not an input to `enrich`; use `main.py capture` for that flow.

### Current limitations and validation

- If any observed total is unavailable, completeness cannot be verified even
  when scrolling finds no additional rows or a later total matches.
- Total parsing for thousands separators such as `1,234` remains an observation
  issue in [the decision log](spec/decisions.md); the parser is unchanged.
- The detail wait only requires a visible matching container. It does not
  verify the loaded place's identity or enforce stricter place-URL checks.
- The adapter and its consumers can still report duplicate `LOAD_INCOMPLETE`
  issues. `LIST_CHANGED` now keeps only the detailed count-change message.

The automated suite uses mocked browsers and Apify clients. Its passing results
do not establish live Google Maps behavior. Browser acceptance testing should
use a visible browser so the user can observe the operations.

### Click failure: what was reproduced

Before the retry fix, the review used an ad-hoc, offline fault-injection check,
not a live browser:

1. Mock the Selenium driver and provide a list with two rows and a total of two.
2. Make the first row's `click()` raise
   `ElementClickInterceptedException("overlay")` deliberately.
3. Run the then-current `fetch_list_urls()` through `capture_list()` with temporary
   snapshot and place-store paths; record which rows are clicked.
4. Observe that only the first row is attempted. Its exception escapes the
   adapter because `click()` is outside the per-place `try` block. The snapshot
   layer catches it as `BROWSER_ERROR`, also reports `LOAD_INCOMPLETE` and
   `COUNT_MISMATCH`, and saves a failed partial snapshot with zero successes.

This established the old control flow when that exception occurred. It did not
establish that Google Maps actually displayed an overlay. The automated suite
now injects intercepted, non-interactable, and stale-element click failures and
checks that a place gets at most two attempts, then yields an error while the
next place is still processed. It also covers successful retry and wait timeout
cases. These are mock tests, not live Google Maps observations.

### Reloading the list between places and before retries

After processing each place, the crawler reopens the source list with
`driver.get(list_url)` before processing the next place, then scrolls to the
needed position. The second attempt for the same place also starts by reloading
the list. It does not navigate browser history or use a separate details tab.

Reloading is intended to reduce the risk of capturing an incorrect or duplicate
URL before navigation has completed, or while Maps is still transitioning
between two places. This is a precaution, not a guarantee that the captured URL
identifies the intended place; stronger place-identity validation remains
deferred. An actual click can still be intercepted even when a row is visible
and enabled; per-place retry handles that case.

After at least one place has been processed, the final completeness check also
reloads the list before reading its total and checking the rows. For an empty
list, the crawler may reuse the visible list without forcing a reload. Totals
are the values observed in the UI; the checks do not guarantee that the source
remained unchanged throughout the crawl.

### List-change reporting and remaining duplicate issues

Previously, the adapter emitted a detailed `LIST_CHANGED`, while
`personal_list_crawler._capture()` added a generic one before merging incoming
issues. The merge compared the entire `{code, message}` entry, so differing
messages caused duplicate reports of the same change.

The consumer now merges the adapter's detailed issue first and keeps a single
`LIST_CHANGED`. If metadata counts change without an accompanying issue, the
consumer supplies the same detailed message format. A 44-to-45 change retains:

```text
LIST_CHANGED: 清單總數於執行期間改變：開始 44 筆，結束 45 筆
```

`LOAD_INCOMPLETE` remains a separate duplication case: the adapter can supply a specific loading error,
then the consumer appends a generic error because `end_reached` is false. The
TXT example also supplements incoming issues with a generic loading error.
The duplication affects error reporting, not URL counts or Apify calls; the
capture remains incomplete either way. `LIST_CHANGED` and `COUNT_MISMATCH`
describe different failed checks and can legitimately coexist.

Deduplication of `LIST_CHANGED` does not collapse item failures at different
positions merely because their codes match. `LOAD_INCOMPLETE` deduplication
has not been changed.

### Enrichment and cached details

Enrichment defaults to `richDetail=False`: URLs with a non-empty `details`
dictionary in the shared store (including aliases) are skipped without calling
Apify. Unknown URLs and records with missing, null, empty, or non-dictionary
`details` are fetched. No specific detail fields are required for reuse.
New Apify records are filtered to non-empty dictionaries before saving. Mixed
results retain valid records; if none remain, that URL is reported as failed,
its existing cache is preserved, and enrichment continues with the next URL.
Use `--richDetail` (alias
`--rich-detail`) or `enrich_snapshot(path, richDetail=True)` to fetch every
distinct URL. The first enrichment after capture populates placeholder details
without this flag; subsequent runs reuse those details. This option
applies to enrichment; capture itself does not call Apify.

Both `enrich` and `all` accept `--max-reviews` (default: 70 per place).
For example, `python main.py enrich list.json --max-reviews 40` requests up to
40 newest reviews per fetched place; use `--max-reviews 0` for details only.
Python callers can set `max_reviews` on `enrich_snapshot` or `fetch_place_details`.

Changing `--max-reviews` or `--language` alone does not refresh cached details.
Add `--richDetail` to fetch them again with the new settings.

Enrichment uses `APIFY_TOKEN` for requests and emits a JSON report containing
`succeeded`, `skipped`, `failed`, and `errors`. Skips are not failures and need
no Apify credentials. Duplicate URLs in one snapshot are processed only once.
It leaves the source snapshot intact. Each place entry in the shared store
keeps the observed URLs in `urls`, an optional `placeId`, and the most recent
detail payload according to Apify's `scrapedAt`. A detail payload without a
usable timestamp does not replace one with a known timestamp.

The CLI and `examples/apify_details.py` automatically load the project's root
`.env`, regardless of the working directory. Existing process environment
variables take priority. UTF-8 files with or without a BOM are supported.

## MongoDB export

Install the project, then set `MONGODB_URI` and `MONGODB_DATABASE` in the project
root `.env` or process environment. The database must be explicit; no default
production database is selected. Existing environment variables take precedence.
Export reads local JSON and never invokes Selenium or Apify.

```sh
python -m pip install -e .
python export-mongo.py export list.json --places places.json
python export-mongo.py full_dump_place --places places.json
```

Single-list export requires a completed capture snapshot and exports only its
referenced places/reviews. `full_dump_place` exports all local places/reviews,
leaving list metadata and membership collections unchanged. `--database NAME`
overrides `MONGODB_DATABASE` on the standalone script.

The main CLI and desktop GUI now automatically export completed captures/enrichment
by default (`AUTO_EXPORT_MONGO=true`). Use `--no-export-mongo` for one run or
set `AUTO_EXPORT_MONGO=false` in the project root `.env`. The existing
`--exportMongo` flag explicitly enables export. Once capture writes a completed
JSON, the workflow archives that file and publishes the list before starting
Apify. After Apify, it updates referenced places and reviews, including saved
data from a partial Apify failure. Interrupted and incomplete captures stay local.
A DB failure can be retried with the standalone script, without repeating capture
or enrichment.

```sh
python main.py capture "PUBLIC_LIST_URL" -o list.json --exportMongo
python main.py enrich list.json --exportMongo
python main.py all "PUBLIC_LIST_URL" -o list-next.json --exportMongo
```

The database has `lists`, shared `places`, independent `reviews`, and one
collection named for each `listId`. The `list_snapshots` GridFS bucket stores
the original completed JSON bytes, indexed by content hash so re-exporting the
same file reuses its copy. Each archived file records the list ID and capture time.
Memberships preserve each position (including
repeated places) and reference a stable internal place ID. Merged duplicate
places are retained as redirects, so old references resolve. Places are never
deleted. Each list export stages immutable membership rows with a unique
`listVersion`, then atomically publishes that version as `lists.publishedVersion`
only while it still owns the lease. Membership `_id` values include the version;
use `position` for the list position. The previous published membership version
is removed during replacement, while places and previously collected reviews
remain. A delayed writer can leave unpublished rows, but cannot change the
published version or delete a successor's rows. Unpublished rows may remain
after interrupted exports and are excluded from queries and membership counts.
Legacy unversioned lists remain readable and migrate on their next export.

`places.details` contains no review array; `reviewsCount` is the source's total
and `storedReviewsCount` is the actual deduplicated DB total. Reviews retain raw
publication time (`publishedAtDate` and `data`) and normalized `publishedAt` for
DB sorting, separately from source `fetchedAt`. Identity is `(placeRef, reviewId)`.
Missing review IDs remain in the local source and are reported as export errors;
author/text matching is not used to guess an identity.

Places compare `scrapedAt`, lists compare `capturedAt`, and reviews compare
`fetchedAt`. Older payloads and empty details do not replace newer valid data;
equal/unknown-time content conflicts retain the DB version and are reported.
Repeated identical data is idempotent. Re-observing unchanged review content at
a later source time advances its observation time, preventing an intermediate
stale edit from being imported afterward. Unseen reviews can be added even if
their parent place details are older than the DB version.

The crawler now accumulates reviews from **all** valid Apify records and later
fetches in a `reviews` field inside the same `places.json` place record. Entries
contain `data`, `fetchedAt`, and, for new fetches, `sourceUrl`. Existing
`details.reviews` is retained for compatibility and is also read by export; no
new reviews JSON file is created. Old comments that were already discarded
cannot be reconstructed. Source run finish time is carried as list metadata
without modifying raw actor records; valid parent `scrapedAt` takes precedence.
Legacy input without a reliable fetch time remains unknown rather than being
stamped with export time.

Writes are not a cross-collection transaction. Successful writes survive a
failure; failed/writing lists are temporarily unavailable until export is rerun.
Use `get_list_items(db, list_id)`, `resolve_place(db, place_ref)` and
`get_reviews(db, place_ref, offset=0, limit=70)` from `gmap_utils.mongodb_export`
for status-aware queries and redirect resolution. They also reject a concurrent
change during a read. Raw DB queries must apply the same status and `canonical`
filters. Raw membership queries must additionally select `listVersion` equal to
the list's `publishedVersion` (missing/null for legacy lists), then recheck the
list's completed status and metadata version, as `get_list_items` does.
Counts are only authoritative when `reviewsCountStatus == "current"`.
Per-list and per-place review leases expire after 30 seconds after a hard kill;
version checks and uniqueness constraints reject conflicting writers. Retry
after the active writer finishes or the lease expires.

Exit codes are 0 for completed, 1 for partial/error/conflict, and 130 for
interruption. A report separates places, reviews and items, with inserted,
updated, skipped, conflicts and failed counts, plus list status. Oversized
individual BSON documents are reported without truncation. Export leaves both
source JSON files unchanged.

See [the implementation plan](spec/mongodb-export-plan.md) and
[MongoDB testing instructions](spec/mongodb-export-testing.md). To run the suite:

```sh
python -m pip install -e '.[test]'
python -m unittest discover -s tests -v
```
