# ==============================================================================
# UBC Library Remote Access Launcher (Memorization & Code Lab)
# Creates a secure, encrypted HTTPS tunnel so you can access the app from any
# UBC Library computer (Mac M1, Windows lab PC, tablet, or phone).
# ==============================================================================

$ErrorActionPreference = "Continue"

Write-Host ""
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "   🏛️  UBC LIBRARY REMOTE ACCESS TUNNEL LAUNCHER               " -ForegroundColor Yellow
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host ""

$repoRoot = Split-Path -Parent $PSScriptRoot
$toolsDir = Join-Path $repoRoot "tools"
if (-not (Test-Path $toolsDir)) {
    New-Item -ItemType Directory -Path $toolsDir | Out-Null
}

# 1. Verify Local Services (FastAPI 8000, Ollama 11434)
# The tunnel points at FastAPI, which serves the built frontend (frontend/dist)
# and /media from the same origin. The Vite dev server is never exposed.
Write-Host "[1/3] Checking local servers..." -ForegroundColor Gray

$backendConn = Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' }
$ollamaConn = Get-NetTCPConnection -LocalPort 11434 -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' }

if (-not $backendConn -or -not $ollamaConn) {
    Write-Host "  -> Some local services are not running. Launching them now..." -ForegroundColor Yellow
    $startBatch = Join-Path $PSScriptRoot "check_and_start_services.bat"
    if (Test-Path $startBatch) {
        Start-Process -FilePath "cmd.exe" -ArgumentList "/c `"$startBatch`"" -WindowStyle Hidden
        Start-Sleep -Seconds 4
    }
} else {
    Write-Host "  ✓ FastAPI (8000) and Ollama (11434) are active." -ForegroundColor Green
}

# Rebuild the frontend bundle if any source file is newer than it.
$frontendDir = Join-Path $repoRoot "frontend"
$distIndex = Join-Path $frontendDir "dist\index.html"
$srcDir = Join-Path $frontendDir "src"
$needsBuild = -not (Test-Path $distIndex)
if (-not $needsBuild) {
    $builtAt = (Get-Item $distIndex).LastWriteTime
    $newer = Get-ChildItem $srcDir -Recurse -File | Where-Object { $_.LastWriteTime -gt $builtAt } | Select-Object -First 1
    $needsBuild = [bool]$newer
}
if ($needsBuild) {
    Write-Host "  -> Frontend sources changed; building frontend/dist..." -ForegroundColor Yellow
    Push-Location $frontendDir
    try { npm run build | Out-Host } finally { Pop-Location }
}

# 2. Prepare Cloudflared Tunnel Utility
Write-Host "[2/3] Preparing secure HTTPS tunnel..." -ForegroundColor Gray

$cloudflaredCmd = Get-Command "cloudflared" -ErrorAction SilentlyContinue
$cloudflaredExe = if ($cloudflaredCmd) { $cloudflaredCmd.Source } else { Join-Path $toolsDir "cloudflared.exe" }

if (-not (Test-Path $cloudflaredExe) -and -not $cloudflaredCmd) {
    Write-Host "  -> Downloading portable cloudflared single-file binary to tools/..." -ForegroundColor Yellow
    $cfUrl = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $cfUrl -OutFile $cloudflaredExe -UseBasicParsing
        $cfHash = (Get-FileHash -Path $cloudflaredExe -Algorithm SHA256).Hash
        Write-Host "  ✓ Download complete (SHA256: $cfHash)." -ForegroundColor Green
        Write-Host "    Verify this checksum against https://github.com/cloudflare/cloudflared/releases/latest before trusting." -ForegroundColor DarkGray
    } catch {
        Write-Host "  ⚠️ Could not download cloudflared directly: $_" -ForegroundColor Red
    }
}

$tunnelUrl = ""
$cfProc = $null
$sshProc = $null

if (Test-Path $cloudflaredExe) {
    Write-Host "[3/3] Starting Cloudflare Quick Tunnel on port 8000..." -ForegroundColor Gray
    $logFile = Join-Path $env:TEMP "cloudflared_memorization.log"
    if (Test-Path $logFile) { Remove-Item $logFile -Force }

    $cfProc = Start-Process -FilePath $cloudflaredExe -ArgumentList "tunnel --url http://127.0.0.1:8000" -RedirectStandardError $logFile -PassThru -WindowStyle Hidden

    Write-Host "  -> Waiting for tunnel connection..." -ForegroundColor Gray
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 800
        if (Test-Path $logFile) {
            $content = Get-Content $logFile -Raw -ErrorAction SilentlyContinue
            if ($content -match "https://[a-zA-Z0-9\-]+\.trycloudflare\.com") {
                $tunnelUrl = $matches[0]
                break
            }
        }
    }
}

if (-not $tunnelUrl) {
    # Fallback to SSH localhost.run (zero software download needed)
    Write-Host "  -> Using SSH zero-download tunnel fallback..." -ForegroundColor Yellow
    $sshCmd = Get-Command "ssh" -ErrorAction SilentlyContinue
    if ($sshCmd) {
        $sshLog = Join-Path $env:TEMP "ssh_tunnel.log"
        if (Test-Path $sshLog) { Remove-Item $sshLog -Force }
        $sshProc = Start-Process -FilePath "ssh" -ArgumentList "-R 80:127.0.0.1:8000 -o StrictHostKeyChecking=accept-new nokey@localhost.run" -RedirectStandardOutput $sshLog -PassThru -WindowStyle Hidden
        for ($i = 0; $i -lt 25; $i++) {
            Start-Sleep -Milliseconds 800
            if (Test-Path $sshLog) {
                $content = Get-Content $sshLog -Raw -ErrorAction SilentlyContinue
                if ($content -match "https://[a-zA-Z0-9\-]+\.lhr\.life") {
                    $tunnelUrl = $matches[0]
                    break
                }
            }
        }
    }
}

if ($tunnelUrl) {
    try {
        Set-Clipboard -Value $tunnelUrl
        $copiedText = " (COPIED TO YOUR CLIPBOARD!)"
    } catch {
        $copiedText = ""
    }

    Write-Host ""
    Write-Host "=================================================================" -ForegroundColor Green
    Write-Host "  🎉 YOUR SECURE UBC LIBRARY ACCESS URL IS LIVE:                 " -ForegroundColor Green
    Write-Host ""
    Write-Host "       $tunnelUrl" -ForegroundColor White -BackgroundColor DarkBlue
    Write-Host "       $copiedText" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "=================================================================" -ForegroundColor Green
    Write-Host ""
    Write-Host "HOW TO ACCESS FROM THE UBC LIBRARY MAC / LAB PC:" -ForegroundColor Cyan
    Write-Host "  1. Sit down at any Mac M1 or computer in Koerner / IKB / Woodward." -ForegroundColor Gray
    Write-Host "  2. Open Chrome or Safari and paste this link." -ForegroundColor Gray
    Write-Host "  3. Log in with your email/password. Cards, reading and LLM grading" -ForegroundColor Gray
    Write-Host "     work through this tunnel." -ForegroundColor Gray
    Write-Host ""
    Write-Host "RUNNING CODE REMOTELY IS OFF BY DEFAULT:" -ForegroundColor Yellow
    Write-Host "  'Run' and 'Submit' execute programs on THIS computer, so they only" -ForegroundColor Gray
    Write-Host "  work in a browser on this computer. Anyone who had your password and" -ForegroundColor Gray
    Write-Host "  this link could otherwise run programs here. Code cards are still" -ForegroundColor Gray
    Write-Host "  graded remotely, from the text of your answer." -ForegroundColor Gray
    Write-Host "  To allow it anyway: add ALLOW_REMOTE_CODE_EXECUTION=1 to backend\.env" -ForegroundColor Gray
    Write-Host "  and restart the backend." -ForegroundColor Gray
    Write-Host ""
    Write-Host "Press Ctrl+C or close this window when your study session is done." -ForegroundColor DarkGray
    Write-Host ""

    # Keep process open so tunnel stays alive
    try {
        while ($true) {
            Start-Sleep -Seconds 2
        }
    } finally {
        if ($cfProc -and -not $cfProc.HasExited) { Stop-Process -Id $cfProc.Id -Force -ErrorAction SilentlyContinue }
        if ($sshProc -and -not $sshProc.HasExited) { Stop-Process -Id $sshProc.Id -Force -ErrorAction SilentlyContinue }
    }
} else {
    Write-Host ""
    Write-Host "❌ Failed to establish remote tunnel automatically." -ForegroundColor Red
    Write-Host "Check your internet connection or see log at $logFile" -ForegroundColor Yellow
}
