"""Command-line and desktop entry point for gmap-utils."""

import argparse
from dataclasses import replace
import getpass
import json
from pathlib import Path
import sys

from gmap_utils.config import (
    DEFAULTS, SECRET_KEYS, file_values, load_settings, overridden_keys, save_settings,
)
from gmap_utils.query import (
    FILTERS, SORTS, connect, filter_rows, list_catalog, list_places, place_details, test_connection,
)
from gmap_utils.services import TaskRequest, run_task


def _toggle(parser, flag, dest, negative, *aliases, help=None):
    group = parser.add_mutually_exclusive_group()
    group.add_argument(flag, *aliases, dest=dest, action="store_true", default=None, help=help)
    group.add_argument(negative, dest=dest, action="store_false", default=None)


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture", help="Capture a public Google Maps list")
    enrich = commands.add_parser("enrich", help="Fetch Apify details for a completed snapshot")
    all_command = commands.add_parser("all", help="Capture and enrich")
    cont = commands.add_parser("continue", help="Recapture and/or enrich a selected snapshot")
    cont.add_argument("snapshot", type=Path)
    _toggle(cont, "--capture", "do_capture", "--no-capture")
    _toggle(cont, "--enrich", "do_enrich", "--no-enrich")
    enrich.add_argument("snapshot", type=Path)
    for command in (capture, all_command):
        command.add_argument("list_url")
        command.add_argument("--list-id")
    for command in (capture, all_command, cont):
        command.add_argument("-o", "--output", type=Path)
        _toggle(command, "--headless", "headless", "--no-headless")
    for command in (enrich, all_command, cont):
        command.add_argument("--max-reviews", type=int)
        command.add_argument("--language")
        _toggle(command, "--richDetail", "rich_detail", "--no-rich-detail", "--rich-detail")
    export = commands.add_parser("export", help="Export a completed JSON snapshot, no crawling")
    export.add_argument("snapshot", type=Path)
    full = commands.add_parser("full_dump_place", help="Export all local places and reviews, no list changes")
    for command in (capture, enrich, all_command, cont, export, full):
        command.add_argument("--places", dest="places_path", type=Path)
        if command not in (export, full):
            _toggle(command, "--exportMongo", "auto_export", "--no-export-mongo", "--export-mongo")
        else:
            command.add_argument("--database")
    listing = commands.add_parser("list", help="List catalogs or places in a selected list")
    listing.add_argument("-l", "--list-id")
    listing.add_argument("--filter", choices=FILTERS, default="all")
    listing.add_argument("--search", default="")
    listing.add_argument("--sort", choices=SORTS, default="position")
    listing.add_argument("--desc", action="store_true")
    place = commands.add_parser("place", help="Read a place and paginated reviews")
    place.add_argument("place_id")
    place.add_argument("--offset", type=int, default=0)
    place.add_argument("--limit", type=int, default=70)
    config = commands.add_parser("config", help="Read/update project .env or test MongoDB")
    actions = config.add_subparsers(dest="action", required=True)
    actions.add_parser("show")
    setter = actions.add_parser("set")
    setter.add_argument("key", choices=DEFAULTS)
    setter.add_argument("value", nargs="?")
    actions.add_parser("test")
    commands.add_parser("gui", help="Launch the desktop application")
    return parser


def _json(data):
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    env_path = Path(__file__).resolve().with_name(".env")
    settings = None
    try:
        if args.command == "config" and args.action == "set":
            if args.key in SECRET_KEYS and args.value is not None:
                raise ValueError("Secret settings must be entered interactively, not as CLI arguments.")
            value = args.value
            if value is None:
                value = getpass.getpass(f"{args.key}: ") if args.key in SECRET_KEYS else input(f"{args.key}: ")
            save_settings({args.key: value}, env_path)
            print("設定已儲存。")
            if args.key in overridden_keys():
                print("作業系統環境變數優先於 .env。", file=sys.stderr)
            return 0
        if args.command == "config" and args.action == "show":
            values = file_values(env_path)
            for key in SECRET_KEYS:
                values[key] = "[已設定]" if values[key] else "[未設定]"
            _json({"settings": values, "environmentOverrides": overridden_keys()})
            return 0
        if args.command == "gui":
            from gmap_utils.gui.app import launch
            launch(env_path)
            return 0
        settings = load_settings(env_path)
        if args.command == "config":
            test_connection(settings)
            print("MongoDB 連線成功。")
            return 0
        if args.command in {"list", "place"}:
            if args.command == "list" and not args.list_id and (
                    args.filter != "all" or args.search or args.sort != "position" or args.desc):
                raise ValueError("篩選與排序須指定 -l <listId>。")
            with connect(settings) as db:
                if args.command == "place":
                    _json(place_details(db, args.place_id, offset=args.offset, limit=args.limit))
                elif args.list_id:
                    _json(filter_rows(list_places(db, args.list_id), status=args.filter,
                                      search=args.search, sort=args.sort, descending=args.desc))
                else:
                    _json(list_catalog(db))
            return 0
        overrides = {key: getattr(args, key) for key in
                     ("places_path", "headless", "max_reviews", "language", "rich_detail",
                      "auto_export", "database")
                     if getattr(args, key, None) is not None}
        settings = replace(settings, **overrides)
        if settings.max_reviews < 0 or not settings.language.strip():
            raise ValueError("Invalid enrichment settings.")
        request = TaskRequest(
            args.command, list_url=getattr(args, "list_url", None),
            snapshot=getattr(args, "snapshot", None), output=getattr(args, "output", None),
            list_id=getattr(args, "list_id", None),
            capture=getattr(args, "do_capture", None) is not False,
            enrich=getattr(args, "do_enrich", None) is not False,
        )
        # Pipeline reports remain machine readable on stdout; diagnostics go to stderr.
        def emit(message, done=None, total=None):
            print(message, file=sys.stderr, flush=True)
        result = run_task(request, settings, emit=emit)
        if result.capture_status:
            print(f"{result.capture_status}: {result.path}")
        if result.enrichment is not None:
            _json(result.enrichment)
        if result.export is not None:
            _json(result.export)
        return result.code
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(settings.redact(error) if settings else str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
