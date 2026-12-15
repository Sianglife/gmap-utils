"""Terminal interaction for the Google Maps membership importer."""

import json

from .list_import import MongoSource, Preview, run_import
from .mongodb_export import _connection
from .selenium_list_import import create_adapter


def _answer(prompt):
    try:
        return input(prompt)
    except EOFError:
        return None


def _display(message):
    if isinstance(message, Preview):
        diff = message.diff
        print(f"Target {message.list_id} {message.name} ({message.target_key}) "
              f"{message.published.source_url} — version {message.published.version}")
        print(f"Keep {diff.kept}, remove {len(diff.remove)}, add {len(diff.add)}")
        print("Full read-back: skipped" if message.skip_verify else "Full read-back: enabled")
        if not diff.kept and diff.remove and diff.add:
            print("Complete replacement: the list may be empty after removals.")
        for label, places in (("Remove", diff.remove), ("Add", diff.add)):
            for place in places:
                print(label, json.dumps(place.record(), ensure_ascii=False))
    elif isinstance(message, dict):
        print(json.dumps(message, ensure_ascii=False, indent=2))
    else:
        print(message)


def import_list(args):
    adapter = create_adapter()
    with _connection(None, None, None) as db:
        return run_import(
            args.list_id, MongoSource(db), adapter, record_dir=args.record_dir,
            skip_verify=args.skip_verify, emit=_display,
            start=lambda: _answer("Log in, then press Enter to preview or type anything to cancel: ") == "",
            confirm=lambda: _answer("Type apply to execute this preview: ") == "apply",
        )
