"""PdfTools - local iLovePDF-style tools, driven from the Windows right-click menu.

Usage:  pythonw pdftools.py <command> <file> [<file> ...]

Explorer starts one process per selected file. The first process becomes the
"leader": it waits a moment, collects the paths of the others from a tiny queue
folder, and does the whole batch at once (so Merge works on multi-select).
Nothing stays running afterwards.
"""
import ctypes
import os
import re
import sys
import tempfile
import time
import traceback
import uuid

APP = "PdfTools"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp"}

# --------------------------------------------------------------------------- #
# Multi-select aggregation
# --------------------------------------------------------------------------- #
_k32 = ctypes.windll.kernel32 if os.name == "nt" else None
ERROR_ALREADY_EXISTS = 183


def _queue_dir(cmd):
    d = os.path.join(tempfile.gettempdir(), APP, cmd)
    os.makedirs(d, exist_ok=True)
    return d


def _drain(qdir):
    paths = []
    for name in os.listdir(qdir):
        f = os.path.join(qdir, name)
        try:
            with open(f, encoding="utf-8") as fh:
                p = fh.read().strip()
            os.remove(f)
        except OSError:
            continue
        if p:
            paths.append(p)
    return paths


def collect_batch(cmd, my_paths):
    """Return all paths for this command if we are the leader, else None."""
    if _k32 is None:
        return my_paths
    qdir = _queue_dir(cmd)
    now = time.time()
    for name in os.listdir(qdir):  # clear leftovers from crashed runs
        f = os.path.join(qdir, name)
        try:
            if now - os.path.getmtime(f) > 60:
                os.remove(f)
        except OSError:
            pass
    # Write our entry BEFORE looking at the mutex, so a leader that releases
    # the mutex and rescans is guaranteed to see it.
    for p in my_paths:
        with open(os.path.join(qdir, uuid.uuid4().hex), "w", encoding="utf-8") as fh:
            fh.write(os.path.abspath(p))

    _k32.CreateMutexW.restype = ctypes.c_void_p
    batch = []
    while True:
        h = _k32.CreateMutexW(None, False, f"Local\\{APP}_{cmd}")
        if _k32.GetLastError() == ERROR_ALREADY_EXISTS:
            _k32.CloseHandle(ctypes.c_void_p(h))
            return batch or None  # someone else is the leader
        # We are the leader: wait until no new entries arrive for a moment.
        last, stable_since, start = -1, time.time(), time.time()
        while True:
            n = len(os.listdir(qdir))
            if n != last:
                last, stable_since = n, time.time()
            if time.time() - stable_since > 0.35 or time.time() - start > 5:
                break
            time.sleep(0.05)
        batch += _drain(qdir)
        _k32.CloseHandle(ctypes.c_void_p(h))
        time.sleep(0.05)
        if not os.listdir(qdir):
            break
    # de-duplicate, keep order
    seen, out = set(), []
    for p in batch:
        k = os.path.normcase(p)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


# --------------------------------------------------------------------------- #
# Small UI helpers (tkinter is imported lazily: it is only needed for dialogs)
# --------------------------------------------------------------------------- #
class Status:
    """Tiny borderless window in the bottom-right corner showing progress."""

    def __init__(self):
        import tkinter as tk

        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = None

    def show(self, text):
        tk = self.tk
        if self.win is None:
            w = self.win = tk.Toplevel(self.root)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            w.configure(bg="#1f2430")
            self.label = tk.Label(w, text="", fg="#e6e6e6", bg="#1f2430",
                                  font=("Segoe UI", 10), padx=16, pady=12,
                                  justify="left", wraplength=380)
            self.label.pack()
        self.label.config(text=text)
        self.win.update_idletasks()
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        ww, wh = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        self.win.geometry(f"+{sw - ww - 24}+{sh - wh - 72}")
        self.root.update()

    def finish(self, text, seconds=2.5):
        self.show(text)
        self.root.after(int(seconds * 1000), self.root.destroy)
        self.win.bind("<Button-1>", lambda e: self.root.destroy())
        self.root.mainloop()

    def ask(self, title, prompt, secret=False):
        from tkinter import simpledialog

        if self.win is not None:
            self.win.withdraw()
        v = simpledialog.askstring(title, prompt, parent=self.root,
                                   show="*" if secret else None)
        if self.win is not None:
            self.win.deiconify()
        return v

    def error(self, title, text):
        from tkinter import messagebox

        if self.win is not None:
            self.win.withdraw()
        messagebox.showerror(title, text, parent=self.root)

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- #
# Generic helpers
# --------------------------------------------------------------------------- #
def natural_key(p):
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r"(\d+)", os.path.basename(p))]


