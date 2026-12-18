"""Desktop startup. Qt remains an optional dependency of the CLI project."""

from pathlib import Path
import sys
from .qt_runtime import prepare_qt_runtime

prepare_qt_runtime()

from dotenv import load_dotenv
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication
from .main_window import MainWindow

STYLE = '''
QMainWindow { background: #f4f6f8; }
QMessageBox, QMessageBox QDialogButtonBox { color: #000000; background: #f4f6f8; }
QLabel, QCheckBox { color: #000000; }
QLabel:disabled, QCheckBox:disabled { color: #899397; }
QLabel#appTitle { color: #153b42; font-size: 25px; font-weight: 700; margin: 8px 0; }
QLabel#pageTitle { color: #153b42; font-size: 20px; font-weight: 600; margin: 8px 0; }
QLineEdit, QComboBox, QSpinBox { color: #000000; selection-color: #000000; selection-background-color: #c9e5df; padding: 6px; border: 1px solid #cbd4d9; border-radius: 4px; background: white; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: #899397; background: #e4e8e9; border-color: #d3dbdf; }
QComboBox { combobox-popup: 0; }
QComboBox QAbstractItemView { color: #000000; background: #ffffff; selection-color: #000000; selection-background-color: #e4efed; }
QPushButton { color: #000000; padding: 7px 13px; border: 1px solid #b7c6cc; border-radius: 4px; background: #ffffff; }
QPushButton:hover { background: #e4efed; }
QPushButton#primary { color: white; background: #17685e; border: none; font-weight: 600; }
QPushButton:disabled { color: #899397; background: #e4e8e9; }
QTabWidget::pane { border: 1px solid #d3dbdf; background: #f4f6f8; }
QScrollArea, QScrollArea > QWidget, QWidget#tabPage, QWidget#detailPage { background: #f4f6f8; }
QTabBar::tab { color: #17685e; padding: 9px 22px; background: #f4f6f8; }
QTabBar::tab:selected { color: #17685e; font-weight: 700; border-bottom: 3px solid #17685e; }
QTableView, QPlainTextEdit { background: white; border: 1px solid #d3dbdf; selection-background-color: #c9e5df; selection-color: #153b42; }
QTableView, QPlainTextEdit { color: #000000; selection-color: #000000; }
QHeaderView::section { color: #000000; background: #bdd7ce; padding: 7px; border: none; font-weight: 600; }
'''


def main(workspace=None):
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', encoding='utf-8-sig', override=False)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle('Fusion')
    app.setFont(QFont('Noto Sans CJK TC', 10))
    app.setStyleSheet(STYLE)
    window = MainWindow(workspace=workspace)
    window.show()
    return app.exec()
