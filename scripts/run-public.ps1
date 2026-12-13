# Starts Crawlr on this computer AND a free Cloudflare quick tunnel to it, so friends
# can open share links from their phones. Started by run-crawlr-public.bat.
#
# - cloudflared is downloaded once into %USERPROFILE%\.crawlr\bin (no admin, no account).
# - The public address (https://<random words>.trycloudflare.com) changes every time
#   this starts, so links shared in an earlier session stop working.
# - Closing this window stops both the app and the tunnel.

param(
    [int]$Port = 8017,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$crawlrHome = Join-Path $env:USERPROFILE ".crawlr"
$bin = Join-Path $crawlrHome "bin"
$cloudflared = Join-Path $bin "cloudflared.exe"
$python = Join-Path $crawlrHome "venv\Scripts\python.exe"
$logDir = Join-Path $crawlrHome "data"
$tunnelLog = Join-Path $logDir "tunnel.log"
$port = $Port

function Stop-OldTunnel {
    # A tunnel left over from a window that was closed without stopping cleanly.
    Get-CimInstance Win32_Process -Filter "Name = 'cloudflared.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -eq $cloudflared } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if (-not (Test-Path $python)) {
    Write-Host "Crawlr's Python environment isn't set up yet. Run run-crawlr.bat once first." -ForegroundColor Yellow
    exit 1
}

# Install or update packages when requirements.txt changed (same check as run-crawlr.bat).
$reqs = Join-Path $root "requirements.txt"
$installed = Join-Path $crawlrHome "venv\requirements.installed"
if (-not (Test-Path $installed) -or (Get-FileHash $reqs).Hash -ne (Get-FileHash $installed).Hash) {
    Write-Host "Installing packages..."
    & $python -m pip install -q -r $reqs
    if ($LASTEXITCODE -ne 0) { Write-Host "Package install failed (see above)." -ForegroundColor Red; exit 1 }
    Copy-Item -Force $reqs $installed
}

if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Crawlr is already running on port $port (probably in another window)." -ForegroundColor Yellow
    Write-Host "Close that window first, then start this again."
    exit 1
}

if (-not (Test-Path $cloudflared)) {
    Write-Host "Downloading cloudflared (Cloudflare's tunnel program, about 60 MB, one time only)..."
    New-Item -ItemType Directory -Force $bin | Out-Null
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
    $ProgressPreference = "SilentlyContinue"  # the progress bar makes Invoke-WebRequest very slow
    Invoke-WebRequest -Uri $url -OutFile "$cloudflared.download" -UseBasicParsing
    Move-Item -Force "$cloudflared.download" $cloudflared
}

Stop-OldTunnel
New-Item -ItemType Directory -Force $logDir | Out-Null
Remove-Item $tunnelLog, "$tunnelLog.out" -ErrorAction SilentlyContinue

# Cloudflare sometimes answers "429 Too Many Requests" to a new quick tunnel; it
# clears within a minute, so retry a few times.
$publicUrl = $null
for ($attempt = 1; $attempt -le 4 -and -not $publicUrl; $attempt++) {
    if ($attempt -gt 1) {
        $wait = 15 * ($attempt - 1)
        Write-Host "Cloudflare is busy; trying again in $wait seconds..."
        Start-Sleep -Seconds $wait
    }
    Write-Host "Opening a Cloudflare tunnel..."
    $tunnel = Start-Process -FilePath $cloudflared `
        -ArgumentList "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:$port" `
        -RedirectStandardError $tunnelLog -RedirectStandardOutput "$tunnelLog.out" `
        -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 45 -and -not $publicUrl; $i++) {
        Start-Sleep -Seconds 1
        if ($tunnel.HasExited) { break }
        $text = Get-Content $tunnelLog -Raw -ErrorAction SilentlyContinue
        if ($text -match "https://[a-z0-9-]+\.trycloudflare\.com") { $publicUrl = $Matches[0] }
    }
    if (-not $publicUrl -and -not $tunnel.HasExited) { Stop-Process -Id $tunnel.Id -Force }
}
if (-not $publicUrl) {
    Write-Host "The tunnel didn't start. Its log is at $tunnelLog" -ForegroundColor Red
    if (-not $tunnel.HasExited) { Stop-Process -Id $tunnel.Id -Force }
    exit 1
}

$env:CRAWLR_PUBLIC_BASE_URL = $publicUrl
try { Set-Clipboard -Value $publicUrl } catch {}

Write-Host ""
Write-Host "  Crawlr is online for friends at:  $publicUrl" -ForegroundColor Green
Write-Host "  (copied to the clipboard; share links from the app use it automatically)"
Write-Host ""
Write-Host "  You keep planning at http://localhost:$port"
Write-Host "  This address changes each time you start Crawlr this way."
Write-Host "  Close this window (or press Ctrl+C) to take Crawlr offline."
Write-Host ""

if (-not $NoBrowser) { Start-Process "http://localhost:$port" }
try {
    Set-Location $root
    & $python -m uvicorn crawlr.app:app --app-dir backend --host 127.0.0.1 --port $port `
        --proxy-headers --forwarded-allow-ips 127.0.0.1
}
finally {
    if (-not $tunnel.HasExited) { Stop-Process -Id $tunnel.Id -Force -ErrorAction SilentlyContinue }
    Write-Host "Tunnel closed. Crawlr is offline."
}
