"""PdfTools window: pick a tool, arrange files, set options, run.

Uses Tk with the Sun Valley theme (Windows 11 look) and follows the system
light/dark setting. Opened from the Start menu, or from the right-click menu
when a tool needs more input (e.g. Merge with a single file selected).
"""
import ctypes
import os
import queue
import subprocess
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import pdftools as core

HERE = os.path.dirname(os.path.abspath(__file__))
PDF = {".pdf"}
IMG = core.IMAGE_EXTS

# (group, [(key, title, description, accepts, button label)])
TOOLS = [
    ("Organize", [
        ("merge", "Merge PDF", "Combine PDFs and images into one PDF, in the order shown below. "
                               "Drag rows to reorder.", PDF | IMG, "Merge"),
        ("split", "Split PDF", "Save every page as its own PDF, in a new folder.", PDF, "Split"),
        ("extract-pages", "Extract pages", "Make a new PDF with only the pages you choose.", PDF, "Extract"),
        ("remove-pages", "Remove pages", "Make a copy without the pages you choose.", PDF, "Remove pages"),
        ("rotate", "Rotate PDF", "Rotate every page.", PDF, "Rotate"),
    ]),
    ("Optimize", [
        ("compress", "Compress PDF", "Make PDFs smaller by recompressing their images.", PDF, "Compress"),
    ]),
    ("Convert", [
        ("to-image", "PDF to image", "Save each page as a JPG or PNG image.", PDF, "Convert"),
        ("to-word", "PDF to Word", "Convert to an editable .docx document.", PDF, "Convert"),
        ("images-to-pdf", "Images to PDF", "Put images into one PDF, one per A4 page, "
                                           "in the order shown below.", IMG, "Convert"),
        ("extract-images", "Extract images", "Save the pictures embedded in the PDF.", PDF, "Extract"),
    ]),
    ("Edit", [
        ("page-numbers", "Page numbers", "Add \"1 / 10\" at the bottom of every page.", PDF, "Add numbers"),
        ("watermark", "Watermark", "Stamp a diagonal text across every page.", PDF, "Add watermark"),
    ]),
    ("Security", [
        ("protect", "Protect PDF", "Encrypt with a password (AES-256).", PDF, "Protect"),
        ("unlock", "Unlock PDF", "Remove the password from a PDF (you need to know it).", PDF, "Unlock"),
    ]),
]
TOOL_INFO = {t[0]: t for _, items in TOOLS for t in items}
# right-click command names -> app tool keys
ALIASES = {"rotate-right": "rotate", "rotate-left": "rotate", "rotate-180": "rotate",
           "compress-strong": "compress", "to-jpg": "to-image", "to-png": "to-image"}


# --------------------------------------------------------------------------- #
# Windows niceties
# --------------------------------------------------------------------------- #
def system_uses_dark():
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def prepare_process():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PdfTools.App")
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def dark_title_bar(root, dark):
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), 4)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Bridge between the worker thread and the window
# --------------------------------------------------------------------------- #
class Bridge:
    """The 'ui' object the core commands talk to, running on a worker thread."""

    def __init__(self, q):
        self.q = q

    def show(self, text):
        self.q.put(("status", text.replace("\n", " - ")))

    def ask(self, title, prompt, secret=False):
        box = {"ev": threading.Event(), "value": None}
        self.q.put(("ask", (title, prompt, secret, box)))
        box["ev"].wait()
        return box["value"]


