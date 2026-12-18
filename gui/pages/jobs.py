import os
from pathlib import Path
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from gmap_utils.operation import DEFAULT_MAX_REVIEWS
from gmap_utils.review_data import review_entries, accumulate


def mask_secrets(text):
    text = re.sub(r'(mongodb(?:\+srv)?://)[^\s]+', r'\1[連線已遮蔽]', str(text))
    for name in ['MONGODB_URI', 'APIFY_TOKEN']:
        value = os.environ.get(name)
        if value:
            text = text.replace(value, '[已遮蔽]')
    return text


class FileField(QWidget):
    def __init__(self, save=False):
        super().__init__()
        self.save = save
        self.edit = QLineEdit()
        button = QPushButton('選擇…')
        def choose():
            callback = QFileDialog.getSaveFileName if self.save else QFileDialog.getOpenFileName
            path, _ = callback(self, '選擇 JSON', self.edit.text(), 'JSON (*.json)')
            if path:
                self.edit.setText(path)
        button.clicked.connect(choose)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit)
        layout.addWidget(button)


class CrawlPage(QWidget):
    requested = Signal(dict)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        title = QLabel('爬取工作')
        title.setObjectName('pageTitle')
        layout.addWidget(title)
        layout.addWidget(QLabel('執行中仍可瀏覽；同一時間只能爬取或匯出一項工作。'))
        form = QFormLayout()
        layout.addLayout(form)
        self.mode = QComboBox()
        for text, value in [('擷取清單 → JSON', 'capture'), ('補齊詳情／評論', 'enrich'), ('擷取後補齊', 'all')]:
            self.mode.addItem(text, value)
        self.url = QLineEdit(placeholderText='公開 Google Maps 清單 URL')
        self.snapshot = QComboBox()
        self.snapshot_file = FileField()
        self.output = FileField(save=True)
        self.output.edit.setPlaceholderText('留空：於資料工作目錄建立新檔，不覆蓋既有檔案')
        self.resume = QCheckBox('續跑既有 partial（清單須未增刪或排序）')
        self.resume.toggled.connect(self.update_resume)
        self.list_id = QComboBox()
        self.list_id.setEditable(True)
        self.limit = QSpinBox()
        self.limit.setRange(0, 2_147_483_647)
        self.limit.setValue(DEFAULT_MAX_REVIEWS)
        self.language = QComboBox()
        self.language.setEditable(True)
        self.language.addItems(['en', 'zh-tw'])
        self.rich = QCheckBox('重新取得已有詳情（可能新增 Apify 費用）')
        self.rows = [('模式', self.mode), ('清單 URL', self.url), ('已載入完成快照', self.snapshot),
                     ('或指定快照檔', self.snapshot_file), ('輸出檔案', self.output),
                     ('續跑', self.resume),
                     ('既有 listId（空白為新清單）', self.list_id),
                     ('每地點爬取評論上限（0 不抓新評論）', self.limit), ('語言', self.language), ('快取', self.rich)]
        for label, widget in self.rows:
            form.addRow(label, widget)
        self.field_labels = {widget: form.labelForField(widget) for _, widget in self.rows}
        self.start = QPushButton('開始爬取')
        self.start.setObjectName('primary')
        self.start.clicked.connect(self.submit)
        layout.addWidget(self.start)
        layout.addStretch()
        self.mode.currentIndexChanged.connect(self.update_mode)
        self.update_mode()

    def update_mode(self):
        mode = self.mode.currentData()
        for widget in [self.url, self.output, self.list_id, self.resume]:
            widget.setEnabled(mode != 'enrich')
        for widget in [self.snapshot, self.snapshot_file]:
            widget.setEnabled(mode == 'enrich')
        for widget in [self.limit, self.language, self.rich]:
            widget.setEnabled(mode != 'capture')
        for _, widget in self.rows:
            self.field_labels[widget].setEnabled(widget.isEnabled())

    def update_resume(self, checked):
        self.output.save = not checked
        self.output.edit.setPlaceholderText('選擇原本的 .json 或 .partial.json 檔案' if checked else
                                            '留空：於資料工作目錄建立新檔，不覆蓋既有檔案')

    def update_repository(self, repo):
        path = self.snapshot.currentData()
        self.snapshot.clear()
        for s in sorted(repo.snapshots.values(), key=lambda s: str(s.path)):
            if s.complete:
                self.snapshot.addItem(f"{s.data.get('name') or s.data['listId']} · {s.label}", str(s.path))
        if path:
            self.snapshot.setCurrentIndex(self.snapshot.findData(path))
        text = self.list_id.currentText()
        self.list_id.clear()
        self.list_id.addItem('')
        self.list_id.addItems(repo.list_ids)
        self.list_id.setCurrentText(text)

    def submit(self):
        mode = self.mode.currentData()
        job = {'mode': mode}
        if mode in {'enrich', 'all'}:
            job.update(max_reviews=self.limit.value(), language=self.language.currentText().strip(),
                       richDetail=self.rich.isChecked())
        if mode == 'enrich':
            job['snapshot'] = self.snapshot_file.edit.text().strip() or self.snapshot.currentData()
        else:
            job.update(list_url=self.url.text().strip(), output=self.output.edit.text().strip(),
                       list_id=self.list_id.currentText().strip(), resume=self.resume.isChecked())
        self.requested.emit(job)


