"""Print list metadata and items as they are discovered; do not save files.

Run from the project directory after installing the package:
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL"
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL" --headless
"""

import argparse
from contextlib import closing

from gmap_utils.selenium_list_crawler import fetch_list_urls


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("list_url", help="Public Google Maps list URL")
    parser.add_argument("--headless", action="store_true", help="Run Chrome without a window")
    args = parser.parse_args()

    with closing(fetch_list_urls(args.list_url, headless=args.headless)) as events:
        for event in events:
            print(event, flush=True)


if __name__ == "__main__":
    main()
