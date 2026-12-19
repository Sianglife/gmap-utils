"""A restrained, readable desktop theme."""

from tkinter import font as tkfont, ttk

COLORS = {"bg": "#f2f5f8", "ink": "#172b3a", "surface": "#ffffff",
          "muted": "#52677a", "accent": "#156d72", "border": "#d7e1e8"}


def configure(root):
    root.configure(background=COLORS["bg"])
    style = ttk.Style(root)
    style.theme_use("clam")
    font = ("Microsoft JhengHei UI", 10)
    style.configure(".", font=font, foreground=COLORS["ink"], background=COLORS["bg"])
    style.configure("TFrame", background=COLORS["bg"])
    style.configure("TLabel", background=COLORS["bg"])
    style.configure("Muted.TLabel", foreground=COLORS["muted"])
    style.configure("Heading.TLabel", font=("Microsoft JhengHei UI", 14, "bold"))
    style.configure("Title.TLabel", font=("Microsoft JhengHei UI", 18, "bold"))
    style.configure("TButton", padding=(12, 6))
    style.configure("Accent.TButton", background=COLORS["accent"], foreground="white",
                    bordercolor=COLORS["accent"])
    style.map("Accent.TButton", background=[("active", "#0e555a"), ("disabled", "#a5b7bf")])
    row_height = max(30, tkfont.Font(root=root, font=font).metrics("linespace") + 8)
    style.configure("Treeview", rowheight=row_height, background=COLORS["surface"],
                    fieldbackground=COLORS["surface"], bordercolor=COLORS["border"])
    style.configure("Treeview.Heading", font=("Microsoft JhengHei UI", 10, "bold"),
                    padding=(6, 7), background="#e4ebf1")
    style.map("Treeview", background=[("selected", COLORS["accent"])],
              foreground=[("selected", "#ffffff")])
    style.configure("TProgressbar", background=COLORS["accent"])
