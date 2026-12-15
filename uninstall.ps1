# Removes the PdfTools right-click entries and its folder.
$hkcu = [Microsoft.Win32.Registry]::CurrentUser
$hkcu.DeleteSubKeyTree('Software\Classes\SystemFileAssociations\.pdf\shell\PdfTools', $false)
foreach ($ext in '.jpg', '.jpeg', '.png', '.bmp', '.gif', '.tif', '.tiff', '.webp') {
    $hkcu.DeleteSubKeyTree("Software\Classes\SystemFileAssociations\$ext\shell\PdfToolsImg", $false)
}
Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'PDF Tools.lnk') -ErrorAction SilentlyContinue
Set-Location $env:TEMP
Remove-Item -Recurse -Force (Join-Path $env:LOCALAPPDATA 'PdfTools') -ErrorAction SilentlyContinue
Write-Host 'PdfTools removed.'