class ExportPage(QWidget):
    requested = Signal(dict)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        title = QLabel('JSON → MongoDB')
        title.setObjectName('pageTitle')
        layout.addWidget(title)
        layout.addWidget(QLabel('只匯出既有本地資料，不觸發爬取；DB 更新與保留規則沿用既有 exporter。'))
        form = QFormLayout()
        layout.addLayout(form)
        self.scope = QComboBox()
        self.scope.addItem('單一完成清單 + 關聯地點／評論', 'export')
        self.scope.addItem('全部地點／評論（不修改任何清單）', 'full_dump_place')
        self.snapshot = QComboBox()
        self.file = FileField()
        self.snapshot_info = QLabel()
        self.snapshot_info.setWordWrap(True)
        self.snapshot_info.setTextFormat(Qt.TextFormat.PlainText)
        self.source = QLabel()
        self.source.setWordWrap(True)
        uri = os.environ.get('MONGODB_URI', '')
        server = uri.split('://', 1)[-1].split('/', 1)[0].rsplit('@', 1)[-1].split('?', 1)[0]
        self.target = QLabel(('MongoDB server: ' + server) if uri.startswith(('mongodb://', 'mongodb+srv://')) else '未設定有效 MONGODB_URI，請於專案 .env 設定')
        self.database = QLineEdit(os.environ.get('MONGODB_DATABASE', ''))
        self.database.setPlaceholderText('必須明確指定 database')
        self.preview = QLabel('先載入來源資料。')
        self.preview.setWordWrap(True)
        form.addRow('範圍', self.scope)
        form.addRow('完成快照', self.snapshot)
        form.addRow('或指定快照檔', self.file)
        form.addRow('清單來源', self.snapshot_info)
        form.addRow('來源 places.json', self.source)
        form.addRow('MongoDB（由 .env／環境設定）', self.target)
        form.addRow('Database', self.database)
        form.addRow('本地候選摘要', self.preview)
        self.start = QPushButton('開始匯出至 MongoDB')
        self.start.setObjectName('primary')
        self.start.clicked.connect(self.submit)
        layout.addWidget(self.start)
        layout.addStretch()
        self.repo = None
        self.scope.currentIndexChanged.connect(self.update_preview)
        self.snapshot.currentIndexChanged.connect(self.update_preview)
        self.file.edit.textChanged.connect(self.update_preview)

    def update_repository(self, repo):
        self.repo = repo
        selected = self.snapshot.currentData()
        self.snapshot.clear()
        for snapshot in repo.snapshots.values():
            if snapshot.complete:
                self.snapshot.addItem(f"{snapshot.data.get('name') or snapshot.data['listId']} · {snapshot.label}", str(snapshot.path))
        if selected:
            self.snapshot.setCurrentIndex(self.snapshot.findData(selected))
        self.source.setText(str(repo.places_path))
        self.update_preview()

    def update_preview(self):
        single = self.scope.currentData() == 'export'
        self.snapshot.setEnabled(single)
        self.file.setEnabled(single)
        if not self.repo:
            return
        self.snapshot_info.setText('不匯出或修改清單。' if not single else '請選擇已載入的完成快照。')
        places = list(self.repo.places)
        if single:
            path = self.file.edit.text().strip() or self.snapshot.currentData()
            snapshot = self.repo.snapshots.get(str((self.repo.workspace / Path(path).expanduser()).resolve())) if path else None
            if snapshot is None:
                self.preview.setText('指定快照將於開始前驗證；未載入的來源無法預先計數。')
                return
            self.snapshot_info.setText(f"{snapshot.data.get('name') or '未命名'} · listId: {snapshot.data['listId']}\n"
                                       f"{snapshot.label}\n{snapshot.path}")
            places = list({self.repo.resolve(item) for item in snapshot.data['items']} - {None})
            if any(self.repo.resolve(item) is None for item in snapshot.data['items']):
                self.preview.setText('快照包含尚未解析的地點；匯出前須修正來源。')
                return
        try:
            count = sum(len(accumulate(review_entries(self.repo.places[key]))) for key in places)
            self.preview.setText(f"{'1 份清單' if single else '0 份清單'} · {len(places)} 個候選地點 · {count} 則本地候選評論（不是 DB 實際新增數）")
        except (ValueError, TypeError):
            self.preview.setText('來源評論有格式問題，請檢查 JSON；不會補爬或截斷。')

    def submit(self):
        job = {'mode': self.scope.currentData(), 'database': self.database.text().strip()}
        if job['mode'] == 'export':
            job['snapshot'] = self.file.edit.text().strip() or self.snapshot.currentData()
        self.requested.emit(job)
