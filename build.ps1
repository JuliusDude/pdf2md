<#
.SYNOPSIS
  Builds the "PDF to Markdown" Windows desktop app.

.EXAMPLE
  .\build.ps1                         # folder build:   dist\PDF2MD\PDF2MD.exe
  .\build.ps1 -OneFile                # single file:    dist\PDF2MD.exe
  .\build.ps1 -Installer              # + setup file:   dist\PDF2MD-Setup-1.2.0.exe (needs Inno Setup 6)
  .\build.ps1 -OcrLangs eng           # bundle English only (default: eng, hin, kan)
  .\build.ps1 -OcrLangs none          # no OCR data (smaller download)
#>
param(
    [switch]$OneFile,
    [switch]$Installer,
    [string[]]$OcrLangs = @("eng", "hin", "kan")
)

$ErrorActionPreference = "Stop"
if ($Installer -and $OneFile) { throw "-Installer packages the folder build; run without -OneFile." }
Set-Location $PSScriptRoot
$AppName = "PDF2MD"
$Version = "1.2.0"

# 1. Isolated build environment -------------------------------------------
if (-not (Test-Path ".venv")) {
    Write-Host "Creating virtual environment..." -ForegroundColor Cyan
    py -3 -m venv .venv
    if ($LASTEXITCODE -ne 0) { python -m venv .venv }
}
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip --quiet
& $py -m pip install -r requirements.txt pyinstaller --quiet
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }

# 2. OCR language data ---------------------------------------------------
$ocrData = @()
if ($OcrLangs -notcontains "none") {
    New-Item -ItemType Directory -Force -Path "tessdata" | Out-Null
    foreach ($lang in $OcrLangs) {
        $target = "tessdata\$lang.traineddata"
        if (-not (Test-Path $target)) {
            Write-Host "Downloading OCR language '$lang'..." -ForegroundColor Cyan
            $url = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/923915d4ced2a7235221788285785a29c4a42d4a/$lang.traineddata"
            Invoke-WebRequest -Uri $url -OutFile $target -UseBasicParsing
        }
        $ocrData += @("--add-data", "$target;tessdata")
    }
}

# 3. Icon --------------------------------------------------------------------
& $py tools\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }

# 4. PyInstaller -------------------------------------------------------------
$piArgs = @(
    "--noconfirm", "--clean", "--windowed",
    "--name", $AppName,
    "--icon", "build\app.ico",
    "--additional-hooks-dir", "tools\hooks",
    "--exclude-module", "tkinter",
    "--exclude-module", "PySide6.QtNetwork",
    "--exclude-module", "PySide6.QtQml",
    "--exclude-module", "PySide6.QtQuick"
)
$piArgs += $ocrData
if ($OneFile) { $piArgs += "--onefile" }
$piArgs += "app.py"

Write-Host "Running PyInstaller..." -ForegroundColor Cyan
& $py -m PyInstaller @piArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$exe = if ($OneFile) { "dist\$AppName.exe" } else { "dist\$AppName\$AppName.exe" }
Write-Host "`nBuilt: $exe" -ForegroundColor Green

# 5. Optional installer (Inno Setup 6) ----------------------------------------
if ($Installer) {
    $iscc = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) {
        $iscc = (Get-Command ISCC.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    }
    if (-not $iscc) { throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php" }
    & $iscc "/DAppVersion=$Version" installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Installer build failed" }
    Write-Host "Built: dist\$AppName-Setup-$Version.exe" -ForegroundColor Green
}
