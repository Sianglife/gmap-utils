"""Create local fixtures for MongoDB export testing; never calls external APIs."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='A new fixture directory (must not exist)')
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=False)
    urls = [f'https://www.google.com/maps/place/export-fixture-{letter}' for letter in 'abc']
    places = {
        url: {'urls': [url], 'placeId': None, 'details': {
            'title': f'Export fixture {i}', 'scrapedAt': '2026-12-04T00:00:00Z',
            'reviewsCount': 1000, 'reviews': [
                {'reviewId': f'fixture-review-{i}', 'text': 'Synthetic test data',
                 'publishedAtDate': '2025-01-01T00:00:00Z'},
            ],
        }} for i, url in enumerate(urls)
    }
    snapshot = {
        'listId': 'export-fixture-list', 'name': 'Synthetic export test',
        'sourceUrl': 'https://example.invalid/list', 'capturedAt': '2026-12-04T00:00:00Z',
        'status': 'completed', 'completed': True,
        'items': [{'position': i, 'googleMapsUrl': url, 'placeId': None, 'note': None}
                  for i, url in enumerate([urls[0], urls[1], urls[0]], 1)],
    }
    for name, data in [('places.json', {'listIds': [snapshot['listId']], 'places': places}),
                       ('list.json', snapshot)]:
        (args.directory / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Created {args.directory}/list.json and places.json; no DB or crawler calls made.')


if __name__ == '__main__':
    main()
