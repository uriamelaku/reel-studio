# Start the app: opens the editor in your browser. Keep this window open while using it.
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"  # Windows defaults to a Hebrew code page; the app is all UTF-8

# pick up programs installed after this window (or VS Code) was opened, e.g. FFmpeg from setup.ps1
$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
if (-not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    Write-Host "FFmpeg was not found. Run .\setup.ps1 again, then close and reopen VS Code." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host "Setup has not run yet. Run .\setup.ps1 first and wait until it prints Done." -ForegroundColor Red
    exit 1
}
.\.venv\Scripts\python.exe -c "import uvicorn, fastapi, google.genai, cv2, mediapipe, scenedetect" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "The Python packages are not installed (setup did not finish)." -ForegroundColor Red
    Write-Host "Run .\setup.ps1 again, wait until it prints Done, and send Claude any red error you see." -ForegroundColor Red
    exit 1
}

# the address of the real network card (the one with a router), not WSL/Hyper-V virtual adapters
$ip = (Get-NetIPConfiguration -ErrorAction SilentlyContinue |
       Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq "Up" } |
       Select-Object -First 1).IPv4Address.IPAddress
Write-Host ""
Write-Host "  On this computer:  http://localhost:8000" -ForegroundColor Green
if ($ip) { Write-Host "  On a phone (same Wi-Fi):  http://${ip}:8000" -ForegroundColor Green }
Write-Host "  Password: APP_PASSWORD in the .env file.  Close this window to stop." -ForegroundColor Gray
Write-Host ""

# open the browser only once the server answers
$null = Start-Job {
    for ($i = 0; $i -lt 60; $i++) {
        try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://localhost:8000/api/health | Out-Null; break } catch { Start-Sleep 1 }
    }
    Start-Process "http://localhost:8000"
}
.\.venv\Scripts\python.exe -m uvicorn app.api:app --host 0.0.0.0 --port 8000 --proxy-headers
