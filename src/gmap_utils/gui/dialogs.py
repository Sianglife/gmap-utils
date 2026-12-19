"""Modal dialogs for new/continue tasks and project settings."""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

from ..apify_details import APIFY_LANGUAGE_OPTIONS, normalize_language
from ..config import file_values, load_settings, overridden_keys, save_settings, parse_bool
from ..query import test_connection
from ..services import TaskRequest, load_source


def path_field(parent, row, label, variable, *, save=False, filetypes=None):
    ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=7)
    ttk.Entry(parent, textvariable=variable, width=48).grid(row=row, column=1, sticky="ew", padx=8)
    def browse():
        if save:
            path = filedialog.asksaveasfilename(parent=parent, defaultextension=".json",
                                                filetypes=filetypes or [("JSON", "*.json")])
        else:
            path = filedialog.askopenfilename(parent=parent,
                                                filetypes=filetypes or [("JSON", "*.json")])
        if path:
            variable.set(path)
    ttk.Button(parent, text="瀏覽…", command=browse).grid(row=row, column=2)


def simple_field(parent, row, text, variable, *, secret=False):
    ttk.Label(parent, text=text).grid(row=row, column=0, sticky="w", pady=8)
    entry = ttk.Entry(parent, textvariable=variable, width=48, show="•" if secret else "")
    entry.grid(row=row, column=1, sticky="ew", padx=8)
    if secret:
        shown = tk.BooleanVar(value=False)
        ttk.Checkbutton(parent, text="顯示", variable=shown,
                        command=lambda: entry.configure(show="" if shown.get() else "•")).grid(row=row, column=2)
    return entry


