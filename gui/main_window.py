"""Local browsing and explicit task triggers; widgets only run on the Qt thread."""

import json
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QSettings, QThreadPool, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget,
    QTabWidget, QVBoxLayout, QWidget,
)
from gmap_utils.operation import DEFAULT_MAX_REVIEWS
from .loading import RepositoryLoad
from .models.table import DataTable
from .pages.jobs import CrawlPage, ExportPage, FileField, mask_secrets
from .repository import Repository
from .tasks import TaskController


class MainWindow(QMainWindow):
    def __init__(self, workspace=None, settings=None, controller=None):
        super().__init__()
        self.settings = settings or QSettings('GmapUtils', 'Desktop')
        self.setWindowTitle('Maps Workspace')
        self.resize(1180, 860)
        self.repo = Repository(Path(workspace or '.'), Path(workspace or '.') / 'places.json')
        self.extra_paths = list(self.settings.value('extra_paths', [], type=list)) if not workspace else []
        self.history = []
        self.route = ('home', None)
        self.pending_close = False
        self.generation = 0
        self.loads = {}
        self.controller = controller or TaskController(self)
        central = QWidget()
        outer = QVBoxLayout(central)
        self.setCentralWidget(central)
        header = QLabel('Maps Workspace')
        header.setObjectName('appTitle')
        outer.addWidget(header)
        outer.addWidget(QLabel('本地資料檢視 · 可控的爬取工作 · JSON → MongoDB'))
        sources = QFormLayout()
        outer.addLayout(sources)
        self.workspace = QLineEdit(str(Path(workspace or self.settings.value('workspace', str(Path.cwd()))).resolve()))
        self.places_file = FileField()
        self.places_file.edit.setPlaceholderText('留空：工作目錄 / places.json')
        self.lists_dir = QLineEdit(placeholderText='選擇清單 JSON 或輸入目錄；留空：資料工作目錄')
        self.recursive = QCheckBox('包含子目錄')
        self.recursive.setObjectName('recursive')
        if not workspace:
            self.places_file.edit.setText(self.settings.value('places', ''))
            self.lists_dir.setText(self.settings.value('lists_dir', ''))
            self.recursive.setChecked(self.settings.value('recursive', False, type=bool))
        choose = QPushButton('選擇目錄…')
        choose.clicked.connect(self.choose_workspace)
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.workspace)
        row.addWidget(choose)
        sources.addRow('資料工作目錄', line)
        sources.addRow('place.json', self.places_file)
        list_source = QWidget()
        list_row = QHBoxLayout(list_source)
        list_row.setContentsMargins(0, 0, 0, 0)
        list_row.addWidget(self.lists_dir)
        browse_list = QPushButton('選擇…')
        browse_list.clicked.connect(self.choose_list_file)
        list_row.addWidget(browse_list)
        sources.addRow('list.json', list_source)
        actions = QHBoxLayout()
        actions.addWidget(self.recursive)
        add = QPushButton('加入清單快照…')
        add.clicked.connect(self.add_snapshot)
        refresh = QPushButton('重新載入')
        refresh.clicked.connect(self.reload)
        actions.addWidget(add)
        actions.addWidget(refresh)
        actions.addStretch()
        outer.addLayout(actions)
        self.banner = QLabel('載入本地資料…')
        self.banner.setWordWrap(True)
        self.banner.setTextFormat(Qt.TextFormat.PlainText)
        outer.addWidget(self.banner)
        self.stack = QStackedWidget()
        self.tabs = QTabWidget()
        self.crawl = CrawlPage()
        self.export = ExportPage()
        self.places_table = DataTable(['地點', '地址', '評分', 'placeId', '詳情', '所屬清單數'])
        self.lists_table = DataTable(['清單', 'listId', '來源', '目前版本', '狀態', '項目數'])
        places_page = self.table_page(self.places_table, '開啟地點', lambda: self.open_place(self.places_table.selected()))
        lists_page = self.table_page(self.lists_table, '開啟清單', lambda: self.open_list(self.lists_table.selected()))
        for page, name in [(self.crawl, '爬取'), (places_page, '所有地點'), (lists_page, '所有清單'), (self.export, '匯出')]:
            page.setObjectName('tabPage')
            page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            panel = QScrollArea()
            panel.setWidgetResizable(True)
            panel.setWidget(page)
            self.tabs.addTab(panel, name)
        self.stack.addWidget(self.tabs)
        self.place_page = QScrollArea()
        self.place_page.setWidgetResizable(True)
        self.place_page.setWidget(self.build_place_page())
        self.list_page = QScrollArea()
        self.list_page.setWidgetResizable(True)
        self.list_page.setWidget(self.build_list_page())
        self.stack.addWidget(self.place_page)
        self.stack.addWidget(self.list_page)
        outer.addWidget(self.stack, 1)
        status_line = QHBoxLayout()
        self.status = QLabel('閒置')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.stop = QPushButton('安全停止')
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.controller.stop)
        status_line.addWidget(self.status, 1)
        status_line.addWidget(self.stop)
        outer.addLayout(status_line)
        self.log_toggle = QPushButton('▶ 展開 Log')
        self.log_toggle.setCheckable(True)
        self.log_toggle.toggled.connect(self.toggle_logs)
        outer.addWidget(self.log_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(1000)
        self.logs.setMaximumHeight(115)
        self.logs.setVisible(False)
        outer.addWidget(self.logs)
        self.places_table.activated.connect(self.open_place)
        self.lists_table.activated.connect(self.open_list)
        self.crawl.requested.connect(self.start_job)
        self.export.requested.connect(self.start_job)
        self.controller.busy_changed.connect(self.busy_changed)
        self.controller.event.connect(self.task_event)
        self.controller.completed.connect(self.task_finished)
        self.controller.log.connect(self.logs.appendPlainText)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(500)
        self.refresh_timer.timeout.connect(self.reload)
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(2000)
        self.watch_timer.timeout.connect(self.check_files)
        self.watch_timer.start()
        self._stamp = None
        for edit in [self.workspace, self.places_file.edit, self.lists_dir]:
            edit.textChanged.connect(self.source_changed)
        self.recursive.toggled.connect(self.source_changed)
        self.crawl.snapshot_file.edit.textChanged.connect(self.manual_snapshot_changed)
        self.export.file.edit.textChanged.connect(self.manual_snapshot_changed)
        geometry = self.settings.value('geometry')
        if geometry is not None:
            self.restoreGeometry(geometry)
        self.tabs.setCurrentIndex(self.settings.value('tab', 0, type=int))
        self.places_table.search.setText(self.settings.value('places_search', ''))
        self.lists_table.search.setText(self.settings.value('lists_search', ''))
        self.reload()

    def toggle_logs(self, expanded):
        self.logs.setVisible(expanded)
        self.log_toggle.setText('▼ 收起 Log' if expanded else '▶ 展開 Log')

    def table_page(self, table, label, callback):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel('雙擊列或選取後開啟，資料為唯讀。'))
        layout.addWidget(table)
        button = QPushButton(label)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return page

    def detail_base(self, title):
        page = QWidget()
        page.setObjectName('detailPage')
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(page)
        back = QPushButton('← 返回')
        back.clicked.connect(self.back)
        layout.addWidget(back)
        heading = QLabel(title)
        heading.setWordWrap(True)
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setObjectName('pageTitle')
        layout.addWidget(heading)
        return page, layout, heading

    def build_place_page(self):
        page, layout, self.place_heading = self.detail_base('地點詳情')
        self.place_info = QPlainTextEdit()
        self.place_info.setReadOnly(True)
        self.place_info.setMaximumHeight(140)
        layout.addWidget(self.place_info)
        line = QHBoxLayout()
        maps = QPushButton('在瀏覽器開啟 Maps')
        maps.clicked.connect(self.open_maps)
        more = QPushButton('到爬取頁手動設定重新取得')
        more.clicked.connect(self.go_crawl)
        line.addWidget(maps)
        line.addWidget(more)
        layout.addLayout(line)
        layout.addWidget(QLabel('目前所屬清單（最新完成版；歷史來源可由返回查看）'))
        self.memberships = DataTable(['清單', '原始位置', '版本'])
        self.memberships.activated.connect(lambda key: self.open_list(key[0], key[1]))
        layout.addWidget(self.memberships, 1)
        self.review_label = QLabel()
        self.review_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.review_label)
        self.reviews = QPlainTextEdit()
        self.reviews.setReadOnly(True)
        layout.addWidget(self.reviews, 2)
        self.more_reviews = QPushButton('載入更多本地評論')
        self.more_reviews.clicked.connect(self.load_more_reviews)
        layout.addWidget(self.more_reviews)
        self.raw_button = QPushButton('展開／收合原始地點 JSON')
        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setVisible(False)
        self.raw_button.clicked.connect(lambda: self.raw.setVisible(not self.raw.isVisible()))
        layout.addWidget(self.raw_button)
        layout.addWidget(self.raw)
        return page

    def build_list_page(self):
        page, layout, self.list_heading = self.detail_base('清單詳情')
        self.versions = QComboBox()
        self.versions.currentIndexChanged.connect(self.version_changed)
        layout.addWidget(self.versions)
        self.list_info = QLabel()
        self.list_info.setWordWrap(True)
        self.list_info.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.list_info)
        self.items = DataTable(['原始位置', '地點／URL', 'placeId', '備註'])
        self.items.activated.connect(self.open_item)
        layout.addWidget(self.items, 1)
        open_button = QPushButton('開啟選取地點')
        open_button.clicked.connect(lambda: self.open_item(self.items.selected()))
        layout.addWidget(open_button)
        self.issues = QPlainTextEdit()
        self.issues.setReadOnly(True)
        self.issues.setMaximumHeight(120)
        layout.addWidget(self.issues)
        return page

    def choose_workspace(self):
        path = QFileDialog.getExistingDirectory(self, '選擇資料工作目錄', self.workspace.text())
        if path:
            self.workspace.setText(path)
            self.places_file.edit.clear()
            self.lists_dir.clear()
            self.extra_paths = []
            self.reload()

    def choose_list_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, '選擇清單 JSON', str(self.options()['lists_dir']), 'JSON (*.json)')
        if path:
            self.lists_dir.setText(path)

    def add_snapshot(self):
        paths, _ = QFileDialog.getOpenFileNames(self, '加入本地快照', self.workspace.text(), 'JSON (*.json)')
        self.extra_paths = list(dict.fromkeys([*self.extra_paths, *paths]))
        self.reload()

    def options(self):
        root = Path(self.workspace.text()).expanduser().resolve()
        def path(text, default):
            p = Path(text).expanduser() if text.strip() else default
            return (root / p).resolve() if not p.is_absolute() else p.resolve()
        return {'workspace': root, 'places_path': path(self.places_file.edit.text(), root / 'places.json'),
                'lists_dir': path(self.lists_dir.text(), root), 'extra_paths': self.extra_paths,
                'recursive': self.recursive.isChecked()}

    def source_changed(self):
        self.generation += 1  # Discard in-flight loads immediately, before debounce.
        self.banner.setText('來源設定已變更，尚未刷新。')
        self.refresh_timer.start()

    def manual_snapshot_changed(self, text):
        if not text.strip():
            return
        path = (self.options()['workspace'] / Path(text).expanduser()).resolve()
        if path.is_file() and str(path) not in self.extra_paths:
            self.extra_paths.append(str(path))
            self.source_changed()

    def reload(self):
        self.generation += 1
        generation = self.generation
        options = self.options()
        task = RepositoryLoad(generation, {**options, 'previous': self.repo})
        self.loads[generation] = task
        task.signals.ready.connect(self.loaded)
        task.signals.failed.connect(self.load_failed)
        self.banner.setText('載入中；畫面暫保留上次資料。')
        QThreadPool.globalInstance().start(task)

    def loaded(self, generation, repo):
        self.loads.pop(generation, None)
        if generation != self.generation:
            return
        previous = self.repo
        old_place = previous.places.get(self.route[1]) if self.route[0] == 'place' else None
        for state in self.history:
            kind, key = state['route']
            if kind == 'place' and key not in repo.places and key in previous.places:
                old = previous.places[key]
                for url in old.get('urls', []):
                    new_key = repo.resolve({'googleMapsUrl': url, 'placeId': old.get('placeId')})
                    if new_key:
                        state['route'] = ('place', new_key)
                        break
        self.repo = repo
        if old_place and self.route[1] not in repo.places:
            for url in old_place.get('urls', []):
                resolved = repo.resolve({'googleMapsUrl': url, 'placeId': old_place.get('placeId')})
                if resolved:
                    self.route = ('place', resolved)
                    break
        self.places_table.set_rows([
            ([repo.title(key), (p.get('details') or {}).get('address'),
              (p.get('details') or {}).get('totalScore'), p.get('placeId'), '已取得' if p.get('details') else '尚無詳情',
              len({s.data['listId'] for s, _ in repo.memberships(key)})], key)
            for key, p in repo.places.items()])
        rows = []
        for list_id in repo.all_list_ids():
            current = repo.latest.get(list_id)
            versions = repo.versions(list_id)
            shown = current or (versions[0] if versions else None)
            rows.append(([shown.data.get('name') or list_id if shown else list_id, list_id,
                          shown.data.get('sourceUrl') if shown else None,
                          current.data.get('capturedAt') if current else '無可確定的完成版',
                          'completed' if current else '未完成／缺少快照',
                          len(current.data['items']) if current else '未知'], list_id))
        self.lists_table.set_rows(rows)
        self.crawl.update_repository(repo)
        self.export.update_repository(repo)
        errors = '\n'.join(repo.errors)
        self.banner.setText(f'{len(repo.places)} 個地點 · {len(rows)} 份清單' + (' · 資料有問題／尚未刷新：\n' + errors if errors else ' · 本地資料已載入'))
        self.render_route()
        self._stamp = self.file_stamp()

    def load_failed(self, generation, error):
        self.loads.pop(generation, None)
        if generation == self.generation:
            self.banner.setText('載入失敗，保留上次資料：' + error)

    def file_stamp(self):
        options = self.options()
        directory = options['lists_dir']
        paths = set(Path(p) for p in self.extra_paths) | {options['places_path']}
        if directory.is_dir():
            paths.update(directory.rglob('*.json') if options['recursive'] else directory.glob('*.json'))
        else:
            paths.add(directory)
        stamps = []
        for path in paths:
            try:
                info = path.stat()
                stamps.append((str(path), info.st_mtime_ns, info.st_size))
            except OSError:
                stamps.append((str(path), None, None))
        return (str(options['workspace']), str(directory), options['recursive'], tuple(sorted(stamps)))

    def check_files(self):
        try:
            stamp = self.file_stamp()
            if stamp != self._stamp:
                self._stamp = stamp
                self.refresh_timer.start()
        except OSError:
            pass

    def route_state(self):
        return {'route': self.route, 'tab': self.tabs.currentIndex(),
                'places': self.places_table.state(), 'lists': self.lists_table.state(),
                'items': self.items.state(), 'members': self.memberships.state(),
                'review_count': getattr(self, 'review_count', DEFAULT_MAX_REVIEWS),
                'detail_scroll': (self.place_page.verticalScrollBar().value(), self.list_page.verticalScrollBar().value()),
                'review_scroll': self.reviews.verticalScrollBar().value()}

    def navigate(self, route):
        self.history.append(self.route_state())
        self.route = route
        self.review_count = DEFAULT_MAX_REVIEWS
        self.render_route()

    def open_place(self, key):
        if key in self.repo.places:
            self.navigate(('place', key))

    def open_list(self, list_id, path=None):
        if list_id:
            self.navigate(('list', (list_id, path)))

    def back(self):
        if not self.history:
            self.route = ('home', None)
            self.render_route()
            return
        state = self.history.pop()
        self.route = state['route']
        self.tabs.setCurrentIndex(state['tab'])
        self.review_count = state['review_count']
        self.render_route()
        for table, name in [(self.places_table, 'places'), (self.lists_table, 'lists'),
                            (self.items, 'items'), (self.memberships, 'members')]:
            table.restore(state[name])
        self.reviews.verticalScrollBar().setValue(state['review_scroll'])
        self.place_page.verticalScrollBar().setValue(state['detail_scroll'][0])
        self.list_page.verticalScrollBar().setValue(state['detail_scroll'][1])

    def render_route(self):
        kind, key = self.route
        if kind == 'place' and key in self.repo.places:
            self.stack.setCurrentWidget(self.place_page)
            place = self.repo.places[key]
            details = place.get('details') or {}
            def known(name):
                value = details.get(name)
                return '未知' if value is None else value
            self.place_heading.setText(self.repo.title(key))
            self.place_info.setPlainText('\n'.join([
                f"地址：{known('address')}  電話：{known('phone')}",
                f"評分：{known('totalScore')}  Google 評論總數：{known('reviewsCount')}",
                f"永久歇業：{known('permanentlyClosed')}  暫停營業：{known('temporarilyClosed')}",
                '營業時間：' + json.dumps(known('openingHours'), ensure_ascii=False),
                'URL：' + '\n'.join(place.get('urls', [])),
            ]))
            self.memberships.set_rows([([s.data.get('name') or s.data['listId'], position, s.data.get('capturedAt')],
                                        (s.data['listId'], str(s.path))) for s, position in self.repo.memberships(key)])
            self.raw.setPlainText(json.dumps(place, ensure_ascii=False, indent=2))
            self.render_reviews()
        elif kind == 'list':
            self.stack.setCurrentWidget(self.list_page)
            list_id, path = key
            versions = self.repo.versions(list_id)
            current = self.repo.latest.get(list_id)
            selected = path or (str(current.path) if current else str(versions[0].path) if versions else None)
            self.versions.blockSignals(True)
            self.versions.clear()
            for snapshot in versions:
                self.versions.addItem(snapshot.label, str(snapshot.path))
            self.versions.setCurrentIndex(self.versions.findData(selected))
            self.versions.blockSignals(False)
            snapshot = self.repo.snapshots.get(selected)
            self.list_heading.setText(snapshot.data.get('name') or list_id if snapshot else list_id)
            if not snapshot:
                self.list_info.setText('此 listId 尚無可讀本地快照。')
                self.items.set_rows([])
                self.issues.clear()
                return
            self.route = ('list', (list_id, selected))
            data = snapshot.data
            self.list_info.setText(f"{data.get('sourceUrl', '未知來源')}\n{snapshot.label}\n來源檔案：{snapshot.path}")
            self.items.set_rows([([item.get('position', '未知'), self.repo.title(resolved) if resolved else item.get('googleMapsUrl', '未解析'),
                                   item.get('placeId'), item.get('note')], index)
                                 for index, item in enumerate(data['items'])
                                 for resolved in [self.repo.resolve(item)]])
            self.issues.setPlainText(json.dumps({'issues': data.get('issues', []), 'warnings': data.get('warnings', [])}, ensure_ascii=False, indent=2))
        else:
            self.stack.setCurrentWidget(self.tabs)

    def version_changed(self):
        if self.route[0] == 'list':
            self.route = ('list', (self.route[1][0], self.versions.currentData()))
            self.render_route()

    def open_item(self, index):
        if index is None or self.route[0] != 'list':
            return
        snapshot = self.repo.snapshots.get(self.route[1][1])
        if not snapshot or not isinstance(index, int) or not 0 <= index < len(snapshot.data['items']):
            return
        item = snapshot.data['items'][index]
        key = self.repo.resolve(item)
        if key:
            self.open_place(key)
        else:
            QMessageBox.information(self, '尚無本地詳情', f"無法解析此地點，不會自動補爬。\n{item.get('googleMapsUrl', '')}")

    def render_reviews(self):
        key = self.route[1]
        try:
            entries = self.repo.reviews(key)
        except (ValueError, TypeError) as error:
            self.review_label.setText('評論格式無法解析，原始 JSON 仍可展開查看。')
            self.reviews.setPlainText(str(error))
            self.more_reviews.setEnabled(False)
            return
        count = min(getattr(self, 'review_count', DEFAULT_MAX_REVIEWS), len(entries))
        self.review_label.setText(f'已載入 {count} / {len(entries)} 則本地評論；Google 總數不等於已下載數。')
        text = []
        ids = Counter(e['data'].get('reviewId') for e in entries if isinstance(e['data'].get('reviewId'), str))
        for entry in entries[:count]:
            raw = entry['data']
            review_id = raw.get('reviewId')
            conflict = ' · 同 ID 有未決版本衝突' if isinstance(review_id, str) and ids[review_id] > 1 else ''
            rating = raw.get('stars') if raw.get('stars') is not None else raw.get('rating')
            text.append(f"{rating if rating is not None else '未知'} ★ · 發布：{raw.get('publishedAtDate') or '未知'}\n"
                        f"抓取：{entry.get('fetchedAt') or '未知'} · ID：{raw.get('reviewId') or '缺少 ID，未猜測去重'}\n"
                        f"來源：{entry.get('sourceUrl') or '未知'}{conflict}\n"
                        f"{raw.get('text') or raw.get('textTranslated') or '無文字'}")
        self.reviews.setPlainText('\n\n────────────────\n\n'.join(text) or '本地尚無評論；可到爬取頁手動取得。')
        self.more_reviews.setEnabled(count < len(entries))
        self.more_reviews.setText('載入更多本地評論' if count < len(entries) else '本地已全部載入；更多 Apify 資料須手動爬取')

    def load_more_reviews(self):
        if self.route[0] == 'place':
            self.review_count = getattr(self, 'review_count', DEFAULT_MAX_REVIEWS) + DEFAULT_MAX_REVIEWS
            position = self.reviews.verticalScrollBar().value()
            self.render_reviews()
            self.reviews.verticalScrollBar().setValue(position)

    def open_maps(self):
        if self.route[0] != 'place':
            return
        urls = self.repo.places.get(self.route[1], {}).get('urls', [])
        if urls and QUrl(urls[0]).scheme() in {'http', 'https'}:
            QDesktopServices.openUrl(QUrl(urls[0]))

    def go_crawl(self):
        self.navigate(('home', None))
        self.tabs.setCurrentIndex(0)
        self.status.setText('請手動選擇完成快照、評論上限及 richDetail；瀏覽不會啟動爬取。')

    def start_job(self, job):
        options = self.options()
        try:
            self.controller.start({**job, 'workspace': str(options['workspace']), 'places': str(options['places_path'])})
            self.status.setText('工作啟動中…')
        except (ValueError, OSError, TypeError) as error:
            QMessageBox.warning(self, '無法開始', str(error))

    def busy_changed(self, busy):
        self.crawl.start.setEnabled(not busy)
        self.export.start.setEnabled(not busy)
        self.stop.setEnabled(busy)
        if not busy and self.pending_close:
            self.close()

    def include_artifact(self, path):
        path = str(Path(path).resolve())
        # Capture retires its partial file after publishing the completed file.
        # Do not keep that expected removal as a permanently stale source.
        retired = str(Path(path).with_suffix('.partial.json'))
        if not path.endswith('.partial.json') and Path(path).is_file() and not Path(retired).exists():
            self.extra_paths = [p for p in self.extra_paths if str(Path(p).resolve()) != retired]
        self.extra_paths = list(dict.fromkeys([*self.extra_paths, path]))

    def task_event(self, event):
        if event.get('path'):
            self.include_artifact(event['path'])
        message = str(event.get('message') or '')
        if message:
            self.logs.appendPlainText(mask_secrets(message))
        if not self.controller.stopping:
            activity = message.partition('\n')[0] if message else f"{event.get('stage', '')} · {event.get('status', '')}"
            self.status.setText(mask_secrets(f"{activity} · "
                                           f"已處理 {event.get('processed', '—')} / {event.get('expected') if event.get('expected') is not None else '未知'}"))
        else:
            self.status.setText('安全停止中；等待目前請求返回、保存及清理…')
        self.refresh_timer.start()

    def task_finished(self, result):
        if result.get('path'):
            self.include_artifact(result['path'])
        self.status.setText('工作結果：' + str(result.get('status')) + (' · 即將安全關閉' if self.pending_close else ''))
        self.logs.appendPlainText(mask_secrets(json.dumps(result, ensure_ascii=False, indent=2, default=str)))
        self.reload()

    def closeEvent(self, event):
        if self.controller.busy:
            event.ignore()
            if self.pending_close:
                return
            box = QMessageBox(self)
            box.setWindowTitle('工作尚未結束')
            box.setText('是否安全停止後關閉？目前請求可能需要先返回，成果會先保存。')
            safe = box.addButton('安全停止後關閉', QMessageBox.ButtonRole.AcceptRole)
            keep = box.addButton('取消關閉，繼續執行', QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(safe)
            box.setEscapeButton(keep)
            box.exec()
            if box.clickedButton() == safe:
                self.pending_close = True
                self.controller.stop()
            return
        self.settings.setValue('workspace', self.workspace.text())
        self.settings.setValue('places', self.places_file.edit.text())
        self.settings.setValue('lists_dir', self.lists_dir.text())
        self.settings.setValue('recursive', self.recursive.isChecked())
        self.settings.setValue('extra_paths', self.extra_paths)
        self.settings.setValue('geometry', self.saveGeometry())
        self.settings.setValue('tab', self.tabs.currentIndex())
        self.settings.setValue('places_search', self.places_table.search.text())
        self.settings.setValue('lists_search', self.lists_table.search.text())
        event.accept()
