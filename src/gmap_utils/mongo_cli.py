"""Standalone MongoDB exporter, sharing project configuration with the main CLI."""

import argparse
import json
from pathlib import Path
import sys

from .config import load_settings
from .mongodb_export import export_snapshot, full_dump_place


def main(argv=None):
    parser = argparse.ArgumentParser(description="Export local Google Maps JSON to MongoDB")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("export", help="Export a completed list and its places/reviews")
    one.add_argument("snapshot", type=Path)
    full = commands.add_parser("full_dump_place", help="Export all local places/reviews, leaving lists alone")
    for command in (one, full):
        command.add_argument("--places", type=Path)
        command.add_argument("--database", help="Override MONGODB_DATABASE")
    args = parser.parse_args(argv)
    settings = None
    try:
        settings = load_settings()
        places = args.places if args.places is not None else settings.places_path
        database = args.database if args.database is not None else settings.database
        if args.command == "export":
            report = export_snapshot(args.snapshot, places_path=places, uri=settings.uri, database=database)
        else:
            report = full_dump_place(places, uri=settings.uri, database=database)
        print(settings.redact(json.dumps(report, ensure_ascii=False, indent=2)))
        return 0 if report["status"] == "completed" else 1
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(settings.redact(error) if settings else str(error), file=sys.stderr)
        return 1
