"""Save discovered URLs to a text file and print a crawl summary.

Run from the project directory after installing the package:
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL"
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL" --headless
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL" --output urls.txt
"""

import argparse
from contextlib import closing

from gmap_utils.selenium_list_crawler import ListMetadata, fetch_list_urls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("list_url", help="Public Google Maps list URL")
    parser.add_argument("--headless", action="store_true", help="Run Chrome without a window")
    parser.add_argument("--output", default="list_urls.txt", help="Output text file (default: list_urls.txt)")
    args = parser.parse_args()

    expected_count = None
    actual_count = 0
    errors = []
    try:
        with open(args.output, "w", encoding="utf-8") as output:
            with closing(fetch_list_urls(args.list_url, headless=args.headless)) as events:
                for event in events:
                    if isinstance(event, ListMetadata):
                        if event.expected_count is not None:
                            expected_count = event.expected_count
                        errors.extend(f"{issue.code}: {issue.message}" for issue in event.issues)
                    else:
                        if event.url:
                            output.write(event.url + "\n")
                            actual_count += 1
                        if event.error:
                            errors.append(event.error)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")

    print(f"預期數量：{expected_count if expected_count is not None else '未知'}")
    print(f"實際數量：{actual_count}")
    print("錯誤內容：")
    if errors:
        for error in errors:
            print(f"- {error}")
    else:
        print("無")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