class Modal(tk.Toplevel):
    def __init__(self, app, title):
        super().__init__(app.root)
        self.app = app
        self.title(title)
        self.transient(app.root)
        self.resizable(True, False)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.body = ttk.Frame(self, padding=22)
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(1, weight=1)
        ttk.Label(self.body, text=title, style="Title.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))
        self.grab_set()

    def button_row(self, row, label, submit):
        frame = ttk.Frame(self.body)
        frame.grid(row=row, column=0, columnspan=3, sticky="e", pady=(20, 0))
        ttk.Button(frame, text="取消", command=self.destroy).pack(side="left", padx=5)
        ttk.Button(frame, text=label, style="Accent.TButton", command=submit).pack(side="left")

    def error(self, error):
        try:
            message = load_settings(self.app.env_path).redact(error)
        except Exception:
            message = str(error)
        messagebox.showerror("操作失敗", message, parent=self)


class Advanced(ttk.Frame):
    def __init__(self, parent, env_path):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        raw = file_values(env_path)
        self.headless = tk.BooleanVar(value=parse_bool(raw["HEADLESS"]))
        self.rich = tk.BooleanVar(value=parse_bool(raw["RICH_DETAIL"]))
        self.max_reviews = tk.StringVar(value=raw["MAX_REVIEWS"])
        self.language = tk.StringVar(value=normalize_language(raw["APIFY_LANGUAGE"]))
        self.places = tk.StringVar(value=raw["PLACES_PATH"])
        self.initial_values = self.values()
        self.expanded = False
        self.toggle = ttk.Button(self, text="▶ 進階設定", command=self._toggle)
        self.toggle.grid(row=0, column=0, sticky="w")
        self.fields = ttk.LabelFrame(self, text="儲存為後續任務預設值", padding=12)
        self.fields.columnconfigure(1, weight=1)
        ttk.Checkbutton(self.fields, text="Headless 模式", variable=self.headless).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(self.fields, text="強制更新 Apify 詳情（可能增加費用）",
                        variable=self.rich).grid(row=1, column=0, columnspan=3, sticky="w")
        simple_field(self.fields, 2, "最大評論數", self.max_reviews)
        ttk.Label(self.fields, text="Apify 資料語言").grid(row=3, column=0, sticky="w", pady=8)
        self.language_select = ttk.Combobox(self.fields, textvariable=self.language,
                                           values=APIFY_LANGUAGE_OPTIONS, state="readonly")
        self.language_select.grid(row=3, column=1, sticky="ew", padx=8)
        path_field(self.fields, 4, "共用 Places 檔案", self.places, save=True)
        overridden = [key for key in overridden_keys()
                      if key in {"HEADLESS", "RICH_DETAIL", "MAX_REVIEWS", "APIFY_LANGUAGE", "PLACES_PATH"}]
        if overridden:
            ttk.Label(self.fields, text="環境變數優先：" + ", ".join(overridden),
                      wraplength=460, style="Muted.TLabel").grid(row=5, column=0, columnspan=3, sticky="w")

    def _toggle(self):
        self.expanded = not self.expanded
        self.toggle.configure(text=("▼" if self.expanded else "▶") + " 進階設定")
        if self.expanded:
            self.fields.grid(row=1, column=0, sticky="ew", pady=8)
        else:
            self.fields.grid_remove()

    def values(self):
        return {
            "HEADLESS": str(self.headless.get()).lower(),
            "RICH_DETAIL": str(self.rich.get()).lower(),
            "MAX_REVIEWS": self.max_reviews.get(),
            "APIFY_LANGUAGE": self.language.get().strip(),
            "PLACES_PATH": self.places.get().strip(),
        }

    def updates(self):
        return {key: value for key, value in self.values().items() if value != self.initial_values[key]}


class ScrapeDialog(Modal):
    def __init__(self, app, continuing=False):
        super().__init__(app, "繼續抓取" if continuing else "新增清單抓取")
        self.continuing = continuing
        self.source = tk.StringVar()
        self.output = tk.StringVar()
        self.list_id = tk.StringVar()
        self.capture = tk.BooleanVar(value=True)
        self.enrich = tk.BooleanVar(value=continuing)
        if continuing:
            path_field(self.body, 1, "來源 JSON / partial JSON *", self.source)
        else:
            simple_field(self.body, 1, "清單 URL *", self.source)
        path_field(self.body, 2, "輸出 JSON（選填）", self.output, save=True)
        ttk.Label(self.body, text="留空自動產生時間戳記檔名，不覆蓋舊快照。",
                  style="Muted.TLabel").grid(row=3, column=1, columnspan=2, sticky="w")
        row = 4
        if continuing:
            ttk.Checkbutton(self.body, text="重新抓取 Google Maps 清單",
                            variable=self.capture, command=self.toggle_output).grid(
                row=row, column=1, columnspan=2, sticky="w")
        else:
            simple_field(self.body, row, "List ID（選填）", self.list_id)
            row += 1
            ttk.Label(self.body, text="留空建立新 ID；既有 ID 須已註冊。",
                      style="Muted.TLabel").grid(row=row, column=1, columnspan=2, sticky="w")
        row += 1
        ttk.Checkbutton(self.body, text="抓取 Apify 地點詳細資料",
                        variable=self.enrich).grid(row=row, column=1, columnspan=2, sticky="w", pady=6)
        self.advanced = Advanced(self.body, app.env_path)
        self.advanced.grid(row=row+1, column=0, columnspan=3, sticky="ew", pady=8)
        self.button_row(row+2, "繼續抓取" if continuing else "開始抓取", self.submit)

    def toggle_output(self):
        if not self.capture.get():
            self.output.set("")

    def submit(self):
        try:
            source = self.source.get().strip()
            if not source:
                raise ValueError("請輸入清單網址或選擇來源檔案。")
            capture, enrich = self.capture.get(), self.enrich.get()
            if not capture and not enrich:
                raise ValueError("請至少選擇一項抓取工作。")
            output = Path(self.output.get().strip()) if self.output.get().strip() else None
            if self.continuing:
                path = Path(source)
                load_source(path)
                if not capture and output:
                    raise ValueError("只抓取 Apify 時不需要指定快照輸出。")
                request = TaskRequest("continue", snapshot=path, output=output,
                                      capture=capture, enrich=enrich)
            else:
                request = TaskRequest("all" if enrich else "capture", list_url=source,
                                      output=output, list_id=self.list_id.get().strip() or None)
            updates = self.advanced.updates()
            settings = load_settings(self.app.env_path, updates=updates)
            if enrich and settings.rich_detail:
                if not messagebox.askyesno("確認強制更新", "會對所有地點重新呼叫 Apify，可能產生額外費用。繼續？", parent=self):
                    return
            save_settings(updates, self.app.env_path)
            self.app.start_task(request, settings)
            self.destroy()
        except Exception as error:
            self.error(error)


class SettingsDialog(Modal):
    def __init__(self, app):
        super().__init__(app, "系統設定")
        data = file_values(app.env_path)
        self.uri = tk.StringVar(value=data["MONGODB_URI"])
        self.database = tk.StringVar(value=data["MONGODB_DATABASE"])
        self.token = tk.StringVar(value=data["APIFY_TOKEN"])
        self.auto_export = tk.BooleanVar(value=parse_bool(data["AUTO_EXPORT_MONGO"]))
        self.initial_values = self.values()
        simple_field(self.body, 1, "MongoDB URI", self.uri, secret=True)
        simple_field(self.body, 2, "Database Name", self.database)
        simple_field(self.body, 3, "APIFY_TOKEN", self.token, secret=True)
        ttk.Checkbutton(self.body, text="抓取完成後自動匯出 MongoDB",
                        variable=self.auto_export).grid(row=4, column=1, columnspan=2, sticky="w")
        ttk.Label(self.body, text=str(app.env_path), style="Muted.TLabel",
                  wraplength=460).grid(row=5, column=0, columnspan=3, sticky="w", pady=6)
        if overridden_keys():
            ttk.Label(self.body, text="環境變數優先：" + ", ".join(overridden_keys()),
                      wraplength=460, style="Muted.TLabel").grid(row=6, column=0, columnspan=3, sticky="w")
        self.test = ttk.Button(self.body, text="測試 MongoDB 連線", command=self.test_mongo)
        self.test.grid(row=7, column=0, columnspan=3, sticky="w", pady=8)
        self.button_row(8, "儲存設定", self.submit)

    def values(self):
        return {"MONGODB_URI": self.uri.get().strip(), "MONGODB_DATABASE": self.database.get().strip(),
                "APIFY_TOKEN": self.token.get().strip(), "AUTO_EXPORT_MONGO": str(self.auto_export.get()).lower()}

    def updates(self):
        return {key: value for key, value in self.values().items() if value != self.initial_values[key]}

    def test_mongo(self):
        try:
            settings = load_settings(self.app.env_path, updates=self.updates())
            self.test.configure(state="disabled")
            def done(value, error):
                if not self.winfo_exists():
                    return
                self.test.configure(state="normal")
                if error:
                    self.error(error)
                else:
                    messagebox.showinfo("MongoDB", "連線成功。", parent=self)
            self.app.query("settings-test", lambda: test_connection(settings), done, settings=settings)
        except Exception as error:
            self.error(error)

    def submit(self):
        try:
            save_settings(self.updates(), self.app.env_path)
            self.app.refresh_catalog()
            self.destroy()
        except Exception as error:
            self.error(error)
