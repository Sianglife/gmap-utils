"""Single-window read-only viewer plus independent background scraping task."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue
import re
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
import webbrowser
from urllib.parse import urlsplit

from .styles import configure
from .dialogs import ScrapeDialog, SettingsDialog
from ..config import ENV_PATH, load_settings
from ..place_store import file_lock, write_bytes, write_json
from ..query import (connect, filter_rows, list_catalog, list_places, place_details,
                     read_list_place_store, read_list_snapshot)
from ..services import TaskRequest, run_task
from ..task_manager import TaskManager

STATUS = {"all": "全部狀態", "open": "正常營業", "temporarily-closed": "暫停營業",
          "permanently-closed": "永久歇業", "closed": "歇業／暫停營業", "unknown": "狀態未知"}
COLUMNS = {"position": "順位", "name": "地點名稱", "rating": "評分", "reviews": "評論",
           "openingHours": "營業時間", "status": "營業狀態"}
PAGE_SIZE = 20
WEEKDAY_ORDER = {
    name: index
    for index, names in enumerate((
        ("monday", "mon", "星期一", "週一", "周一"),
        ("tuesday", "tue", "星期二", "週二", "周二"),
        ("wednesday", "wed", "星期三", "週三", "周三"),
        ("thursday", "thu", "星期四", "週四", "周四"),
        ("friday", "fri", "星期五", "週五", "周五"),
        ("saturday", "sat", "星期六", "週六", "周六"),
        ("sunday", "sun", "星期日", "星期天", "週日", "週天", "周日", "周天"),
    ))
    for name in names
}


def show_value(value):
    return "—" if value is None or value == "" else str(value)


def list_snapshot_filename(name):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip().rstrip(" .")
    if stem.lower().endswith(".json"):
        stem = stem[:-5].rstrip(" .")
    # Leave room for the extension within common filesystem component limits.
    stem = stem.encode("utf-8")[:240].decode("utf-8", errors="ignore").rstrip(" .")
    if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]",
                    stem.partition(".")[0].rstrip(), flags=re.IGNORECASE):
        stem = "_" + stem
    return f"{stem or 'list-snapshot'}.json"


def weekday_order(day):
    return WEEKDAY_ORDER.get(str(day).strip().casefold().rstrip("."), 7)


def hours_text(value):
    if isinstance(value, list):
        entries = sorted(value, key=lambda entry: weekday_order(
            entry.get("day") if isinstance(entry, dict) else entry))
        return "\n".join(f"{show_value(x.get('day'))}  {show_value(x.get('hours'))}"
                         if isinstance(x, dict) else str(x) for x in entries) or "—"
    if isinstance(value, dict):
        return "\n".join(f"{day}：{value[day]}" for day in sorted(value, key=weekday_order)) or "—"
    return show_value(value)


def text_set(widget, content):
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", content)
    widget.configure(state="disabled")


def make_tree(parent, columns, widths):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True)
    tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
    bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    horizontal = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=bar.set, xscrollcommand=horizontal.set)
    tree.grid(row=0, column=0, sticky="nsew")
    bar.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    for column, width in zip(columns, widths):
        tree.column(column, width=width, minwidth=45, stretch=column in {"name", "openingHours"})
    return tree


class App:
    def __init__(self, root, env_path=ENV_PATH):
        self.root = root
        self.env_path = Path(env_path)
        configure(root)
        root.title("Gmap Utils — 清單管理")
        width, height = 1320, 800
        if sys.platform == "win32":
            scale = root.winfo_fpixels("1i") / 96
            width = min(round(width * scale), round(root.winfo_screenwidth() * 0.9))
            height = min(round(height * scale), round(root.winfo_screenheight() * 0.9))
        root.geometry(f"{width}x{height}")
        root.minsize(850, 560)
        self.task = TaskManager()
        self.query_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="viewer")
        self.query_events = Queue()
        self.generations = {}
        self.futures = {}
        self.all_rows = []
        self.visible_rows = {}
        self.selected_list = None
        self.saving_list_file = False
        self.selected_row = None
        self.place_url = None
        self.offset = 0
        self.sort = "position"
        self.desc = False
        self.closing = False
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)
        root.after_idle(self.refresh_catalog)

    def _build(self):
        root = self.root
        header_area = ttk.Frame(root, padding=(18, 12))
        header_area.pack(fill="x")
        header = ttk.Frame(header_area)
        header.pack(fill="x")
        ttk.Label(header, text="Gmap Utils", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="清單管理", style="Muted.TLabel").pack(side="left", padx=12)
        self.new_button = ttk.Button(header, text="新增清單", style="Accent.TButton",
                                     command=lambda: self.open_scrape(False))
        self.new_button.pack(side="right", padx=(8, 0))
        self.continue_button = ttk.Button(header, text="繼續抓取", command=lambda: self.open_scrape(True))
        self.continue_button.pack(side="right", padx=4)
        self.export_button = ttk.Menubutton(header, text="匯出至 MongoDB")
        menu = tk.Menu(self.export_button, tearoff=False)
        menu.add_command(label="匯出完整清單 JSON", command=self.export_snapshot)
        menu.add_command(label="匯出所有地點（不含清單）", command=self.export_all)
        self.export_button.configure(menu=menu)
        self.export_button.pack(side="right", padx=4)
        ttk.Button(header, text="設定", command=lambda: self.open_settings()).pack(side="right", padx=4)
        ttk.Button(header, text="重新整理", command=self.refresh_catalog).pack(side="right", padx=4)
        self.current_task_label = ttk.Label(header_area, style="Muted.TLabel", justify="right", wraplength=520)
        self.panes = ttk.PanedWindow(root, orient="horizontal")
        self.panes.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.left = ttk.Frame(self.panes, padding=8, width=215)
        center = ttk.Frame(self.panes, padding=8, width=720)
        right = ttk.Frame(self.panes, padding=8, width=325)
        self.panes.add(self.left, weight=1)
        self.panes.add(center, weight=4)
        self.panes.add(right, weight=2)
        self.root.after_idle(lambda: self._initial_sashes())
        self.sidebar_visible = True

        ttk.Label(self.left, text="清單", style="Heading.TLabel").pack(anchor="w", pady=(0, 8))
        self.catalog = make_tree(self.left, ("name", "count"), (140, 55))
        self.catalog.heading("name", text="名稱")
        self.catalog.heading("count", text="地點")
        self.catalog.bind("<<TreeviewSelect>>", self.select_list)

        top = ttk.Frame(center)
        top.pack(fill="x", pady=(0, 8))
        ttk.Button(top, text="☰", command=self.toggle_sidebar, width=3).pack(side="left", padx=(0, 8))
        self.count = ttk.Label(top, text="", style="Muted.TLabel")
        self.count.pack(side="right")
        self.list_files = ttk.Menubutton(top, text="清單檔案", state="disabled")
        list_menu = tk.Menu(self.list_files, tearoff=False)
        list_menu.add_command(label="還原清單 JSON", command=lambda: self.save_list_file(restore=True))
        list_menu.add_command(label="匯出 places.json", command=lambda: self.save_list_file(restore=False))
        self.list_files.configure(menu=list_menu)
        self.list_files.pack(side="right", padx=8)
        self.list_label = ttk.Label(top, text="地點列表", style="Heading.TLabel", anchor="w")
        self.list_label.pack(side="left", fill="x", expand=True)
        filters = ttk.Frame(center)
        filters.pack(fill="x", pady=(0, 10))
        self.search = tk.StringVar()
        ttk.Label(filters, text="搜尋").pack(side="left")
        ttk.Entry(filters, textvariable=self.search, width=21).pack(side="left", padx=(6, 12), fill="x", expand=True)
        self.search.trace_add("write", lambda *_: self.apply_filters())
        self.status_filter = tk.StringVar(value=STATUS["all"])
        combo = ttk.Combobox(filters, textvariable=self.status_filter, values=list(STATUS.values()),
                             state="readonly", width=16)
        combo.pack(side="right")
        combo.bind("<<ComboboxSelected>>", lambda _: self.apply_filters())
        ttk.Label(filters, text="狀態").pack(side="right", padx=6)

        self.places = make_tree(center, tuple(COLUMNS), (55, 176, 55, 65, 150, 95))
        for column, label in COLUMNS.items():
            if column in {"position", "name", "rating", "reviews"}:
                self.places.heading(column, text=label, command=lambda c=column: self.order_by(c))
            else:
                self.places.heading(column, text=label)
        for status, color in {"temporarily-closed": "#a26700", "permanently-closed": "#9d2d38",
                              "unknown": "#64748b"}.items():
            self.places.tag_configure(status, foreground=color)
        self.places.bind("<<TreeviewSelect>>", self.select_place)

        ttk.Label(right, text="地點詳細資訊", style="Heading.TLabel").pack(anchor="w", pady=(0, 8))
        self.place_title = ttk.Label(right, text="選取地點", wraplength=275, style="Heading.TLabel")
        self.place_title.pack(fill="x", pady=(0, 6))
        self.link = ttk.Button(right, text="開啟 Google Maps", command=self.open_map, state="disabled")
        self.link.pack(anchor="w", pady=(0, 10))
        tabs = ttk.Notebook(right)
        tabs.pack(fill="both", expand=True)
        detail_tab = ttk.Frame(tabs, padding=4)
        review_tab = ttk.Frame(tabs, padding=4)
        tabs.add(detail_tab, text="基本與營業資訊")
        tabs.add(review_tab, text="評論")
        self.detail = ScrolledText(detail_tab, wrap="word", font=("Microsoft JhengHei UI", 10),
                                   padx=10, pady=10, relief="flat", width=26)
        self.detail.pack(fill="both", expand=True)
        text_set(self.detail, "請從中央列表選取地點。")
        self.review = ScrolledText(review_tab, wrap="word", font=("Microsoft JhengHei UI", 10),
                                   padx=10, pady=10, relief="flat", width=26)
        self.review.pack(fill="both", expand=True)
        text_set(self.review, "尚未選取地點。")
        page = ttk.Frame(review_tab)
        page.pack(fill="x", pady=5)
        self.prev = ttk.Button(page, text="上一頁", command=lambda: self.review_page(-PAGE_SIZE), state="disabled")
        self.prev.pack(side="left")
        self.next = ttk.Button(page, text="下一頁", command=lambda: self.review_page(PAGE_SIZE), state="disabled")
        self.next.pack(side="right")
        self.page_label = ttk.Label(page, text="—", style="Muted.TLabel")
        self.page_label.pack(side="left", expand=True)

        self.task_frame = ttk.Frame(root, padding=(18, 6, 18, 9))
        self.task_frame.pack(fill="x")
        bar = ttk.Frame(self.task_frame)
        bar.pack(fill="x")
        self.log_toggle = ttk.Button(bar, text="▶ 任務日誌", command=self.toggle_log)
        self.log_toggle.pack(side="left")
        self.task_label = ttk.Label(bar, text="就緒", style="Muted.TLabel")
        self.task_label.pack(side="left", padx=8)
        self.cancel_button = ttk.Button(bar, text="取消任務", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="right")
        self.progress = ttk.Progressbar(bar, mode="determinate", length=190)
        self.progress.pack(side="right", padx=10)
        self.log = ScrolledText(self.task_frame, height=7, font=("Consolas", 10),
                                wrap="word", state="disabled", relief="flat")
        self.log_visible = False
        self.connection = ttk.Label(root, text="MongoDB：尚未連線", style="Muted.TLabel", padding=(18, 3))
        self.connection.pack(fill="x")

    def _initial_sashes(self):
        try:
            width = self.panes.winfo_width()
            self.panes.sashpos(0, min(220, width//5))
            self.panes.sashpos(1, int(width*.73))
        except tk.TclError:
            pass

    def toggle_sidebar(self):
        if self.sidebar_visible:
            self.panes.forget(self.left)
        else:
            self.panes.insert(0, self.left, weight=1)
            self.root.after_idle(self._initial_sashes)
        self.sidebar_visible = not self.sidebar_visible

    def toggle_log(self):
        if self.log_visible:
            self.log.pack_forget()
        else:
            self.log.pack(fill="x", pady=(7, 0))
        self.log_visible = not self.log_visible
        self.log_toggle.configure(text=("▼" if self.log_visible else "▶") + " 任務日誌")

    def append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def query(self, key, operation, done, *, settings=None):
        generation = self.generations.get(key, 0) + 1
        self.generations[key] = generation
        def work():
            try:
                value, error = operation(), None
            except Exception as exc:
                value, error = None, settings.redact(exc) if settings else str(exc)
            self.query_events.put((key, generation, done, value, error))
        previous = self.futures.get(key)
        if previous:
            previous.cancel()
        self.futures[key] = self.query_pool.submit(work)

    def refresh_catalog(self):
        self.connection.configure(text="MongoDB：連線中…")
        try:
            settings = load_settings(self.env_path)
        except Exception as error:
            self.connection.configure(text=f"設定錯誤：{error}")
            return
        def operation():
            with connect(settings) as db:
                return list_catalog(db)
        def done(data, error):
            if error:
                self.connection.configure(text=f"MongoDB：{error}（仍可執行本機抓取）")
                self.catalog.delete(*self.catalog.get_children())
                self.clear_list()
                return
            previous = self.selected_list
            self.catalog.delete(*self.catalog.get_children())
            for entry in data:
                self.catalog.insert("", "end", iid=str(entry["_id"]),
                                    values=(entry.get("name") or str(entry["_id"]),
                                            entry.get("succeeded_count", 0)))
            self.connection.configure(text=f"MongoDB：已連線 · {len(data)} 份清單")
            if previous and self.catalog.exists(previous):
                self.catalog.selection_set(previous)
            elif data:
                self.catalog.selection_set(str(data[0]["_id"]))
            else:
                self.clear_list()
        self.query("catalog", operation, done, settings=settings)

    def clear_list(self):
        self.generations["list"] = self.generations.get("list", 0) + 1
        self.selected_list = None
        self.update_list_files_button()
        self.all_rows = []
        self.places.delete(*self.places.get_children())
        self.list_label.configure(text="地點列表")
        self.count.configure(text="")
        self.clear_place()

    def select_list(self, _event=None):
        selected = self.catalog.selection()
        if not selected:
            return
        self.selected_list = selected[0]
        self.update_list_files_button()
        values = self.catalog.item(selected[0], "values")
        self.list_label.configure(text=values[0])
        self.all_rows = []
        self.places.delete(*self.places.get_children())
        self.clear_place()
        self.count.configure(text="載入中…")
        try:
            settings = load_settings(self.env_path)
        except Exception as error:
            self.count.configure(text=str(error))
            return
        list_id = self.selected_list
        def operation():
            with connect(settings) as db:
                return list_places(db, list_id)
        def done(rows, error):
            if error:
                self.count.configure(text="查詢失敗")
                self.append_log(error)
                self.connection.configure(text=f"查詢失敗：{error}")
                return
            self.all_rows = rows
            self.apply_filters()
        self.query("list", operation, done, settings=settings)

    def order_by(self, column):
        if self.sort == column:
            self.desc = not self.desc
        else:
            self.sort, self.desc = column, False
        self.apply_filters()

    def apply_filters(self):
        if not hasattr(self, "places"):
            return
        status = next(key for key, label in STATUS.items() if label == self.status_filter.get())
        rows = filter_rows(self.all_rows, status=status, search=self.search.get(),
                           sort=self.sort, descending=self.desc)
        self.visible_rows = {}
        self.places.delete(*self.places.get_children())
        selected_iid = None
        for i, row in enumerate(rows):
            iid = str(i)
            self.visible_rows[iid] = row
            self.places.insert("", "end", iid=iid, values=(
                show_value(row["position"]), row["name"], show_value(row["rating"]),
                show_value(row["reviews"]), hours_text(row["openingHours"]).replace("\n", " · "),
                STATUS[row["status"]]), tags=(row["status"],))
            if row is self.selected_row:
                selected_iid = iid
        for column, title in COLUMNS.items():
            self.places.heading(column, text=title + (" ▼" if self.desc else " ▲") if column == self.sort else title)
        self.count.configure(text=f"{len(rows)} / {len(self.all_rows)} 個地點")
        if selected_iid is not None:
            self.places.selection_set(selected_iid)
        else:
            self.clear_place()

    def clear_place(self):
        self.generations["place"] = self.generations.get("place", 0) + 1
        self.selected_row = None
        self.place_url = None
        self.place_title.configure(text="選取地點")
        self.link.configure(state="disabled")
        self.prev.configure(state="disabled")
        self.next.configure(state="disabled")
        self.page_label.configure(text="—")
        text_set(self.detail, "請從中央列表選取地點。")
        text_set(self.review, "尚未選取地點。")

    def select_place(self, _event=None):
        selection = self.places.selection()
        if not selection or selection[0] not in self.visible_rows:
            return
        row = self.visible_rows[selection[0]]
        if row is self.selected_row:
            return
        self.selected_row = row
        self.place_url = row["url"]
        self.place_title.configure(text=row["name"])
        self.link.configure(state="normal" if self.place_url else "disabled")
        text_set(self.detail, "載入詳細資料…")
        self.offset = 0
        self.load_detail()

    def load_detail(self):
        row = self.selected_row
        if row is None:
            return
        place_ref = row["placeRef"]
        offset = self.offset
        self.prev.configure(state="disabled")
        self.next.configure(state="disabled")
        text_set(self.review, "載入評論…")
        try:
            settings = load_settings(self.env_path)
        except Exception as error:
            text_set(self.detail, str(error))
            return
        def operation():
            with connect(settings) as db:
                return place_details(db, place_ref, offset=offset, limit=PAGE_SIZE)
        def done(value, error):
            if row is not self.selected_row or offset != self.offset:
                return
            if error:
                text_set(self.detail, f"查詢失敗：{error}")
                text_set(self.review, error)
                return
            place = value["place"]
            details = place.get("details") or {}
            result = ["基本資訊", f"地址：{show_value(details.get('address'))}",
                      f"電話：{show_value(details.get('phone') or details.get('phoneUnformatted'))}",
                      f"網站：{show_value(details.get('website'))}",
                      f"Place ID：{show_value(place.get('placeId'))}",
                      f"備註：{show_value(row.get('note'))}", "", "營業資訊",
                      f"狀態：{STATUS.get(row.get('status'), '未知')}", hours_text(details.get("openingHours")),
                      "", "評論資訊", f"評分：{show_value(details.get('totalScore'))}",
                      f"Google 評論總數：{show_value(place.get('reviewsCount'))}",
                      f"已儲存評論數：{show_value(place.get('storedReviewsCount'))}"]
            if not details:
                result.insert(0, "尚未抓取 Apify 詳情。\n")
            text_set(self.detail, "\n".join(result))
            reviews = value["reviews"]
            review_text = []
            if value.get("reviewWarning"):
                review_text.append("評論資料尚未完成同步：" + value["reviewWarning"])
            for item in reviews:
                raw = item.get("data") or item.get("raw") or item
                review_text += [f"{show_value(raw.get('name'))}  ·  ★ {show_value(raw.get('stars'))}",
                                show_value(raw.get("publishedAtDate") or raw.get("publishedAt")),
                                show_value(raw.get("text") or raw.get("textTranslated")), "─" * 25, ""]
            text_set(self.review, "\n".join(review_text) or "沒有已儲存的評論。")
            self.page_label.configure(text=f"第 {offset//PAGE_SIZE+1} 頁")
            self.prev.configure(state="normal" if offset else "disabled")
            count = place.get("storedReviewsCount")
            has_more = len(reviews) == PAGE_SIZE and (not isinstance(count, int) or offset + len(reviews) < count)
            self.next.configure(state="normal" if has_more else "disabled")
        self.query("place", operation, done, settings=settings)

    def review_page(self, delta):
        self.offset = max(0, self.offset + delta)
        self.load_detail()

    def open_map(self):
        if self.place_url and urlsplit(self.place_url).scheme in {"http", "https"}:
            webbrowser.open(self.place_url)

    def open_scrape(self, continuing):
        if not self.task.running:
            try:
                ScrapeDialog(self, continuing)
            except Exception as error:
                messagebox.showerror("設定錯誤", str(error), parent=self.root)

    def open_settings(self):
        try:
            SettingsDialog(self)
        except Exception as error:
            messagebox.showerror("設定錯誤", str(error), parent=self.root)

    def export_snapshot(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("JSON", "*.json")])
        if path:
            self.try_start(TaskRequest("export", snapshot=Path(path)))

    def export_all(self):
        if messagebox.askyesno("匯出所有地點", "匯出本機所有地點及評論，不變更清單。是否繼續？", parent=self.root):
            self.try_start(TaskRequest("full_dump_place"))

    def update_list_files_button(self):
        enabled = self.selected_list is not None and not self.saving_list_file
        self.list_files.configure(state="normal" if enabled else "disabled",
                                  text="儲存中…" if self.saving_list_file else "清單檔案")

    def save_list_file(self, *, restore):
        list_id = self.selected_list
        if list_id is None or self.saving_list_file:
            return
        title = "還原清單 JSON" if restore else "匯出 places.json"
        filename = list_snapshot_filename(self.list_label.cget("text")) if restore else "list-places.json"
        output = filedialog.asksaveasfilename(parent=self.root, title=title, initialfile=filename,
                                              defaultextension=".json", filetypes=[("JSON", "*.json")])
        if not output:
            return
        try:
            settings = load_settings(self.env_path)
            path = Path(output).resolve()
            exists = path.exists()
            is_shared_store = path == settings.places_path.resolve()
            if is_shared_store and (restore or exists):
                raise ValueError("請另選檔名，以保留共用 Places 檔案。")
        except (OSError, ValueError) as error:
            messagebox.showerror(title, str(error), parent=self.root)
            return

        read = read_list_snapshot if restore else read_list_place_store
        write = write_bytes if restore else write_json

        def operation():
            with connect(settings) as db:
                data = read(db, list_id)
            with file_lock(path):
                if not exists and path.exists():
                    raise FileExistsError("檔案已在儲存期間建立，請選擇新檔名。")
                write(path, data)

        def done(_value, error):
            self.saving_list_file = False
            self.update_list_files_button()
            if error:
                messagebox.showerror(title, error, parent=self.root)
            else:
                self.append_log(f"已儲存 JSON：{path}")
                messagebox.showinfo(title, f"已儲存到\n{path}", parent=self.root)

        self.saving_list_file = True
        self.update_list_files_button()
        self.query("list-file", operation, done, settings=settings)

    def try_start(self, request):
        try:
            self.start_task(request, load_settings(self.env_path))
        except Exception as error:
            messagebox.showerror("任務無法啟動", str(error), parent=self.root)

    def start_task(self, request, settings):
        def operation(emit, cancel):
            try:
                return run_task(request, settings, emit=emit, cancel=cancel)
            except Exception as error:
                raise RuntimeError(settings.redact(error)) from None
        self.task.start(operation)
        self.task_label.configure(text="任務執行中…")
        self.current_task_label.configure(text="目前任務：準備開始…")
        self.current_task_label.pack(anchor="e", pady=(6, 0))
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.cancel_button.configure(state="normal")
        for button in (self.new_button, self.continue_button, self.export_button):
            button.configure(state="disabled")
        if not self.log_visible:
            self.toggle_log()
        self.append_log("\n── 新任務 ──")

    def cancel(self):
        self.task.cancel()
        self.task_label.configure(text="正在等待安全停止點…")
        self.current_task_label.configure(text="目前任務：正在等待安全停止點…")
        self.cancel_button.configure(state="disabled")
        self.append_log("已要求取消；等待目前請求或匯出結束。")

    def poll(self):
        while True:
            try:
                key, generation, done, value, error = self.query_events.get_nowait()
            except Empty:
                break
            if not self.closing and self.generations.get(key) == generation:
                try:
                    done(value, error)
                except tk.TclError:
                    pass
        while True:
            try:
                kind, value = self.task.events.get_nowait()
            except Empty:
                break
            if kind == "progress":
                message, done, total = value
                self.append_log(message)
                if not self.task.cancel_event.is_set():
                    self.task_label.configure(text=message[:65])
                    summary = message.split("\n", 1)[0]
                    if len(summary) > 65:
                        summary = summary[:64] + "…"
                    self.current_task_label.configure(text=f"目前任務：{summary}")
                if isinstance(total, int) and total > 0 and done is not None:
                    self.progress.stop()
                    self.progress.configure(mode="determinate", maximum=total, value=done)
                else:
                    if self.progress.cget("mode") != "indeterminate":
                        self.progress.configure(mode="indeterminate")
                        self.progress.start(12)
            else:
                self.current_task_label.pack_forget()
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=100, value=0)
                if kind == "error":
                    self.append_log(f"失敗：{value}")
                    self.task_label.configure(text="任務失敗")
                else:
                    label = {0: "任務完成", 130: "任務已取消"}.get(value.code, "任務未完整完成")
                    enrichment = value.enrichment or {}
                    failed = enrichment.get("failed", 0)
                    succeeded = enrichment.get("succeeded", 0)
                    apify_failed = value.code != 130 and (failed > 0 or enrichment.get("status") == "failed")
                    if apify_failed:
                        label = "Apify 補齊部分失敗" if succeeded else "Apify 補齊失敗"
                    self.task_label.configure(text=label)
                    self.append_log(label)
                    if value.path:
                        self.append_log(f"JSON：{value.path}")
                    apify_errors = enrichment.get("errors", [])
                    for error in apify_errors:
                        self.append_log(str(error))
                    if value.export:
                        for error in value.export.get("errors", []):
                            self.append_log(str(error))
                    if not self.closing:
                        if apify_failed:
                            self.show_enrichment_failure(label, enrichment)
                        self.refresh_catalog()
        if not self.task.running:
            self.cancel_button.configure(state="disabled")
            for button in (self.new_button, self.continue_button, self.export_button):
                button.configure(state="normal")
            if self.closing:
                self.query_pool.shutdown(wait=False, cancel_futures=True)
                self.root.destroy()
                return
        self.root.after(100, self.poll)

    def show_enrichment_failure(self, title, enrichment):
        succeeded = enrichment.get("succeeded", 0)
        failed = enrichment.get("failed", 0)
        errors = enrichment.get("errors", [])
        summary = f"成功 {succeeded} 個地點、略過 {enrichment.get('skipped', 0)} 個、失敗 {failed} 個。"
        if errors and (reason := errors[0].get("message")):
            reason = reason[:400] + ("…" if len(reason) > 400 else "")
            summary += f"\n\n{reason}"
        summary += "\n\n完整錯誤請見任務日誌。"
        notify = messagebox.showwarning if succeeded else messagebox.showerror
        notify(title, summary, parent=self.root)

    def close(self):
        if self.task.running:
            if not messagebox.askyesno("任務執行中", "取消任務，並等待安全停止後關閉程式？", parent=self.root):
                return
            self.closing = True
            self.cancel()
        else:
            self.closing = True
            self.query_pool.shutdown(wait=False, cancel_futures=True)
            self.root.destroy()


def launch(env_path=ENV_PATH):
    if sys.platform == "win32":
        from ctypes import windll

        # Set this before Tk creates a window so Windows does not bitmap-scale it.
        windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    App(root, env_path)
    root.mainloop()
