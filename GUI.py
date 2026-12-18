"""Launch the optional Qt desktop UI from the repository root."""

import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', help='Initial local data directory')
    args = parser.parse_args(argv)
    try:
        from gui.app import main as launch
    except ModuleNotFoundError as error:
        print(f"Missing dependency: {error.name}. Run: python -m pip install -e '.[gui]'", file=sys.stderr)
        return 1
    return launch(args.workspace)


if __name__ == '__main__':
    raise SystemExit(main())
