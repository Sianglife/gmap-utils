from PySide6.QtCore import Qt, QSortFilterProxyModel, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QLineEdit, QTableView, QVBoxLayout, QWidget


class DataTable(QWidget):
    activated = Signal(object)

    def __init__(self, headers, parent=None):
        super().__init__(parent)
        self.search = QLineEdit(placeholderText='搜尋本地資料…')
        self.search.setClearButtonEnabled(True)
        self.model = QStandardItemModel(0, len(headers), self)
        self.model.setHorizontalHeaderLabels(headers)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterKeyColumn(-1)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.view = QTableView()
        self.view.setMinimumHeight(320)
        self.view.setModel(self.proxy)
        self.view.setSortingEnabled(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.view.verticalHeader().hide()
        self.view.doubleClicked.connect(lambda index: self.activated.emit(index.data(Qt.ItemDataRole.UserRole)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.search)
        layout.addWidget(self.view)

    def set_rows(self, rows):
        selected = self.selected()
        self.model.removeRows(0, self.model.rowCount())
        for values, key in rows:
            items = []
            for value in values:
                item = QStandardItem(str(value) if value is not None else '未知')
                item.setData(key, Qt.ItemDataRole.UserRole)
                items.append(item)
            self.model.appendRow(items)
        if selected is not None:
            for row in range(self.proxy.rowCount()):
                if self.proxy.index(row, 0).data(Qt.ItemDataRole.UserRole) == selected:
                    self.view.selectRow(row)
                    break

    def selected(self):
        index = self.view.currentIndex()
        return index.data(Qt.ItemDataRole.UserRole) if index.isValid() else None

    def state(self):
        return (self.search.text(), self.selected(), self.view.verticalScrollBar().value())

    def restore(self, state):
        self.search.setText(state[0])
        for row in range(self.proxy.rowCount()):
            if self.proxy.index(row, 0).data(Qt.ItemDataRole.UserRole) == state[1]:
                self.view.selectRow(row)
                break
        self.view.verticalScrollBar().setValue(state[2])
