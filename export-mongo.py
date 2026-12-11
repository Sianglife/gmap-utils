"""Run the standalone MongoDB exporter without invoking either crawler."""

from gmap_utils.mongo_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
