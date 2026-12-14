# One-time setup on Windows. Run from this folder:  powershell -ExecutionPolicy Bypass -File .\setup.ps1
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"  # Windows defaults to a Hebrew code page; the app is all UTF-8

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

Write-Host "== 1/5 Python 3.12" -ForegroundColor Cyan
py -3.12 --version 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
    Refresh-Path
}

Write-Host "== 2/5 FFmpeg" -ForegroundColor Cyan
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    Refresh-Path
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "FFmpeg installed but not on PATH yet: close this window, open a new one and run setup.ps1 again." -ForegroundColor Yellow
    exit 1
}

Write-Host "== 3/5 Python packages (a few minutes the first time)" -ForegroundColor Cyan
if (-not (Test-Path .venv)) { py -3.12 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip -q
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -q
if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed (see above)" -ForegroundColor Red; exit 1 }

Write-Host "== 4/5 Face detection model" -ForegroundColor Cyan
$model = "models\blaze_face_short_range.tflite"
if (-not (Test-Path $model)) {
    Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite" -OutFile $model
}

Write-Host "== 5/5 Checks" -ForegroundColor Cyan
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\check_gemini.py
Write-Host "`nDone. To edit a folder of footage:  .\run.ps1 C:\path\to\footage" -ForegroundColor Green
