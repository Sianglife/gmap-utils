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
