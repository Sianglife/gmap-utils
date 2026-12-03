"""Fetch Taipei Dome details, print the data, and save examples/apify_details.csv.

Run from the project directory after installing the package:
    python examples/apify_details.py
"""
import csv
import json
from pathlib import Path

from dotenv import load_dotenv

from gmap_utils.apify_details import fetch_place_details

TAIPEI_DOME_URL = (
    "https://www.google.com/maps/place/"
    "%E8%87%BA%E5%8C%97%E5%A4%A7%E5%B7%A8%E8%9B%8B/"
    "@25.0428716,121.5581783,16.87z/data=!3m1!5s0x3442abc75d1494bf:"
    "0xa58f6b30749edd04!4m6!3m5!1s0x3442abc75953a09b:0xff4ab59d772a94f8"
    "!8m2!3d25.0424367!4d121.5595066!16s%2Fm%2F025yspj"
    "?entry=ttu&g_ep=EgoyMDI2MTEyMy4wIKXMDSoASAFQAw%3D%3D"
)


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", encoding="utf-8-sig")
    places = fetch_place_details(
        [TAIPEI_DOME_URL], max_reviews=100, language="zh-TW"
    )
    print(json.dumps(places, ensure_ascii=False, indent=2))
    output_path = Path(__file__).resolve().with_suffix(".csv")
    fieldnames = list(dict.fromkeys(key for place in places for key in place))
    with output_path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        if fieldnames:
            writer.writeheader()
        for place in places:
            writer.writerow(
                {
                    key: json.dumps(value, ensure_ascii=False)
                    if isinstance(value, (dict, list))
                    else value
                    for key, value in place.items()
                }
            )
    print(f"Saved {len(places)} records to {output_path}")


if __name__ == "__main__":
    main()
