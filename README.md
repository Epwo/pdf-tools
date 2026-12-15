# PDF Tools

Local, fast PDF tools for Windows, right in the Explorer right-click menu: an offline alternative to online PDF sites. Your files never leave your computer.

- **No background process.** Each action starts a short process that exits as soon as it's done: no tray icon, no service, no Electron.
- **Fast.** Built on [PyMuPDF](https://pymupdf.readthedocs.io/) (the MuPDF C engine). Most actions finish in well under a second.
- **Simple window when you need one.** A Windows 11-style app (light/dark) for merging in a custom order, page ranges, watermarks and passwords.

## Features

| Right-click a PDF → **PDF Tools** | |
|---|---|
| Open in PDF Tools... | Opens the app with the selected files |
| Merge PDFs... | Merges the selected files (opens the app to pick more if only one is selected) |
| Compress / Compress (strong) | Recompresses images to 150 / 96 dpi, subsets fonts, cleans up |
| Split into single pages | One PDF per page, in a new folder |
| Extract pages... / Remove pages... | Page ranges like `1-3, 5, 8-` |
| Rotate right / left / 180 | |
| Convert to JPG / PNG / Word | Word conversion uses [pdf2docx](https://github.com/ArtifexSoftware/pdf2docx) |
| Extract images | Saves embedded pictures |
| Add page numbers / Add watermark... | Handles rotated pages |
| Protect with password... / Remove password | AES-256 |

Right-click images (jpg, png, webp, bmp, gif, tiff) → **Convert to PDF**: all selected images become one PDF, one A4 page each, with phone-photo rotation (EXIF) applied.

Results are saved next to the original (`report_compressed.pdf`, `report_pages\`, …). Originals are never overwritten. Selecting many files works: Explorer starts one process per file, and the first one collects the others and handles the whole batch.

## Install

Requires Windows 10/11. No admin rights needed: everything installs for the current user only.

```powershell
git clone https://github.com/Epwo/pdf-tools.git
cd pdf-tools
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer:

1. installs Python 3.12 with `winget` if it isn't already there,
2. creates a private virtual environment in `%LOCALAPPDATA%\PdfTools` with PyMuPDF, Pillow, pdf2docx, sv-ttk and tkinterdnd2,
3. adds the right-click entries (under `HKCU\Software\Classes\SystemFileAssociations`) and a **PDF Tools** Start menu shortcut.

Run it again after pulling updates. On Windows 11 the entries are under **Show more options** (or Shift+right-click).

### Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\PdfTools\uninstall.ps1"
```

## Command line

```powershell
$py = "$env:LOCALAPPDATA\PdfTools\venv\Scripts\python.exe"
& $py "$env:LOCALAPPDATA\PdfTools\pdftools.py" compress report.pdf --quiet
& $py "$env:LOCALAPPDATA\PdfTools\pdftools.py" extract-pages report.pdf --answer=1-3 --quiet
& $py "$env:LOCALAPPDATA\PdfTools\pdftools.py" app --tool=merge a.pdf b.pdf
```

`--quiet` shows no windows; `--answer=` supplies prompts (page ranges, text, passwords) in order.

## Files

- `pdftools.py`: all PDF operations, the multi-select batching, and the small progress notification
- `gui.py`: the app window
- `install.ps1` / `uninstall.ps1`

## License

AGPL-3.0, because PyMuPDF is AGPL-licensed.
