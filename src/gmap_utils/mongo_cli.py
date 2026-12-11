"""Standalone MongoDB export CLI; the orchestration remains importable."""

import argparse
import json
from pathlib import Path
import sys

from dotenv import load_dotenv

from .mongodb_export import export_snapshot, full_dump_place


def main(argv=None):
    parser = argparse.ArgumentParser(description="Export local Google Maps JSON to MongoDB")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("export", help="Export a completed list and its places/reviews")
    one.add_argument("snapshot", type=Path)
    full = commands.add_parser("full_dump_place", help="Export all local places/reviews, leaving lists alone")
    for command in (one, full):
        command.add_argument("--places", type=Path, default=Path("places.json"))
        command.add_argument("--database", help="Override MONGODB_DATABASE")
    args = parser.parse_args(argv)
    try:
        load_dotenv(Path(__file__).resolve().parents[2] / ".env", encoding="utf-8-sig", override=False)
        if args.command == "export":
            report = export_snapshot(args.snapshot, places_path=args.places, database=args.database)
        else:
            report = full_dump_place(args.places, database=args.database)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] == "completed" else 1
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1
