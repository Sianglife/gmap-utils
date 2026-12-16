"""Command-line entry point for the Personal List Crawler."""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from gmap_utils.personal_list_crawler import capture_list, enrich_snapshot
from gmap_utils.place_store import read_json
from gmap_utils.operation import DEFAULT_MAX_REVIEWS
from gmap_utils.mongodb_export import export_snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import-list", help="Preview and apply published list membership")
    importer.add_argument("list_id", metavar="LIST_ID")
    importer.add_argument("--record-dir", type=Path, default=Path("import-records"))
    importer.add_argument("--skip-verify", action="store_true", help="Skip only the final full read-back")
    capture = commands.add_parser("capture", help="Capture a public Google Maps list")
    enrich = commands.add_parser("enrich", help="Fetch Apify details for a completed snapshot")
    enrich.add_argument("snapshot", type=Path)
    all_command = commands.add_parser(
        "all", help="Capture a public Google Maps list, then enrich its completed snapshot",
    )
    for command in (capture, all_command):
        command.add_argument("list_url")
        command.add_argument("-o", "--output", type=Path)
        command.add_argument("--list-id", help="Update a previously imported list")
        command.add_argument("--headless", action="store_true")
        command.add_argument("--resume", action="store_true",
                             help="Resume the partial snapshot at --output; list order must be unchanged")
    for command in (enrich, all_command):
        command.add_argument(
            "--max-reviews", type=int, default=DEFAULT_MAX_REVIEWS,
            help="Maximum reviews per place (default: 70; 0 for details only)",
        )
        command.add_argument("--language", default="en")
        command.add_argument(
            "--richDetail", "--rich-detail", dest="richDetail", action="store_true",
            help="Fetch every distinct URL, including places already in the shared store",
        )
    for command in (capture, enrich, all_command):
        command.add_argument("--places", type=Path, default=Path("places.json"))
        command.add_argument("--exportMongo", action="store_true",
                             help="Export completed local data to MongoDB after this stage")

    args = parser.parse_args(argv)
    try:
        load_dotenv(
            Path(__file__).resolve().with_name(".env"),
            encoding="utf-8-sig",
            override=False,
        )
        if args.command == "import-list":
            from gmap_utils.import_cli import import_list
            return import_list(args)
        if args.command in {"capture", "all"}:
            path = capture_list(
                args.list_url, output=args.output, places_path=args.places,
                list_id=args.list_id, headless=args.headless, resume=args.resume,
            )
            snapshot = read_json(path)
            print(f"{snapshot['status']}: {path}")
            if snapshot["status"] == "interrupted":
                return 130
            if not snapshot["completed"]:
                return 1
            if args.command == "capture":
                if args.exportMongo:
                    exported = export_snapshot(path, places_path=args.places)
                    print(json.dumps(exported, ensure_ascii=False, indent=2))
                    return 0 if exported["status"] == "completed" else 1
                return 0
        else:
            path = args.snapshot
        report = enrich_snapshot(
            path, places_path=args.places,
            max_reviews=args.max_reviews, language=args.language,
            richDetail=args.richDetail,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        failed = bool(report["failed"]) or report.get("status", "completed") != "completed"
        if args.exportMongo:
            exported = export_snapshot(path, places_path=args.places)
            print(json.dumps(exported, ensure_ascii=False, indent=2))
            failed = failed or exported["status"] != "completed"
        return 1 if failed else 0
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
