"""Save discovered URLs to a text file and print a crawl summary.

The default output is list_urls.txt beside this script in examples/.

Run from the project directory after installing the package:
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL"
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL" --headless
    python examples/fetch_list_urls.py "PUBLIC_LIST_URL" --output urls.txt
"""

import argparse
from contextlib import closing
from pathlib import Path

from gmap_utils.selenium_list_crawler import ListMetadata, fetch_list_urls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("list_url", help="Public Google Maps list URL")
    parser.add_argument("--headless", action="store_true", help="Run Chrome without a window")
    parser.add_argument(
        "--output", type=Path,
        default=Path(__file__).resolve().with_name("list_urls.txt"),
        help="Output text file (default: examples/list_urls.txt)",
    )
    args = parser.parse_args()

    name = None
    expected_count = None
    total_unavailable = False
    end_reached = False
    actual_count = 0
    errors = []
    warnings = []
    try:
        with open(args.output, "w", encoding="utf-8") as output:
            with closing(fetch_list_urls(args.list_url, headless=args.headless)) as events:
                for event in events:
                    if isinstance(event, ListMetadata):
                        if event.name is not None:
                            name = event.name
                        end_reached = event.end_reached
                        expected_count = event.expected_count
                        total_unavailable = total_unavailable or expected_count is None
                        errors.extend(f"{issue.code}: {issue.message}" for issue in event.issues)
                        for warning in event.warnings:
                            if warning not in warnings:
                                warnings.append(warning)
                    else:
                        if event.url:
                            output.write(event.url + "\n")
                            actual_count += 1
                        if event.error:
                            errors.append(event.error)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")

    if total_unavailable or expected_count is None:
        errors.append("TOTAL_UNAVAILABLE: 無法取得預期數量")
    if expected_count is not None and actual_count != expected_count:
        errors.append(
            f"COUNT_MISMATCH: 預期 {expected_count} 筆，實際寫入 {actual_count} 筆"
        )
    if not end_reached:
        errors.append("LOAD_INCOMPLETE: 尚未確認清單已完整載入")

    print(f"預期數量：{expected_count if expected_count is not None else '未知'}")
    print(f"實際數量：{actual_count}")
    print("錯誤內容：")
    if errors:
        for error in errors:
            print(f"- {error}")
    else:
        print("無")
    if warnings:
        print("警告內容：")
        for warning in warnings:
            print(f"- {warning}")
    print(f"清單名稱：{name if name is not None else '未知'}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
