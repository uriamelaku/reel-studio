# Edit a folder of footage.
#   .\run.ps1 C:\path\to\footage                      real Gemini, style before_after_beat
#   .\run.ps1 C:\path\to\footage -Style fast_process
#   .\run.ps1 C:\path\to\footage -Privacy             close-ups only, no identifiable faces
#   .\run.ps1 C:\path\to\footage -Fake                offline, no API cost
param(
    [Parameter(Mandatory = $true)][string]$Folder,
    [string]$Style = "before_after_beat",
    [switch]$Privacy,
    [switch]$Fake
)
$Folder = (Resolve-Path $Folder).Path
Set-Location $PSScriptRoot
$env:PYTHONUTF8 = "1"  # Windows defaults to a Hebrew code page; the app is all UTF-8
$name = Split-Path $Folder -Leaf
$out = "out\$name-$Style-" + (Get-Date -Format "MMdd-HHmm")
$cliArgs = @("-m", "app.cli", "run", $Folder, "--style", $Style, "--out", $out)
if ($Privacy) { $cliArgs += "--privacy" }
if ($Fake) { $cliArgs += "--fake" }
.\.venv\Scripts\python.exe @cliArgs
if ($LASTEXITCODE -eq 0) { Invoke-Item "$out\out" }
