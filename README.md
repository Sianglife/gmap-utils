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

The Python package is in `src/gmap_utils/`. Project planning is in `spec/plan.md`.

## Fetch place details

Set your Apify API token in PowerShell:

```powershell
$env:APIFY_TOKEN = "your-apify-token"
```

```python
from gmap_utils.apify_details import fetch_place_details

places = fetch_place_details(
    ["https://www.google.com/maps/place/?q=place_id:ChIJN1t_tDeuEmsRUsoyG83frY4"],
    max_reviews=100,
    language="zh-TW",
)
```

The function runs Apify's [Google Maps Scraper](https://apify.com/compass/crawler-google-places/input-schema)
and waits for completion. It returns full place records, including available
closure status, opening hours, scores, review counts, and reviews. The default
is up to 100 newest reviews per place in English; use `max_reviews=0` for details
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

Fill in [`fetch_list_urls()`](src/gmap_utils/selenium_list_crawler.py) with the
Selenium browser operations. Yield a `ListItem` per discovered position after
browser retries, and `ListMetadata` updates with the final observed count and
end-of-list result. Streaming these events lets each resolved item be saved
before the next browser operation.

```sh
python main.py capture "PUBLIC_LIST_URL" -o list-first.json
python main.py capture "PUBLIC_LIST_URL" --list-id "LIST_ID_FROM_FIRST_SNAPSHOT" -o list-next.json
python main.py enrich list-next.json --language zh-TW
# Fetch all distinct URLs, including previously registered places:
python main.py enrich list-next.json --language zh-TW --richDetail
```

Capture defaults to a visible browser and supports `--headless`. An incomplete
capture leaves a `.partial.json` with its progress and issues. Use a fresh output
path for each run. Both commands use the same `places.json` in the working
directory by default. Pass `--places PATH` to both commands to use another store.

Enrichment defaults to `richDetail=False`: URLs with a non-empty `details`
dictionary in the shared store (including aliases) are skipped without calling
Apify. Unknown URLs and records with missing, null, empty, or non-dictionary
`details` are fetched. No specific detail fields are required for reuse.
Use `--richDetail` (alias
`--rich-detail`) or `enrich_snapshot(path, richDetail=True)` to fetch every
distinct URL. The first enrichment after capture populates placeholder details
without this flag; subsequent runs reuse those details. This option
applies to enrichment; capture itself does not call Apify.

Changing `--max-reviews` or `--language` alone does not refresh cached details.
Add `--richDetail` to fetch them again with the new settings.

Enrichment uses `APIFY_TOKEN` for requests and emits a JSON report containing
`succeeded`, `skipped`, `failed`, and `errors`. Skips are not failures and need
no Apify credentials. Duplicate URLs in one snapshot are processed only once.
It leaves the source snapshot intact. Each place entry in the shared store
keeps the observed URLs in `urls`, an optional `placeId`, and the most recent
detail payload according to Apify's `scrapedAt`. A detail payload without a
usable timestamp does not replace one with a known timestamp.
