"""One cooperative job. stdout is JSON events; stderr is ordinary logs."""

import contextlib
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread

from dotenv import load_dotenv
from gmap_utils.operation import OperationCancelled, check_cancelled, operation_control
from gmap_utils.personal_list_crawler import capture_list, enrich_snapshot
from gmap_utils.place_store import read_json
from .protocol import validate_job


def run_job(raw, emit, stop):
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', encoding='utf-8-sig', override=False)
    job = validate_job(raw)
    if job.get('stop_on_start'):
        stop.set()
    previous_dir = Path.cwd()
    try:
        os.chdir(job['workspace'])
        with operation_control(stop.is_set, lambda data: emit({'type': 'progress', **data})):
            check_cancelled()
            mode = job['mode']
            common = {'places_path': Path(job['places'])}
            if mode in {'export', 'full_dump_place'}:
                from gmap_utils.mongodb_export import export_snapshot, full_dump_place
                emit({'type': 'progress', 'stage': 'export', 'status': 'connecting'})
                options = {**common, 'database': job.get('database') or None}
                result = (export_snapshot(Path(job['snapshot']), **options) if mode == 'export'
                          else full_dump_place(options.pop('places_path'), **options))
                return {'status': result['status'], 'report': result}
            path = Path(job['snapshot']) if mode == 'enrich' else None
            if mode in {'capture', 'all'}:
                path = capture_list(job['list_url'], output=Path(job['output']) if job.get('output') else None,
                                    list_id=job.get('list_id') or None, headless=False,
                                    resume=job.get('resume', False), **common)
                emit({'type': 'artifact', 'path': str(path)})
                snapshot = read_json(path)
                if snapshot.get('status') == 'interrupted':
                    return {'status': 'stopped', 'path': str(path)}
                if not snapshot.get('completed'):
                    return {'status': 'partial', 'path': str(path), 'report': {
                        k: v for k, v in snapshot.items() if k not in {'items', 'issues', 'warnings'}
                    }}
                if mode == 'capture':
                    return {'status': 'completed', 'path': str(path)}
            check_cancelled()
            report = enrich_snapshot(path, max_reviews=job['max_reviews'], language=job.get('language', 'en'),
                                     richDetail=bool(job.get('richDetail')), **common)
            return {'status': 'partial' if report['failed'] else 'completed', 'path': str(path), 'report': report}
    finally:
        os.chdir(previous_dir)


def main():
    wire = sys.stdout
    def emit(event):
        wire.write(json.dumps(event, ensure_ascii=False, default=str) + '\n')
        wire.flush()
    stop = Event()
    try:
        first = json.loads(sys.stdin.readline())
        def controls():
            for line in sys.stdin:
                try:
                    if json.loads(line).get('type') == 'stop':
                        stop.set()
                except (ValueError, AttributeError):
                    stop.set()
            stop.set()  # Losing the parent is a stop request, not permission to continue.
        Thread(target=controls, daemon=True).start()
        with contextlib.redirect_stdout(sys.stderr):
            result = run_job(first, emit, stop)
        emit({'type': 'result', **result})
        return 0 if result['status'] == 'completed' else 130 if result['status'] == 'stopped' else 1
    except KeyboardInterrupt as error:
        emit({'type': 'result', 'status': 'stopped', 'report': getattr(error, 'result', None)})
        return 130
    except Exception as error:
        emit({'type': 'result', 'status': 'failed', 'error': str(error)})
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
