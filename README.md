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
are in [`spec/decisions.md`](spec/decisions.md); `spec/plan.md` is the original
planning background.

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
default. Pass `--places PATH` to use another store.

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
its existing cache is preserved, and other matched URL groups are still saved.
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
`succeeded`, `skipped`, `failed`, and `errors`. Batch reports also include `status`,
`runId`, `datasetId`, `remoteStatus`, `statePath`, `diagnosticsPath`, and `unmatched`.
Skips are not failures and need no Apify credentials. Duplicate URLs in one snapshot are processed only once.
It leaves the source snapshot intact. Each place entry in the shared store
keeps the observed URLs in `urls`, an optional `placeId`, and the most recent
detail payload according to Apify's `scrapedAt`. A detail payload without a
usable timestamp does not replace one with a known timestamp.

The CLI and `examples/apify_details.py` automatically load the project's root
`.env`, regardless of the working directory. Existing process environment
variables take priority. UTF-8 files with or without a BOM are supported.


### One batch and recovery after interruption

`enrich` (including the enrichment stage of `all`) submits all uncached distinct
URLs together with one `startUrls` input and one actor start. Results are grouped
only by exact `inputStartUrl`, never by response order or the output `url`.
Unmatched non-empty records are saved in a diagnostic sidecar and make the batch
partial. Valid groups are saved even when other groups fail or the remote run
fails, is aborted, or times out. Source snapshots remain unchanged.

An atomic `<snapshot>.apify.json` journal stores the request, settings and IDs.
It is created **before** the paid start; automatic start retries are disabled.
Ctrl+C exits locally with 130 and leaves the remote actor running. Run the same
`enrich` command, with the same snapshot, store path, review limit, language and
richDetail setting, to resume that run. Changed settings are rejected when
resuming, even if some details have already been saved. Dataset download errors
and local save failures retain the journal for another read/save attempt.

```sh
# Resume using the original settings (keep --richDetail if originally supplied):
python main.py enrich list-next.json --language zh-TW
# Explicitly authorize a new paid run after a known failed/partial batch:
python main.py enrich list-next.json --language zh-TW --new-run
# Force all distinct URLs into that new batch, including cached details:
python main.py enrich list-next.json --language zh-TW --richDetail --new-run
# Repair a start whose response was lost; actor and INPUT are verified first:
python main.py enrich list-next.json --language zh-TW --run-id EXISTING_RUN_ID
```

An ambiguous start with no saved run ID blocks further starts, including
`--new-run`; inspect Console and attach the verified existing ID. Completed
successful batches may be refreshed with `--richDetail` alone, which starts a
new run. Failed/partial batches require `--new-run` for another paid start,
including when richDetail is set. It still respects the normal cache rules;
without richDetail, an old non-empty detail payload counts as cached.
Old journals and diagnostics are archived when a known batch is replaced.

The recovery flags are available on `enrich`. After `all` is interrupted during
Apify, use `enrich` on the completed snapshot with the original settings; `all`
still refuses existing capture outputs. Selenium partial snapshots cannot be
enriched. A batch with an unsuccessful remote status or unmatched records exits
with 1 even if every input URL happened to yield usable details. No automatic
extra run, split into per-URL runs, remote abort or resurrection is performed.

See [the real Apify test procedure](spec/apify-batch-testing.md) for setup,
commands, expected run counts, Ctrl+C recovery and explicit paid refresh checks.
The direct `fetch_place_details()` API remains a one-call fetch without a
recovery journal; use `enrich_snapshot()` for resumable batch orchestration.