def unique(path):
    """Return path, or 'name (2).ext' etc. if it already exists."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{base} ({i}){ext}"):
        i += 1
    return f"{base} ({i}){ext}"


def out_path(src, suffix, ext=".pdf"):
    base = os.path.splitext(src)[0]
    return unique(f"{base}_{suffix}{ext}")


def out_dir(src, suffix):
    d = unique(os.path.splitext(src)[0] + "_" + suffix)
    os.makedirs(d)
    return d


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def parse_ranges(text, count):
    """'1-3, 5, 8-' -> zero-based page indexes (in the order written)."""
    pages = []
    for part in re.split(r"[,;\s]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)\s*-\s*(\d*)", part)
        if m:
            a = int(m.group(1)) if m.group(1) else 1
            b = int(m.group(2)) if m.group(2) else count
        elif part.isdigit():
            a = b = int(part)
        else:
            raise ValueError(f"Can't read page range '{part}'")
        if a < 1 or b > count or a > b:
            raise ValueError(f"Range '{part}' is outside 1-{count}")
        pages.extend(range(a - 1, b))
    if not pages:
        raise ValueError("No pages given")
    return pages


def open_pdf(path, ui, passwords):
    import pymupdf

    doc = pymupdf.open(path)
    if doc.needs_pass:
        for pw in passwords:  # try passwords already typed in this batch
            if doc.authenticate(pw):
                return doc
        while True:
            pw = ui.ask("Password", f"{os.path.basename(path)} is protected.\nPassword:", secret=True)
            if pw is None:
                raise Cancelled()
            if doc.authenticate(pw):
                passwords.append(pw)
                return doc
    return doc


def save_pdf(doc, path, **kw):
    opts = dict(garbage=3, deflate=True)
    opts.update(kw)
    doc.save(path, **opts)


def text_at(page, visible_point, text, fontsize, color, opacity=1.0, angle=0):
    """Insert text at a point given in *visible* (rotated) coordinates."""
    import pymupdf

    p = pymupdf.Point(visible_point) * page.derotation_matrix
    morph = None
    if angle:
        morph = (p, pymupdf.Matrix(angle))
    page.insert_text(p, text, fontsize=fontsize, fontname="helv", color=color,
                     fill_opacity=opacity, rotate=page.rotation, morph=morph)


# --------------------------------------------------------------------------- #
# Commands. Each takes (files, ui, ctx) and returns a short summary string.
# --------------------------------------------------------------------------- #
def cmd_merge(files, ui, ctx):
    import pymupdf

    if not ctx.get("keep_order"):
        files = sorted(files, key=natural_key)
    if len(files) < 2:
        raise ValueError("Select at least 2 PDF files to merge.")
    out = pymupdf.open()
    for i, f in enumerate(files, 1):
        ui.show(f"Merging {i}/{len(files)}\n{os.path.basename(f)}")
        if os.path.splitext(f)[1].lower() in IMAGE_EXTS:
            add_image_page(out, f)
        else:
            out.insert_pdf(open_pdf(f, ui, ctx["pw"]))
    dest = unique(ctx.get("output") or os.path.join(os.path.dirname(files[0]), "merged.pdf"))
    save_pdf(out, dest, garbage=4)
    return f"Merged {len(files)} files into {os.path.basename(dest)}"


def _compress(level):
    dpi, quality = {"normal": (150, 75), "strong": (96, 55)}[level]

    def run(files, ui, ctx):
        results = []
        for i, f in enumerate(files, 1):
            ui.show(f"Compressing {i}/{len(files)}\n{os.path.basename(f)}")
            doc = open_pdf(f, ui, ctx["pw"])
            try:
                doc.rewrite_images(dpi_threshold=int(dpi * 1.3), dpi_target=dpi,
                                   quality=quality, lossy=True, lossless=True,
                                   bitonal=False, color=True, gray=True)
            except Exception:
                pass  # some images can't be recompressed; still do the rest
            try:
                doc.subset_fonts()
            except Exception:
                pass
            dest = out_path(f, "compressed")
            save_pdf(doc, dest, garbage=4, clean=True, deflate_images=True,
                     deflate_fonts=True, use_objstms=1)
            before, after = os.path.getsize(f), os.path.getsize(dest)
            if after >= before:
                os.remove(dest)
                results.append(f"{os.path.basename(f)}: already optimal")
            else:
                pct = (1 - after / before) * 100
                pct = f"{pct:.1f}" if pct > 99 else f"{pct:.0f}"
                results.append(f"{os.path.basename(f)}: {human(before)} -> {human(after)} (-{pct}%)")
        return "\n".join(results)

    return run


def cmd_split(files, ui, ctx):
    import pymupdf

    total = 0
    for f in files:
        doc = open_pdf(f, ui, ctx["pw"])
        d = out_dir(f, "pages")
        stem = os.path.splitext(os.path.basename(f))[0]
        width = max(3, len(str(doc.page_count)))
        for i in range(doc.page_count):
            if i % 10 == 0:
                ui.show(f"Splitting {os.path.basename(f)}\npage {i + 1}/{doc.page_count}")
            one = pymupdf.open()
            one.insert_pdf(doc, from_page=i, to_page=i)
            save_pdf(one, os.path.join(d, f"{stem}_p{i + 1:0{width}d}.pdf"))
        total += doc.page_count
    return f"Split into {total} single-page PDFs"


def _pick_pages(keep):
    def run(files, ui, ctx):
        import pymupdf

        verb = "keep" if keep else "remove"
        spec = ctx.get("pages") or ui.ask("Pages", f"Pages to {verb} (e.g. 1-3, 5, 8-):")
        if not spec:
            raise Cancelled()
        n = 0
        for f in files:
            doc = open_pdf(f, ui, ctx["pw"])
            pages = parse_ranges(spec, doc.page_count)
            if keep:
                out = pymupdf.open()
                for p in pages:
                    out.insert_pdf(doc, from_page=p, to_page=p)
                save_pdf(out, out_path(f, "extract"), garbage=4)
            else:
                doc.delete_pages(sorted(set(pages)))
                if doc.page_count == 0:
                    raise ValueError("That would remove every page.")
                save_pdf(doc, out_path(f, "edited"), garbage=4)
            n += 1
        return f"Done ({n} file{'s' * (n > 1)})"

    return run


def _rotate(deg):
    def run(files, ui, ctx):
        for f in files:
            doc = open_pdf(f, ui, ctx["pw"])
            for page in doc:
                page.set_rotation((page.rotation + deg) % 360)
            save_pdf(doc, out_path(f, "rotated"))
        return f"Rotated {len(files)} file{'s' * (len(files) > 1)}"

    return run


def _to_image(fmt):
    def run(files, ui, ctx):
        dpi = ctx.get("dpi", 150)
        count = 0
        for f in files:
            doc = open_pdf(f, ui, ctx["pw"])
            stem = os.path.splitext(os.path.basename(f))[0]
            if doc.page_count == 1:
                targets = [out_path(f, "page1", "." + fmt)]
            else:
                d = out_dir(f, fmt)
                width = max(3, len(str(doc.page_count)))
                targets = [os.path.join(d, f"{stem}_p{i + 1:0{width}d}.{fmt}")
                           for i in range(doc.page_count)]
            for i, page in enumerate(doc):
                ui.show(f"Rendering {os.path.basename(f)}\npage {i + 1}/{doc.page_count}")
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                if fmt == "jpg":
                    pix.save(targets[i], jpg_quality=90)
                else:
                    pix.save(targets[i])
                count += 1
        return f"Saved {count} {fmt.upper()} image{'s' * (count > 1)}"

    return run


def cmd_extract_images(files, ui, ctx):
    count = 0
    for f in files:
        doc = open_pdf(f, ui, ctx["pw"])
        d = out_dir(f, "images")
        seen = set()
        for pno, page in enumerate(doc, 1):
            for img in page.get_images(full=True):
                xref = img[0]
                if xref in seen:
                    continue
                seen.add(xref)
                info = doc.extract_image(xref)
                if not info or info.get("width", 0) < 32 or info.get("height", 0) < 32:
                    continue  # skip tiny decorations
                count += 1
                with open(os.path.join(d, f"p{pno:03d}_{count:03d}.{info['ext']}"), "wb") as fh:
                    fh.write(info["image"])
        if not os.listdir(d):
            os.rmdir(d)
    return f"Extracted {count} image{'s' * (count != 1)}"


def cmd_to_word(files, ui, ctx):
    from pdf2docx import Converter
    import logging

    logging.disable(logging.CRITICAL)
    for i, f in enumerate(files, 1):
        ui.show(f"Converting to Word {i}/{len(files)}\n{os.path.basename(f)}\n(this can take a while)")
        doc = open_pdf(f, ui, ctx["pw"])  # prompts for a password if needed
        pw = ctx["pw"][-1] if doc.is_encrypted and ctx["pw"] else None
        doc.close()
        cv = Converter(f, password=pw)
        try:
            cv.convert(unique(os.path.splitext(f)[0] + ".docx"))
        finally:
            cv.close()
    return f"Converted {len(files)} file{'s' * (len(files) > 1)} to Word"


def cmd_page_numbers(files, ui, ctx):
    import pymupdf

    for f in files:
        doc = open_pdf(f, ui, ctx["pw"])
        n = doc.page_count
        for i, page in enumerate(doc, 1):
            txt = f"{i} / {n}"
            w = pymupdf.get_text_length(txt, fontname="helv", fontsize=10)
            r = page.rect  # visible rectangle (rotation applied)
            text_at(page, (r.width / 2 - w / 2, r.height - 20), txt, 10, (0.2, 0.2, 0.2))
        save_pdf(doc, out_path(f, "numbered"))
    return f"Numbered {len(files)} file{'s' * (len(files) > 1)}"


def cmd_watermark(files, ui, ctx):
    import math
    import pymupdf

    text = ctx.get("text") or ui.ask("Watermark", "Watermark text:")
    if not text:
        raise Cancelled()
    for f in files:
        doc = open_pdf(f, ui, ctx["pw"])
        for page in doc:
            r = page.rect
            diag = math.hypot(r.width, r.height)
            size = max(12, min(120, diag * 0.7 / max(1, pymupdf.get_text_length(text, "helv", 1))))
            w = pymupdf.get_text_length(text, "helv", size)
            ang = math.degrees(math.atan2(r.height, r.width))
            # text runs bottom-left -> top-right, centred on the page
            c, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))
            cx, cy = r.width / 2, r.height / 2
            half_h = size * 0.35  # drop the baseline so the glyphs' middle is on the diagonal
            start = (cx - c * w / 2 + s * half_h, cy + s * w / 2 + c * half_h)
            text_at(page, start, text, size, (0.5, 0.5, 0.5), opacity=0.25, angle=ang)
        save_pdf(doc, out_path(f, "watermarked"))
    return f"Watermarked {len(files)} file{'s' * (len(files) > 1)}"


def cmd_protect(files, ui, ctx):
    import pymupdf

    pw = ctx.get("password")
    if not pw:
        pw = ui.ask("Protect PDF", "New password:", secret=True)
        if not pw:
            raise Cancelled()
        if ui.ask("Protect PDF", "Type the password again:", secret=True) != pw:
            raise ValueError("Passwords didn't match. Nothing was changed.")
    for f in files:
        doc = open_pdf(f, ui, ctx["pw"])
        save_pdf(doc, out_path(f, "protected"), encryption=pymupdf.PDF_ENCRYPT_AES_256,
                 owner_pw=pw, user_pw=pw, permissions=-1)
    return f"Protected {len(files)} file{'s' * (len(files) > 1)} (AES-256)"


def cmd_unlock(files, ui, ctx):
    import pymupdf

    for f in files:
        doc = open_pdf(f, ui, ctx["pw"])
        save_pdf(doc, out_path(f, "unlocked"), encryption=pymupdf.PDF_ENCRYPT_NONE)
    return f"Unlocked {len(files)} file{'s' * (len(files) > 1)}"


# --- images -> PDF --------------------------------------------------------- #
A4 = (595.28, 841.89)


def _image_bytes(path):
    """Image bytes MuPDF can embed, with EXIF rotation applied."""
    from PIL import Image, ImageOps
    import io

    with Image.open(path) as im:
        orient = im.getexif().get(0x0112, 1)
        fmt = im.format
        if orient == 1 and fmt in ("JPEG", "PNG"):
            with open(path, "rb") as fh:
                return fh.read(), im.size
        im = ImageOps.exif_transpose(im)
        if getattr(im, "n_frames", 1) > 1:
            im.seek(0)
        buf = io.BytesIO()
        if im.mode in ("RGBA", "LA", "P"):
            im.save(buf, "PNG")
        else:
            im.convert("RGB").save(buf, "JPEG", quality=92)
        return buf.getvalue(), im.size


def add_image_page(doc, path):
    import pymupdf

    data, (w, h) = _image_bytes(path)
    pw, ph = A4 if h >= w else (A4[1], A4[0])
    page = doc.new_page(width=pw, height=ph)
    margin = 0
    page.insert_image(pymupdf.Rect(margin, margin, pw - margin, ph - margin),
                      stream=data, keep_proportion=True)


def cmd_images_to_pdf(files, ui, ctx):
    import pymupdf

    if not ctx.get("keep_order"):
        files = sorted(files, key=natural_key)
    doc = pymupdf.open()
    for i, f in enumerate(files, 1):
        ui.show(f"Adding image {i}/{len(files)}\n{os.path.basename(f)}")
        add_image_page(doc, f)
    if len(files) == 1:
        dest = unique(os.path.splitext(files[0])[0] + ".pdf")
    else:
        dest = unique(ctx.get("output") or os.path.join(os.path.dirname(files[0]), "images.pdf"))
    save_pdf(doc, dest, garbage=4)
    return f"Created {os.path.basename(dest)} ({len(files)} page{'s' * (len(files) > 1)})"


COMMANDS = {
    "compress": _compress("normal"),
    "compress-strong": _compress("strong"),
    "merge": cmd_merge,
    "split": cmd_split,
    "extract-pages": _pick_pages(keep=True),
    "remove-pages": _pick_pages(keep=False),
    "rotate-right": _rotate(90),
    "rotate-left": _rotate(270),
    "rotate-180": _rotate(180),
    "to-jpg": _to_image("jpg"),
    "to-png": _to_image("png"),
    "to-word": cmd_to_word,
    "extract-images": cmd_extract_images,
    "page-numbers": cmd_page_numbers,
    "watermark": cmd_watermark,
    "protect": cmd_protect,
    "unlock": cmd_unlock,
    "images-to-pdf": cmd_images_to_pdf,
}


# command -> app tool page, for commands that need the user to type something
NEEDS_INPUT = {
    "extract-pages": "extract-pages",
    "remove-pages": "remove-pages",
    "watermark": "watermark",
    "protect": "protect",
}


def make_icon(path):
    """Draw the app icon (red document with 'PDF') as a multi-size .ico."""
    from PIL import Image, ImageDraw, ImageFont

    s = 256
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((40, 12, 216, 244), radius=22, fill=(255, 255, 255, 255),
                        outline=(200, 200, 200, 255), width=4)
    d.polygon([(160, 12), (216, 68), (160, 68)], fill=(225, 225, 225, 255))
    d.rounded_rectangle((16, 120, 240, 206), radius=16, fill=(214, 48, 39, 255))
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 70)
    except OSError:
        font = ImageFont.load_default()
    d.text((128, 163), "PDF", fill="white", font=font, anchor="mm")
    im.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return 0


class NullUI:
    """Used with --quiet (tests / scripting): no windows at all."""

    def __init__(self, answers=()):
        self.answers = list(answers)

    def show(self, text):
        pass

    def ask(self, title, prompt, secret=False):
        return self.answers.pop(0) if self.answers else None

    def error(self, title, text):
        print(f"ERROR: {text}", file=sys.stderr)

    def finish(self, text, seconds=0):
        print(text)

    def close(self):
        pass


def main(argv):
    import warnings

    warnings.filterwarnings("ignore")
    quiet = "--quiet" in argv
    if quiet and sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    answers = [a.split("=", 1)[1] for a in argv if a.startswith("--answer=")]
    args = [a for a in argv if not a.startswith("--")]
    tool = next((a.split("=", 1)[1] for a in argv if a.startswith("--tool=")), None)
    if args and args[0] == "app":  # open the window, optionally with files / a tool
        files = args[1:]
        if files:
            files = collect_batch("app_" + (tool or ""), files)
            if files is None:
                return 0
        import gui

        return gui.run(files, tool)
    if args and args[0] == "make-icon":
        return make_icon(args[1])
    if len(args) < 2 or args[0] not in COMMANDS:
        print("usage: pdftools <command> <files...>\n       pdftools app [--tool=<tool>] [files...]\n"
              "commands: " + ", ".join(COMMANDS))
        return 2
    cmd, files = args[0], args[1:]
    if not quiet:
        files = collect_batch(cmd, files)
        if files is None:
            return 0  # another process is handling the batch
        # Tools that need more input open the app instead of asking in pop-ups.
        if cmd in NEEDS_INPUT or (cmd == "merge" and len(files) < 2):
            import gui

            return gui.run(files, NEEDS_INPUT.get(cmd, cmd))
    ui = NullUI(answers) if quiet else Status()
    try:
        msg = COMMANDS[cmd](files, ui, {"pw": []})
        ui.finish("✔ " + msg)
        return 0
    except Cancelled:
        ui.close()
        return 1
    except Exception as e:  # show the error instead of failing silently
        detail = str(e) or e.__class__.__name__
        log = os.path.join(tempfile.gettempdir(), APP, "last_error.txt")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "w", encoding="utf-8") as fh:
            fh.write(traceback.format_exc())
        ui.error(APP, f"{cmd} failed:\n\n{detail}\n\nDetails: {log}")
        ui.close()
        return 1


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # so 'import gui' works
    sys.exit(main(sys.argv[1:]))
