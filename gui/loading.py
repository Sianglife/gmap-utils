from PySide6.QtCore import QObject, QRunnable, Signal
from .repository import load_repository


class LoadSignals(QObject):
    ready = Signal(int, object)
    failed = Signal(int, str)


class RepositoryLoad(QRunnable):
    def __init__(self, generation, options):
        super().__init__()
        self.generation, self.options = generation, options
        self.signals = LoadSignals()

    def run(self):
        try:
            self.signals.ready.emit(self.generation, load_repository(**self.options))
        except Exception as error:
            self.signals.failed.emit(self.generation, str(error))
