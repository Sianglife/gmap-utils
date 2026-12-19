"""One active background operation, cooperatively cancelled at safe boundaries."""

from queue import Queue
from threading import Event, Lock, Thread


class TaskManager:
    def __init__(self):
        self.events = Queue()
        self.cancel_event = Event()
        self._thread = None
        self._lock = Lock()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, operation):
        with self._lock:
            if self.running:
                raise RuntimeError("已有背景任務執行中。")
            self.cancel_event = Event()

            def emit(message, done=None, total=None):
                self.events.put(("progress", (message, done, total)))

            def work():
                try:
                    outcome = operation(emit, self.cancel_event.is_set)
                except KeyboardInterrupt:
                    self.events.put(("error", "任務已取消。"))
                except Exception as error:
                    self.events.put(("error", str(error)))
                else:
                    self.events.put(("finished", outcome))

            self._thread = Thread(target=work, name="gmap-task", daemon=False)
            self._thread.start()

    def cancel(self):
        self.cancel_event.set()
