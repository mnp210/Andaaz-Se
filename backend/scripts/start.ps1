param(
    [ValidateSet("", "mock", "standard", "media")]
    [string]$Mode = "",
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1",
    [switch]$NoBrowser,
    [switch]$Detached
)

$ErrorActionPreference = "Stop"

$BackendDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RunDir = Join-Path $BackendDir ".run"
$PidFile = Join-Path $RunDir "pids.json"
$ApiLog = Join-Path $RunDir "api.log"
$ApiErrLog = Join-Path $RunDir "api.err.log"
$WorkerLog = Join-Path $RunDir "worker.log"
$WorkerErrLog = Join-Path $RunDir "worker.err.log"

# Refresh Machine + User PATH so WinGet binaries (e.g. FFmpeg) are available without reboot
$machinePath = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
$userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
$env:Path = "$machinePath;$userPath"

New-Item -ItemType Directory -Force -Path $RunDir | Out-Null

function Test-AndaazProcessAlive {
    param([int]$ProcessId)
    if ($ProcessId -le 0) { return $false }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -eq $proc) { return $false }
    return ($proc.ProcessName -match "python|uvicorn")
}

# 0. Guard against duplicate launches
if (Test-Path $PidFile) {
    try {
        $existing = Get-Content $PidFile -Raw | ConvertFrom-Json
        $apiAlive = Test-AndaazProcessAlive -ProcessId ([int]$existing.api_pid)
        $workerAlive = Test-AndaazProcessAlive -ProcessId ([int]$existing.worker_pid)
        if ($apiAlive -or $workerAlive) {
            Write-Host "[Andaaz Se] Already running (API PID: $($existing.api_pid), Worker PID: $($existing.worker_pid))." -ForegroundColor Yellow
            Write-Host "  Swagger UI : http://$($existing.host):$($existing.port)/docs"
            Write-Host "  Health     : http://$($existing.host):$($existing.port)/api/v1/health"
            Write-Host "  Run stop.bat first if you want to restart."
            if (-not $NoBrowser) {
                Start-Process "http://$($existing.host):$($existing.port)/docs" | Out-Null
            }
            exit 0
        }
    } catch {
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
}

# Check if target port is occupied by another process
$portInUse = Get-NetTCPConnection -LocalAddress $BindHost -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($null -ne $portInUse) {
    Write-Host "[Andaaz Se] Port $Port on $BindHost is already in use (PID: $($portInUse[0].OwningProcess))." -ForegroundColor Red
    Write-Host "Stop the existing server or pass -Port <number>."
    exit 1
}

# 1. Ensure Python virtual environment & dependencies exist
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[Andaaz Se] Creating Python virtual environment in backend\.venv ..." -ForegroundColor Cyan
    Push-Location $BackendDir
    try {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            & py -3.12 -m venv .venv
        } else {
            & python -m venv .venv
        }
        if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }

        Write-Host "[Andaaz Se] Installing backend dependencies ..." -ForegroundColor Cyan
        & $VenvPython -m pip install --upgrade pip
        & $VenvPython -m pip install -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw "Failed to install requirements.txt." }
    } finally {
        Pop-Location
    }
}

# 2. Initialize backend\.env from backend\.env.example if missing
$EnvFile = Join-Path $BackendDir ".env"
$EnvExample = Join-Path $BackendDir ".env.example"
if (-not (Test-Path $EnvFile)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host "[Andaaz Se] Initialized backend\.env from .env.example" -ForegroundColor Green
}

if ($Mode -ne "") {
    $env:PIPELINE_MODE = $Mode
    Write-Host "[Andaaz Se] Overriding PIPELINE_MODE=$Mode for this session" -ForegroundColor Cyan
}

# Clear previous run logs
"" | Set-Content -Path $ApiLog -Encoding UTF8
"" | Set-Content -Path $ApiErrLog -Encoding UTF8
"" | Set-Content -Path $WorkerLog -Encoding UTF8
"" | Set-Content -Path $WorkerErrLog -Encoding UTF8

# 3. Launch FastAPI server and independent SQLite background worker
Write-Host "[Andaaz Se] Starting FastAPI server on http://${BindHost}:${Port} ..." -ForegroundColor Cyan
$apiProc = Start-Process -FilePath $VenvPython `
    -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", $BindHost, "--port", "$Port") `
    -WorkingDirectory $BackendDir `
    -RedirectStandardOutput $ApiLog `
    -RedirectStandardError $ApiErrLog `
    -WindowStyle Hidden `
    -PassThru

Write-Host "[Andaaz Se] Starting independent background worker ..." -ForegroundColor Cyan
$workerProc = Start-Process -FilePath $VenvPython `
    -ArgumentList @("-m", "app.worker.main") `
    -WorkingDirectory $BackendDir `
    -RedirectStandardOutput $WorkerLog `
    -RedirectStandardError $WorkerErrLog `
    -WindowStyle Hidden `
    -PassThru

$pidPayload = [ordered]@{
    api_pid    = $apiProc.Id
    worker_pid = $workerProc.Id
    host       = $BindHost
    port       = $Port
    started_at = (Get-Date).ToUniversalTime().ToString("o")
}
$pidPayload | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

# 4. Wait for /api/v1/health readiness
$HealthUrl = "http://${BindHost}:${Port}/api/v1/health"
$DocsUrl = "http://${BindHost}:${Port}/docs"
$ready = $false
$deadline = (Get-Date).AddSeconds(15)

while ((Get-Date) -lt $deadline) {
    if ($apiProc.HasExited) { break }
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 2
        if ($resp.status -eq "ok") {
            $ready = $true
            break
        }
    } catch {
        Start-Sleep -Milliseconds 300
    }
}

if (-not $ready) {
    Write-Host "[Andaaz Se] API server failed readiness check. Stopping processes..." -ForegroundColor Red
    & (Join-Path $PSScriptRoot "stop.ps1")
    if (Test-Path $ApiErrLog) {
        Get-Content $ApiErrLog -Tail 30 | Write-Host
    }
    exit 1
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "  Andaaz Se Backend is RUNNING" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "  API Server PID : $($apiProc.Id)"
Write-Host "  Worker PID     : $($workerProc.Id)"
Write-Host "  Health Check   : $HealthUrl"
Write-Host "  Swagger Docs   : $DocsUrl"
Write-Host "  Logs           : .run\api.err.log , .run\worker.err.log"
Write-Host "==========================================================" -ForegroundColor Green

if (-not $NoBrowser) {
    Start-Process $DocsUrl | Out-Null
}

if ($Detached) {
    Write-Host "[Andaaz Se] Running in background. Double-click stop.bat to shut down." -ForegroundColor Cyan
    exit 0
}

Write-Host ""
Write-Host "Press Ctrl+C (or run stop.bat) to stop both API server and worker..." -ForegroundColor Yellow
try {
    while (-not $apiProc.HasExited -and -not $workerProc.HasExited) {
        Start-Sleep -Seconds 1
    }
    Write-Host "[Andaaz Se] One of the processes exited unexpectedly. Check .run\*.log." -ForegroundColor Red
} finally {
    & (Join-Path $PSScriptRoot "stop.ps1")
}
