# PdfTools installer: private Python env + right-click menu (current user only, no admin needed).
# Re-run any time to update. Remove with uninstall.ps1.
$ErrorActionPreference = 'Stop'
$dest = Join-Path $env:LOCALAPPDATA 'PdfTools'
$src  = $PSScriptRoot

# 1. Find a real Python 3 (not the Microsoft Store stub)
$py = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "C:\Program Files\Python3*\python.exe" -ErrorAction SilentlyContinue |
      Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $py) {
    Write-Host 'Python not found, installing it with winget...'
    winget install --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
    $py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
}
Write-Host "Using $py"

# 2. Private virtual environment with the PDF libraries
New-Item -ItemType Directory -Force $dest | Out-Null
if (-not (Test-Path "$dest\venv\Scripts\pythonw.exe")) { & $py -m venv "$dest\venv" }
& "$dest\venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q --upgrade pymupdf pillow pdf2docx sv-ttk tkinterdnd2
if ($LASTEXITCODE) { throw 'pip install failed' }
foreach ($f in 'pdftools.py', 'gui.py', 'uninstall.ps1') { Copy-Item "$src\$f" "$dest\$f" -Force }
& "$dest\venv\Scripts\python.exe" "$dest\pdftools.py" make-icon "$dest\pdftools.ico"

# Start menu shortcut for the app
$lnk = Join-Path ([Environment]::GetFolderPath('Programs')) 'PDF Tools.lnk'
$sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$sc.TargetPath = "$dest\venv\Scripts\pythonw.exe"
$sc.Arguments = "`"$dest\pdftools.py`" app"
$sc.WorkingDirectory = $dest
$sc.IconLocation = "$dest\pdftools.ico"
$sc.Description = 'Merge, split, compress and convert PDFs locally'
$sc.Save()

# 3. Right-click menu entries
$pyw  = "$dest\venv\Scripts\pythonw.exe"
$tool = "$dest\pdftools.py"
$hkcu = [Microsoft.Win32.Registry]::CurrentUser
$SEP  = 0x20   # ECF_SEPARATORBEFORE

function Add-Verb($base, $key, $label, $cmd, $flags = 0, $icon = $null) {
    $k = $hkcu.CreateSubKey("$base\$key")
    $k.SetValue('MUIVerb', $label)
    $k.SetValue('MultiSelectModel', 'Player')   # allow more than 15 selected files
    if ($flags) { $k.SetValue('CommandFlags', $flags, 'DWord') }
    if ($icon)  { $k.SetValue('Icon', $icon) }
    $c = $k.CreateSubKey('command')
    $c.SetValue('', "`"$pyw`" `"$tool`" $cmd `"%1`"")
    $c.Close(); $k.Close()
}

# PDF files: "PDF Tools" submenu
$pdfRoot = 'Software\Classes\SystemFileAssociations\.pdf\shell\PdfTools'
$hkcu.DeleteSubKeyTree($pdfRoot, $false)
$k = $hkcu.CreateSubKey($pdfRoot)
$k.SetValue('MUIVerb', 'PDF Tools'); $k.SetValue('SubCommands', ''); $k.SetValue('Icon', "$dest\pdftools.ico")
$k.SetValue('MultiSelectModel', 'Player'); $k.Close()
$s = "$pdfRoot\shell"
Add-Verb $s '00app'            'Open in PDF Tools...'          'app'             0 "$dest\pdftools.ico"
Add-Verb $s '01merge'          'Merge PDFs...'                 'merge'           $SEP
Add-Verb $s '02compress'       'Compress'                      'compress'        $SEP
Add-Verb $s '03compressstrong' 'Compress (strong)'             'compress-strong'
Add-Verb $s '04split'          'Split into single pages'       'split'           $SEP
Add-Verb $s '05extract'        'Extract pages...'              'extract-pages'
Add-Verb $s '06remove'         'Remove pages...'               'remove-pages'
Add-Verb $s '07rotr'           'Rotate right'                  'rotate-right'    $SEP
Add-Verb $s '08rotl'           'Rotate left'                   'rotate-left'
Add-Verb $s '09rot180'         'Rotate 180'                    'rotate-180'
Add-Verb $s '10jpg'            'Convert to JPG'                'to-jpg'          $SEP
Add-Verb $s '11png'            'Convert to PNG'                'to-png'
Add-Verb $s '12word'           'Convert to Word'               'to-word'
Add-Verb $s '13images'         'Extract images'                'extract-images'
Add-Verb $s '14numbers'        'Add page numbers'              'page-numbers'    $SEP
Add-Verb $s '15watermark'      'Add watermark...'              'watermark'
Add-Verb $s '16protect'        'Protect with password...'      'protect'         $SEP
Add-Verb $s '17unlock'         'Remove password'               'unlock'

# Image files: "Convert to PDF" (multi-select = one PDF)
foreach ($ext in '.jpg', '.jpeg', '.png', '.bmp', '.gif', '.tif', '.tiff', '.webp') {
    $b = "Software\Classes\SystemFileAssociations\$ext\shell"
    $hkcu.DeleteSubKeyTree("$b\PdfToolsImg", $false)
    Add-Verb $b 'PdfToolsImg' 'Convert to PDF' 'images-to-pdf' 0 "$dest\pdftools.ico"
}

Write-Host ''
Write-Host "Installed to $dest" -ForegroundColor Green
Write-Host 'Right-click a PDF or image. On Windows 11 the entries are under "Show more options" (or Shift+right-click).'
