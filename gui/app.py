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
QLabel { color: #000000; }
QLabel#appTitle { color: #153b42; font-size: 25px; font-weight: 700; margin: 8px 0; }
QLabel#pageTitle { color: #153b42; font-size: 20px; font-weight: 600; margin: 8px 0; }
QLineEdit, QComboBox, QSpinBox { padding: 6px; border: 1px solid #cbd4d9; border-radius: 4px; background: white; }
QPushButton { padding: 7px 13px; border: 1px solid #b7c6cc; border-radius: 4px; background: #ffffff; }
QPushButton:hover { background: #e4efed; }
QPushButton#primary { color: white; background: #17685e; border: none; font-weight: 600; }
QPushButton:disabled { color: #899397; background: #e4e8e9; }
QTabWidget::pane { border: 1px solid #d3dbdf; background: white; }
QTabBar::tab { padding: 9px 22px; }
QTabBar::tab:selected { color: #17685e; font-weight: 700; border-bottom: 3px solid #17685e; }
QTableView, QPlainTextEdit { background: white; border: 1px solid #d3dbdf; selection-background-color: #c9e5df; selection-color: #153b42; }
QHeaderView::section { background: #eaf0f1; padding: 7px; border: none; font-weight: 600; }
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
