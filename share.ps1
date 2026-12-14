# Share the app with a link that works on any phone, from this computer, for free.
# Uses a Cloudflare "quick tunnel": no account, no domain. The link changes every time you run this,
# and works only while this window stays open (and the computer is awake).
#   powershell -ExecutionPolicy Bypass -File .\share.ps1
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"
$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")

if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host "Run .\setup.ps1 first." -ForegroundColor Red; exit 1
}
if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
    Write-Host "Installing cloudflared (one time)..." -ForegroundColor Cyan
    winget install --id Cloudflare.cloudflared -e --accept-source-agreements --accept-package-agreements
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
$cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cf) {
    $cf = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Cloudflare.cloudflared*\cloudflared.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $cf) { Write-Host "cloudflared not found. Close this window, open a new one and run again." -ForegroundColor Red; exit 1 }

# the app, in the background of this same window (--proxy-headers: it knows it is served over https)
$server = Start-Process -PassThru -NoNewWindow .\.venv\Scripts\python.exe `
    -ArgumentList "-m", "uvicorn", "app.api:app", "--host", "127.0.0.1", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--log-level", "warning"
try {
    for ($i = 0; $i -lt 30; $i++) {
        try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8000/api/health | Out-Null; break } catch { Start-Sleep 1 }
    }
    Write-Host "Creating the link..." -ForegroundColor Cyan
    $shown = $false
    & $cf tunnel --no-autoupdate --url http://127.0.0.1:8000 2>&1 | ForEach-Object {
        $line = "$_"
        if (-not $shown -and $line -match 'https://[a-z0-9-]+\.trycloudflare\.com') {
            $url = $Matches[0]; $shown = $true
            try { Set-Clipboard $url } catch {}
            Write-Host ""
            Write-Host "  Send this link (already copied):  $url" -ForegroundColor Green
            Write-Host "  Password: APP_PASSWORD in the .env file" -ForegroundColor Gray
            Write-Host "  Keep this window open. Ctrl+C stops sharing." -ForegroundColor Gray
            Write-Host ""
        }
    }
}
finally {
    if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id -Force }
}
