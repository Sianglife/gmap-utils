"""Validated worker requests and structured messages, independent of Qt."""

from pathlib import Path
from gmap_utils.operation import DEFAULT_MAX_REVIEWS
from gmap_utils.personal_list_crawler import capture_paths, load_capture_checkpoint

MODES = {'capture', 'enrich', 'all', 'export', 'full_dump_place'}


def validate_job(raw):
    if not isinstance(raw, dict) or raw.get('mode') not in MODES:
        raise ValueError('未知工作模式')
    job = dict(raw)
    workspace = Path(job.get('workspace', '.')).expanduser().resolve()
    if not workspace.is_dir():
        raise ValueError('資料工作目錄不存在')
    job['workspace'] = str(workspace)
    for name in ['places', 'snapshot', 'output']:
        value = job.get(name)
        if not value:
            continue
        path = Path(value).expanduser()
        job[name] = str((workspace / path).resolve() if not path.is_absolute() else path.resolve())
    job['places'] = job.get('places') or str(workspace / 'places.json')
    if type(job.get('resume', False)) is not bool:
        raise ValueError('續跑選項須為布林值')
    if job.get('resume') and (job['mode'] not in {'capture', 'all'} or not job.get('output')):
        raise ValueError('續跑須指定原本的輸出檔案，並使用擷取清單模式')
    if job['mode'] in {'capture', 'all'} and not str(job.get('list_url', '')).startswith(('https://', 'http://')):
        raise ValueError('請輸入公開清單 URL')
    if job['mode'] in {'capture', 'all'} and job.get('output'):
        output, partial = capture_paths(Path(job['output']), resume=job.get('resume', False))
        job['output'] = str(output)
        if str(output) == job['places'] or str(partial) == job['places']:
            raise ValueError('快照與 places.json 必須使用不同路徑')
        if job.get('resume'):
            load_capture_checkpoint(output, list_url=job['list_url'], list_id=job.get('list_id') or None)
        elif output.exists() or partial.exists():
            raise ValueError('輸出或 partial 已存在；請勾選續跑，或選擇新檔名')
    if job['mode'] in {'enrich', 'export'} and not Path(job.get('snapshot') or '').is_file():
        raise ValueError('請選擇存在的完成快照')
    if job['mode'] in {'enrich', 'export'}:
        from gmap_utils.place_store import read_json
        snapshot = read_json(Path(job['snapshot']))
        if not isinstance(snapshot, dict) or snapshot.get('status') != 'completed' or snapshot.get('completed') is not True:
            raise ValueError('此工作需要完成快照，不能使用 partial 檔案')
    if job['mode'] in {'export', 'full_dump_place'}:
        import os
        if not Path(job['places']).is_file():
            raise ValueError('請選擇存在的 places.json')
        if not str(job.get('database') or os.environ.get('MONGODB_DATABASE', '')).strip():
            raise ValueError('請明確指定目標 database')
        if not os.environ.get('MONGODB_URI', '').startswith(('mongodb://', 'mongodb+srv://')):
            raise ValueError('請於專案 .env／環境設定有效的 MONGODB_URI')
    limit = job.get('max_reviews', DEFAULT_MAX_REVIEWS)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError('評論爬取上限須為非負整數')
    job['max_reviews'] = limit
    if not str(job.get('language', 'en')).strip():
        raise ValueError('語言不可空白')
    if job.get('uri') or job.get('token') or job.get('exportMongo'):
        raise ValueError('敏感憑證與自動 exportMongo 不可放入工作設定')
    return job
