"""One QProcess slot shared by crawling and export. No kill-based cancellation."""

import json
from pathlib import Path
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from .pages.jobs import mask_secrets
from .protocol import validate_job


class TaskController(QObject):
    busy_changed = Signal(bool)
    event = Signal(dict)
    log = Signal(str)
    completed = Signal(dict)

    def __init__(self, parent=None, worker_arguments=None):
        super().__init__(parent)
        self.worker_arguments = worker_arguments or ['-m', 'gui.worker']
        self.process = None
        self.busy = False
        self.stopping = False
        self._buffer = b''
        self._result = None
        self._error = None

    def start(self, raw):
        if self.busy:
            raise ValueError('已有工作執行或停止中，請等待完成。')
        job = validate_job(raw)
        self._buffer, self._result, self._error = b'', None, None
        self.stopping = False
        process = self.process = QProcess(self)
        process.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        process.setProgram(sys.executable)
        process.setArguments(self.worker_arguments)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONIOENCODING', 'utf-8')
        environment.insert('PYTHONUNBUFFERED', '1')
        process.setProcessEnvironment(environment)
        def started():
            initial = {**job, 'stop_on_start': self.stopping}
            process.write((json.dumps(initial, ensure_ascii=False) + '\n').encode())
        process.started.connect(started)
        process.readyReadStandardOutput.connect(self._stdout)
        process.readyReadStandardError.connect(lambda: self.log.emit(mask_secrets(bytes(process.readAllStandardError()).decode('utf-8', 'replace'))))
        process.errorOccurred.connect(self._process_error)
        process.finished.connect(self._finished)
        self.busy = True
        self.busy_changed.emit(True)
        process.start()
        return job

    def stop(self):
        if not self.busy or self.stopping:
            return
        self.stopping = True
        self.event.emit({'type': 'progress', 'status': 'stopping', 'stage': '安全停止中；等待目前請求返回並保存'})
        if self.process and self.process.state() == QProcess.ProcessState.Running:
            self.process.write(b'{"type":"stop"}\n')

    def _stdout(self):
        if not self.process:
            return
        self.feed(bytes(self.process.readAllStandardOutput()))

    def feed(self, data):
        self._buffer += data
        if len(self._buffer) > 8 * 1024 * 1024:
            self._error = 'Worker 訊息過大，請檢查結果檔。'
            self._buffer = b''
            self.stop()
            return
        while b'\n' in self._buffer:
            line, self._buffer = self._buffer.split(b'\n', 1)
            try:
                event = json.loads(line.decode('utf-8'))
                if not isinstance(event, dict) or event.get('type') not in {'result', 'progress', 'artifact'}:
                    raise ValueError('訊息類型無效')
                if event['type'] == 'result':
                    if self._result is not None:
                        raise ValueError('收到重複結果')
                    if event.get('status') not in {'completed', 'partial', 'failed', 'stopped'}:
                        raise ValueError('結果狀態無效')
                    self._result = event
                else:
                    self.event.emit(event)
            except (ValueError, UnicodeError):
                self._error = 'Worker 訊息不完整或格式無效；不宣稱工作成功。'
                self.stop()

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._error = 'Worker 無法啟動。請確認 Python 與套件安裝。'
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _finished(self, code, exit_status):
        if not self.busy:
            return
        self._stdout()
        result = self._result or {'status': 'failed', 'error': 'Worker 意外結束，請檢查最後檢查點。'}
        if self._error or self._buffer.strip() or exit_status == QProcess.ExitStatus.CrashExit:
            result = {'status': 'failed', 'error': self._error or 'Worker 未完整結束。'}
        if result.get('status') == 'completed' and code != 0:
            result = {'status': 'failed', 'error': 'Worker 回傳非零退出碼，請檢查結果。'}
        self.completed.emit(result)
        process, self.process = self.process, None
        self.busy, self.stopping = False, False
        if process:
            process.deleteLater()
        self.busy_changed.emit(False)