# --------------------------------------------------------------------------- #
class App:
    def __init__(self, root, files, tool):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.vars = {}
        self.last_folder = None
        self.page_cache = {}

        root.title("PDF Tools")
        root.minsize(820, 540)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        # ---- sidebar ---------------------------------------------------------
        side = ttk.Frame(root, padding=(12, 12, 0, 12))
        side.grid(row=0, column=0, sticky="ns")
        side.rowconfigure(0, weight=1)
        style = ttk.Style()
        style.configure("Side.Treeview", rowheight=29)
        self.nav = ttk.Treeview(side, show="tree", selectmode="browse", style="Side.Treeview")
        self.nav.column("#0", width=190)
        self.nav.grid(row=0, column=0, sticky="ns")
        self.nav.tag_configure("group", foreground="#8a8a8a", font=("Segoe UI", 8, "bold"))
        for group, items in TOOLS:
            self.nav.insert("", "end", text=group.upper(), tags=("group",))
            for key, title, *_ in items:
                self.nav.insert("", "end", iid=key, text="   " + title)
        self.nav.bind("<<TreeviewSelect>>", self.on_nav)

        # ---- main panel ------------------------------------------------------
        main = ttk.Frame(root, padding=(20, 14, 20, 12))
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)

        self.title = ttk.Label(main, font=("Segoe UI Semibold", 18))
        self.title.grid(row=0, column=0, sticky="w")
        self.desc = ttk.Label(main, foreground="#8a8a8a", wraplength=560)
        self.desc.grid(row=1, column=0, sticky="w", pady=(2, 12))

        bar = ttk.Frame(main)
        bar.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.add_btn = ttk.Button(bar, text="Add files...", command=self.add_dialog)
        self.add_btn.pack(side="left")
        ttk.Button(bar, text="Remove", command=self.remove_selected).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="Clear", command=self.clear).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="↓", width=3, command=lambda: self.move(1)).pack(side="right")
        ttk.Button(bar, text="↑", width=3, command=lambda: self.move(-1)).pack(side="right", padx=(0, 6))
        ttk.Button(bar, text="Sort A-Z", command=self.sort_files).pack(side="right", padx=(0, 6))

        box = ttk.Frame(main)
        box.grid(row=3, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        cols = ("pages", "size", "folder")
        self.files = ttk.Treeview(box, columns=cols, selectmode="extended")
        self.files.heading("#0", text="Name", anchor="w")
        self.files.heading("pages", text="Pages", anchor="e")
        self.files.heading("size", text="Size", anchor="e")
        self.files.heading("folder", text="    Folder", anchor="w")
        self.files.column("#0", width=260, stretch=True)
        self.files.column("pages", width=64, anchor="e", stretch=False)
        self.files.column("size", width=84, anchor="e", stretch=False)
        self.files.column("folder", width=200, stretch=True)
        self.files.column("size", width=96)
        self.files.tag_configure("dim", foreground="#8a8a8a")
        self.files.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.files.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.files.configure(yscrollcommand=sb.set)
        self.empty = ttk.Label(box, text="Drop files here, or click “Add files...”",
                               foreground="#8a8a8a", font=("Segoe UI", 11))
        self.files.bind("<Delete>", lambda e: self.remove_selected())
        self.files.bind("<ButtonPress-1>", self.drag_start)
        self.files.bind("<B1-Motion>", self.drag_move)
        self.files.bind("<Double-1>", self.open_file)

        self.opts = ttk.LabelFrame(main, text="Options", padding=(12, 8))
        self.opts.grid(row=4, column=0, sticky="ew", pady=(12, 0))

        # ---- bottom bar ------------------------------------------------------
        ttk.Separator(root).grid(row=1, column=0, columnspan=2, sticky="ew")
        foot = ttk.Frame(root, padding=(20, 10))
        foot.grid(row=2, column=0, columnspan=2, sticky="ew")
        foot.columnconfigure(1, weight=1)
        self.progress = ttk.Progressbar(foot, mode="indeterminate", length=140)
        self.status = ttk.Label(foot, text="")
        self.status.grid(row=0, column=1, sticky="w")
        self.open_btn = ttk.Button(foot, text="Open folder", command=self.open_folder)
        self.run_btn = ttk.Button(foot, text="Run", style="Accent.TButton", command=self.start, width=16)
        self.run_btn.grid(row=0, column=3, sticky="e")

        # drag & drop from Explorer
        if hasattr(root, "drop_target_register"):
            from tkinterdnd2 import DND_FILES

            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", lambda e: self.add(root.tk.splitlist(e.data)))
        root.bind("<Control-o>", lambda e: self.add_dialog())
        root.bind("<Return>", lambda e: self.start())

        tool = ALIASES.get(tool, tool)
        if tool not in TOOL_INFO:
            exts = {os.path.splitext(f)[1].lower() for f in files}
            tool = "images-to-pdf" if exts and exts <= IMG else "merge"
        self.tool = None
        self.add(files)
        self.nav.selection_set(tool)
        self.select_tool(tool)
        root.after(50, self.poll)
        # Merge started with a single file: go straight to picking the others.
        if tool == "merge" and len(self.all_files()) == 1:
            root.after(400, lambda: self.add_dialog(os.path.dirname(self.all_files()[0])))

    # ---- tools & options ---------------------------------------------------
    def on_nav(self, _e=None):
        sel = self.nav.selection()
        if not sel:
            return
        if sel[0] not in TOOL_INFO:  # group heading: keep the previous tool
            if self.tool:
                self.nav.selection_set(self.tool)
            return
        if sel[0] != self.tool:
            self.select_tool(sel[0])

    def select_tool(self, key):
        self.tool = key
        _, title, desc, accepts, button = TOOL_INFO[key]
        self.title.config(text=title)
        self.desc.config(text=desc)
        self.run_btn.config(text=button)
        for w in self.opts.winfo_children():
            w.destroy()
        self.vars = {}
        getattr(self, "opts_" + key.replace("-", "_"), self.opts_none)()
        self.open_btn.grid_forget()
        self.set_status("")
        self.refresh_tags()

    def radio_row(self, label, name, choices, default):
        row = ttk.Frame(self.opts)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, width=14).pack(side="left")
        v = self.vars[name] = tk.StringVar(value=default)
        for value, text in choices:
            ttk.Radiobutton(row, text=text, value=value, variable=v).pack(side="left", padx=(0, 14))

    def entry_row(self, label, name, default="", secret=False, hint=""):
        row = ttk.Frame(self.opts)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, width=14).pack(side="left")
        v = self.vars[name] = tk.StringVar(value=default)
        e = ttk.Entry(row, textvariable=v, show="•" if secret else "", width=32)
        e.pack(side="left")
        if hint:
            ttk.Label(row, text=hint, foreground="#8a8a8a").pack(side="left", padx=10)
        return e

    def opts_none(self):
        ttk.Label(self.opts, text="No options needed. Results are saved next to the original files.",
                  foreground="#8a8a8a").pack(anchor="w")

    def opts_merge(self):
        self.entry_row("Output name", "name", "merged", hint=".pdf - saved next to the first file")

    def opts_images_to_pdf(self):
        self.entry_row("Output name", "name", "images", hint=".pdf - saved next to the first image")

    def opts_extract_pages(self):
        self.entry_row("Pages", "pages", hint="e.g. 1-3, 5, 8-").focus_set()

    opts_remove_pages = opts_extract_pages

    def opts_rotate(self):
        self.radio_row("Direction", "dir", [("rotate-right", "Right 90°"),
                                            ("rotate-left", "Left 90°"),
                                            ("rotate-180", "180°")], "rotate-right")

    def opts_compress(self):
        self.radio_row("Level", "level", [("compress", "Recommended (150 dpi)"),
                                          ("compress-strong", "Strong (96 dpi)")], "compress")

    def opts_to_image(self):
        self.radio_row("Format", "fmt", [("to-jpg", "JPG"), ("to-png", "PNG")], "to-jpg")
        self.radio_row("Quality", "dpi", [("96", "Screen (96 dpi)"), ("150", "Normal (150 dpi)"),
                                          ("300", "Print (300 dpi)")], "150")

    def opts_watermark(self):
        self.entry_row("Text", "text", "CONFIDENTIAL").focus_set()

    def opts_protect(self):
        self.entry_row("Password", "pw", secret=True).focus_set()
        self.entry_row("Confirm", "pw2", secret=True)

    def options(self):
        """-> (command, ctx). Raises ValueError with a friendly message."""
        v = {k: x.get().strip() for k, x in self.vars.items()}
        ctx = {"pw": [], "keep_order": True}
        cmd = self.tool
        files = self.valid_files()
        if self.tool in ("merge", "images-to-pdf"):
            name = v["name"] or ("merged" if self.tool == "merge" else "images")
            if not name.lower().endswith(".pdf"):
                name += ".pdf"
            if any(c in name for c in '\\/:*?"<>|'):
                raise ValueError("The output name can't contain \\ / : * ? \" < > |")
            if files:
                ctx["output"] = os.path.join(os.path.dirname(files[0]), name)
        elif self.tool in ("extract-pages", "remove-pages"):
            if not v["pages"]:
                raise ValueError("Type the pages, for example 1-3, 5")
            ctx["pages"] = v["pages"]
        elif self.tool == "rotate":
            cmd = v["dir"]
        elif self.tool == "compress":
            cmd = v["level"]
        elif self.tool == "to-image":
            cmd, ctx["dpi"] = v["fmt"], int(v["dpi"])
        elif self.tool == "watermark":
            if not v["text"]:
                raise ValueError("Type the watermark text.")
            ctx["text"] = v["text"]
        elif self.tool == "protect":
            if not self.vars["pw"].get():
                raise ValueError("Type a password.")
            if self.vars["pw"].get() != self.vars["pw2"].get():
                raise ValueError("The two passwords don't match.")
            ctx["password"] = self.vars["pw"].get()
        return cmd, ctx

    # ---- file list ---------------------------------------------------------
    def accepts(self, path):
        return os.path.splitext(path)[1].lower() in TOOL_INFO[self.tool][3] if self.tool else True

    def all_files(self):
        return list(self.files.get_children())

    def valid_files(self):
        return [f for f in self.all_files() if self.accepts(f)]

    def add(self, paths):
        if self.busy:
            return
        added = skipped = 0
        for p in paths:
            p = os.path.abspath(p)
            if os.path.isdir(p):
                inner = sorted((os.path.join(p, n) for n in os.listdir(p)), key=core.natural_key)
                paths_in = [q for q in inner if os.path.splitext(q)[1].lower() in PDF | IMG]
                self.add(paths_in)
                continue
            ext = os.path.splitext(p)[1].lower()
            if ext not in PDF | IMG or not os.path.isfile(p):
                skipped += 1
                continue
            if self.files.exists(p):
                continue
            self.files.insert("", "end", iid=p, text=os.path.basename(p),
                              values=(self.pages_of(p), core.human(os.path.getsize(p)),
                                      "    " + os.path.dirname(p)))
            added += 1
        self.refresh_tags()
        if skipped:
            self.set_status(f"Skipped {skipped} item{'s' * (skipped > 1)} that aren't PDFs or images.")

    def pages_of(self, p):
        if os.path.splitext(p)[1].lower() in IMG:
            return "1"
        try:
            import pymupdf

            doc = pymupdf.open(p)
            n = "\U0001F512" if doc.needs_pass else str(doc.page_count)
            doc.close()
            return n
        except Exception:
            return "?"

    def refresh_tags(self):
        for iid in self.all_files():
            self.files.item(iid, tags=() if self.accepts(iid) else ("dim",))
        if self.all_files():
            self.empty.place_forget()
        else:
            self.empty.place(in_=self.files, relx=0.5, rely=0.5, anchor="center")
        n = len(self.valid_files())
        extra = len(self.all_files()) - n
        if self.tool and not self.busy:
            note = f"{n} file{'s' * (n != 1)}"
            if extra:
                note += f" ({extra} greyed out: not used by this tool)"
            self.set_status(note if self.all_files() else "")

    def remove_selected(self):
        if not self.busy:
            self.files.delete(*self.files.selection())
            self.refresh_tags()

    def clear(self):
        if not self.busy:
            self.files.delete(*self.all_files())
            self.refresh_tags()

    def move(self, step):
        sel = self.files.selection()
        items = sel if step < 0 else reversed(sel)
        for iid in items:
            i = self.files.index(iid) + step
            if 0 <= i < len(self.all_files()):
                self.files.move(iid, "", i)

    def sort_files(self):
        for i, iid in enumerate(sorted(self.all_files(), key=core.natural_key)):
            self.files.move(iid, "", i)

    def drag_start(self, e):
        self._drag = self.files.identify_row(e.y)

    def drag_move(self, e):
        src = getattr(self, "_drag", None)
        dst = self.files.identify_row(e.y)
        if src and dst and src != dst and len(self.files.selection()) <= 1:
            self.files.move(src, "", self.files.index(dst))

    def open_file(self, e):
        iid = self.files.identify_row(e.y)
        if iid:
            os.startfile(iid)

    def add_dialog(self, folder=None):
        types = [("PDF and images", "*.pdf *.jpg *.jpeg *.png *.bmp *.gif *.tif *.tiff *.webp"),
                 ("PDF", "*.pdf"), ("All files", "*.*")]
        if not folder and self.all_files():
            folder = os.path.dirname(self.all_files()[-1])
        paths = filedialog.askopenfilenames(parent=self.root, title="Add files", filetypes=types,
                                            initialdir=folder or os.path.expanduser("~"))
        self.add(paths)

    # ---- running -----------------------------------------------------------
    def set_status(self, text):
        self.status.config(text=text)

    def start(self):
        if self.busy:
            return
        files = self.valid_files()
        if not files:
            messagebox.showinfo("PDF Tools", "Add some files first.", parent=self.root)
            return
        if self.tool == "merge" and len(files) < 2:
            messagebox.showinfo("PDF Tools", "Add at least one more file to merge with.", parent=self.root)
            self.add_dialog()
            return
        try:
            cmd, ctx = self.options()
        except ValueError as e:
            messagebox.showwarning("PDF Tools", str(e), parent=self.root)
            return
        self.last_folder = os.path.dirname(ctx.get("output") or files[0])
        self.set_busy(True)
        threading.Thread(target=self.work, args=(cmd, files, ctx), daemon=True).start()

    def work(self, cmd, files, ctx):
        try:
            msg = core.COMMANDS[cmd](files, Bridge(self.q), ctx)
            self.q.put(("done", msg))
        except core.Cancelled:
            self.q.put(("cancel", None))
        except Exception as e:
            log = os.path.join(core.tempfile.gettempdir(), core.APP, "last_error.txt")
            os.makedirs(os.path.dirname(log), exist_ok=True)
            with open(log, "w", encoding="utf-8") as fh:
                fh.write(traceback.format_exc())
            self.q.put(("error", str(e) or e.__class__.__name__))

    def set_busy(self, busy):
        self.busy = busy
        self.open_btn.grid_forget()
        if busy:
            self.run_btn.state(["disabled"])
            self.add_btn.state(["disabled"])
            self.progress.grid(row=0, column=0, sticky="w", padx=(0, 12))
            self.progress.start(12)
            self.set_status("Working...")
        else:
            self.run_btn.state(["!disabled"])
            self.add_btn.state(["!disabled"])
            self.progress.stop()
            self.progress.grid_forget()

    def poll(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind == "status":
                    self.set_status(data)
                elif kind == "ask":
                    title, prompt, secret, box = data
                    box["value"] = simpledialog.askstring(title, prompt, parent=self.root,
                                                          show="•" if secret else None)
                    box["ev"].set()
                elif kind == "done":
                    self.set_busy(False)
                    self.set_status("✔ " + data.replace("\n", "   "))
                    self.open_btn.grid(row=0, column=2, sticky="e", padx=(0, 8))
                    for iid in self.all_files():  # refresh sizes / page counts
                        if os.path.exists(iid):
                            self.files.set(iid, "size", core.human(os.path.getsize(iid)))
                elif kind == "cancel":
                    self.set_busy(False)
                    self.set_status("Cancelled.")
                elif kind == "error":
                    self.set_busy(False)
                    self.set_status("")
                    messagebox.showerror("PDF Tools", data, parent=self.root)
        except queue.Empty:
            pass
        self.root.after(50, self.poll)

    def open_folder(self):
        if self.last_folder and os.path.isdir(self.last_folder):
            subprocess.Popen(["explorer", self.last_folder])


def run(files=(), tool=None):
    prepare_process()
    try:
        from tkinterdnd2 import TkinterDnD

        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    root.withdraw()
    dark = system_uses_dark()
    try:
        import sv_ttk

        sv_ttk.set_theme("dark" if dark else "light")
    except Exception:
        ttk.Style().theme_use("vista")
    ico = os.path.join(HERE, "pdftools.ico")
    if os.path.exists(ico):
        root.iconbitmap(default=ico)
    App(root, list(files or []), tool)
    w, h = 980, 660
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    dark_title_bar(root, dark)
    root.deiconify()
    root.lift()
    root.focus_force()
    root.mainloop()
    return 0


if __name__ == "__main__":
    import sys

    run(sys.argv[1:])
