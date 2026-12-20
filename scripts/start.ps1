param(
    [ValidateSet("", "mock", "standard", "media")]
    [string]$Mode = "",
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 3000,
    [string]$BindHost = "127.0.0.1",
    [ValidateSet("dev", "start")]
    [string]$FrontendMode = "dev",
    [switch]$NoBrowser,
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $ProjectRoot "backend"
$FrontendDir = Join-Path $ProjectRoot "frontend"
$StateDir = Join-Path $ProjectRoot ".andaaz-se"
$LogsDir = Join-Path $StateDir "logs"
$PidFile = Join-Path $StateDir "pids.json"

$BackendLog = Join-Path $LogsDir "backend.log"
$BackendErrLog = Join-Path $LogsDir "backend.err.log"
$WorkerLog = Join-Path $LogsDir "worker.log"
$WorkerErrLog = Join-Path $LogsDir "worker.err.log"
$FrontendLog = Join-Path $LogsDir "frontend.log"
$FrontendErrLog = Join-Path $LogsDir "frontend.err.log"

# Refresh Machine + User PATH so WinGet tools (FFmpeg, Node, Python) are found without reboot
$machinePath = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
$userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
$env:Path = "$machinePath;$userPath"

New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

function Get-ProcessStartTicks {
    param([int]$ProcessId)
    try {
        $p = Get-Process -Id $ProcessId -ErrorAction Stop
        return $p.StartTime.ToUniversalTime().Ticks
    } catch {
        return 0
    }
}

function Test-TrackedProcessAlive {
    param(
        [int]$ProcessId,
        [long]$ExpectedStartTicks,
        [string]$NamePattern
    )
    if ($ProcessId -le 0) { return $false }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -eq $proc) { return $false }
    if ($proc.ProcessName -notmatch $NamePattern) { return $false }
    if ($ExpectedStartTicks -gt 0) {
        try {
            $actualTicks = $proc.StartTime.ToUniversalTime().Ticks
            $diffSec = [Math]::Abs(($actualTicks - $ExpectedStartTicks) / 10000000.0)
            if ($diffSec -gt 5.0) { return $false }
        } catch {
            return $false
        }
    }
    return $true
}

function Get-EnvValue {
    param(
        [string]$FilePath,
        [string]$Key,
        [string]$DefaultValue = ""
    )
    if (-not (Test-Path $FilePath)) { return $DefaultValue }
    foreach ($line in Get-Content $FilePath -ErrorAction SilentlyContinue) {
        $trimmed = $line.Trim()
        if ($trimmed -eq "" -or $trimmed.StartsWith("#")) { continue }
        $idx = $trimmed.IndexOf("=")
        if ($idx -lt 1) { continue }
        $k = $trimmed.Substring(0, $idx).Trim()
        if ($k -eq $Key) {
            return $trimmed.Substring($idx + 1).Trim().Trim('"').Trim("'")
        }
    }
    return $DefaultValue
}

function Test-PortListening {
    param([int]$Port)
    $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($null -ne $conns -and @($conns).Count -gt 0) {
        return @($conns)[0]
    }
    return $null
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  Andaaz Se - Local Full-Stack Launcher" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  Project Root : $ProjectRoot"

# 1. Verify project directories exist
if (-not (Test-Path $BackendDir)) {
    Write-Host "[ERROR] Backend directory not found: $BackendDir" -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $FrontendDir)) {
    Write-Host "[ERROR] Frontend directory not found: $FrontendDir" -ForegroundColor Red
    exit 1
}

# 2. Detect already-running Andaaz Se processes
if (Test-Path $PidFile) {
    try {
        $existing = Get-Content $PidFile -Raw | ConvertFrom-Json
        $bAlive = Test-TrackedProcessAlive -ProcessId ([int]$existing.backend_pid) -ExpectedStartTicks ([long]$existing.backend_start_ticks) -NamePattern "python|uvicorn"
        $wAlive = Test-TrackedProcessAlive -ProcessId ([int]$existing.worker_pid) -ExpectedStartTicks ([long]$existing.worker_start_ticks) -NamePattern "python"
        $fAlive = Test-TrackedProcessAlive -ProcessId ([int]$existing.frontend_pid) -ExpectedStartTicks ([long]$existing.frontend_start_ticks) -NamePattern "node"

        if ($bAlive -and $wAlive -and $fAlive) {
            $eFrontendUrl = "http://localhost:$($existing.frontend_port)"
            $eHealthUrl = "http://$($existing.bind_host):$($existing.backend_port)/api/v1/health"
            Write-Host "[Andaaz Se] All services are already running (no duplicate instances started)." -ForegroundColor Yellow
            Write-Host "  Frontend : $eFrontendUrl (PID $($existing.frontend_pid))"
            Write-Host "  Backend  : $eHealthUrl (PID $($existing.backend_pid))"
            Write-Host "  Worker   : PID $($existing.worker_pid)"
            Write-Host "  Tip      : Run STOP-ANDAAZ-SE.bat or RESTART-ANDAAZ-SE.bat to restart."
            if (-not $NoBrowser) {
                Start-Process $eFrontendUrl | Out-Null
            }
            exit 0
        } elseif ($bAlive -or $wAlive -or $fAlive) {
            Write-Host "[Andaaz Se] Detected partially running Andaaz Se session. Cleaning up before fresh start..." -ForegroundColor Yellow
            & (Join-Path $PSScriptRoot "stop.ps1")
        } else {
            Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
        }
    } catch {
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
}

# 3. Check required runtimes (Python and Node.js)
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$HasVenvPython = Test-Path $VenvPython
$HasPyLauncher = $null -ne (Get-Command py -ErrorAction SilentlyContinue)
$HasSystemPython = $null -ne (Get-Command python -ErrorAction SilentlyContinue)

if (-not $HasVenvPython -and -not $HasPyLauncher -and -not $HasSystemPython) {
    Write-Host "[ERROR] Python 3.12+ is not installed or not on PATH." -ForegroundColor Red
    Write-Host "  Install Python 3.12 from https://www.python.org/downloads/ (or: winget install Python.Python.3.12)" -ForegroundColor Yellow
    exit 1
}

$NodeCmd = Get-Command node -ErrorAction SilentlyContinue
$NpmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
if ($null -eq $NodeCmd -or $null -eq $NpmCmd) {
    Write-Host "[ERROR] Node.js / npm is not installed or not on PATH." -ForegroundColor Red
    Write-Host "  Install Node.js LTS from https://nodejs.org/ (or: winget install OpenJS.NodeJS.LTS)" -ForegroundColor Yellow
    exit 1
}

# 4. Check ports 8000 and 3000 for external conflicts
$backendPortOwner = Test-PortListening -Port $BackendPort
if ($null -ne $backendPortOwner) {
    $ownerProc = Get-Process -Id $backendPortOwner.OwningProcess -ErrorAction SilentlyContinue
    $ownerName = if ($ownerProc) { $ownerProc.ProcessName } else { "unknown" }
    Write-Host "[ERROR] Port $BackendPort is already in use by PID $($backendPortOwner.OwningProcess) ($ownerName)." -ForegroundColor Red
    Write-Host "  Recovery: Stop that process, run STOP-ANDAAZ-SE.bat if it is an older backend, or pass -BackendPort <port>." -ForegroundColor Yellow
    exit 1
}

$frontendPortOwner = Test-PortListening -Port $FrontendPort
if ($null -ne $frontendPortOwner) {
    $ownerProc = Get-Process -Id $frontendPortOwner.OwningProcess -ErrorAction SilentlyContinue
    $ownerName = if ($ownerProc) { $ownerProc.ProcessName } else { "unknown" }
    Write-Host "[ERROR] Port $FrontendPort is already in use by PID $($frontendPortOwner.OwningProcess) ($ownerName)." -ForegroundColor Red
    Write-Host "  Recovery: Stop that process or pass -FrontendPort <port>." -ForegroundColor Yellow
    exit 1
}

# 5. Ensure backend virtual environment and dependencies
if (-not (Test-Path $VenvPython)) {
    Write-Host "[Andaaz Se] Creating Python virtual environment in backend\.venv ..." -ForegroundColor Cyan
    Push-Location $BackendDir
    try {
        if ($HasPyLauncher) {
            & py -3.12 -m venv .venv
            if ($LASTEXITCODE -ne 0) { & py -m venv .venv }
        } else {
            & python -m venv .venv
        }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
            throw "Failed to create Python virtual environment in backend\.venv."
        }
    } finally {
        Pop-Location
    }
}

if (-not $SkipInstall) {
    & $VenvPython -c "import fastapi, uvicorn, pydantic_settings" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[Andaaz Se] Installing backend Python dependencies from requirements.txt ..." -ForegroundColor Cyan
        Push-Location $BackendDir
        try {
            & $VenvPython -m pip install --upgrade pip
            & $VenvPython -m pip install -r requirements.txt
            if ($LASTEXITCODE -ne 0) {
                throw "Failed to install backend requirements.txt."
            }
        } finally {
            Pop-Location
        }
    }
}

# 6. Ensure frontend npm dependencies
$NextBin = Join-Path $FrontendDir "node_modules\next\dist\bin\next"
if (-not (Test-Path $NextBin)) {
    if ($SkipInstall) {
        Write-Host "[ERROR] Frontend dependencies are missing ($NextBin) and -SkipInstall was specified." -ForegroundColor Red
        exit 1
    }
    Write-Host "[Andaaz Se] Installing frontend npm dependencies (this may take a moment) ..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    try {
        if (Test-Path (Join-Path $FrontendDir "package-lock.json")) {
            & npm.cmd ci
        } else {
            & npm.cmd install
        }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $NextBin)) {
            throw "Failed to install frontend npm dependencies."
        }
    } finally {
        Pop-Location
    }
}

# 7. Validate environment files without overwriting existing secrets/configs
$BackendEnv = Join-Path $BackendDir ".env"
$BackendEnvExample = Join-Path $BackendDir ".env.example"
if (-not (Test-Path $BackendEnv)) {
    Copy-Item $BackendEnvExample $BackendEnv
    Write-Host "[Andaaz Se] Created backend\.env from backend\.env.example" -ForegroundColor Green
}

$FrontendEnvLocal = Join-Path $FrontendDir ".env.local"
if (-not (Test-Path $FrontendEnvLocal)) {
    @(
        "# Auto-created by START-ANDAAZ-SE.bat (local live backend integration)"
        "NEXT_PUBLIC_API_BASE_URL=http://localhost:$BackendPort"
        "NEXT_PUBLIC_USE_MOCK_API=false"
    ) | Set-Content -Path $FrontendEnvLocal -Encoding UTF8
    Write-Host "[Andaaz Se] Created frontend\.env.local pointing to http://localhost:$BackendPort" -ForegroundColor Green
} else {
    $feMock = Get-EnvValue -FilePath $FrontendEnvLocal -Key "NEXT_PUBLIC_USE_MOCK_API" -DefaultValue "false"
    if ($feMock -eq "true") {
        Write-Host "[WARNING] frontend\.env.local has NEXT_PUBLIC_USE_MOCK_API=true (frontend mock mode)." -ForegroundColor Yellow
        Write-Host "          Set NEXT_PUBLIC_USE_MOCK_API=false to connect to the live local backend." -ForegroundColor Yellow
    }
}

$EffectiveMode = if ($Mode -ne "") { $Mode } else { Get-EnvValue -FilePath $BackendEnv -Key "PIPELINE_MODE" -DefaultValue "mock" }
if ($Mode -ne "") {
    $env:PIPELINE_MODE = $Mode
}

# If FrontendMode is "start", ensure .next build exists
if ($FrontendMode -eq "start" -and -not (Test-Path (Join-Path $FrontendDir ".next\BUILD_ID"))) {
    Write-Host "[Andaaz Se] Building Next.js production bundle for -FrontendMode start ..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    try {
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw "Next.js production build failed." }
    } finally {
        Pop-Location
    }
}

# Truncate logs for fresh session
foreach ($logFile in @($BackendLog, $BackendErrLog, $WorkerLog, $WorkerErrLog, $FrontendLog, $FrontendErrLog)) {
    "" | Set-Content -Path $logFile -Encoding UTF8
}

# 8. Start FastAPI Backend, Independent Worker, and Next.js Frontend
Write-Host "[Andaaz Se] Starting FastAPI backend on http://${BindHost}:${BackendPort} (mode: $EffectiveMode) ..." -ForegroundColor Cyan
$backendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", $BindHost, "--port", "$BackendPort") `
    -WorkingDirectory $BackendDir `
    -RedirectStandardOutput $BackendLog `
    -RedirectStandardError $BackendErrLog `
    -WindowStyle Hidden `
    -PassThru

Write-Host "[Andaaz Se] Starting independent SQLite background worker ..." -ForegroundColor Cyan
$workerProc = Start-Process -FilePath $VenvPython `
    -ArgumentList @("-m", "app.worker.main") `
    -WorkingDirectory $BackendDir `
    -RedirectStandardOutput $WorkerLog `
    -RedirectStandardError $WorkerErrLog `
    -WindowStyle Hidden `
    -PassThru

Write-Host "[Andaaz Se] Starting Next.js frontend on http://localhost:${FrontendPort} ($FrontendMode) ..." -ForegroundColor Cyan
$NextBinRel = "node_modules\next\dist\bin\next"
$frontendProc = Start-Process -FilePath $NodeCmd.Source `
    -ArgumentList @($NextBinRel, $FrontendMode, "--port", "$FrontendPort", "--hostname", "localhost") `
    -WorkingDirectory $FrontendDir `
    -RedirectStandardOutput $FrontendLog `
    -RedirectStandardError $FrontendErrLog `
    -WindowStyle Hidden `
    -PassThru

# Persist PID + StartTime immediately so stop.ps1 can clean up even if readiness fails
$pidPayload = [ordered]@{
    project_root         = $ProjectRoot
    bind_host            = $BindHost
    backend_port         = $BackendPort
    frontend_port        = $FrontendPort
    frontend_mode        = $FrontendMode
    pipeline_mode        = $EffectiveMode
    backend_pid          = $backendProc.Id
    backend_start_ticks  = (Get-ProcessStartTicks -ProcessId $backendProc.Id)
    worker_pid           = $workerProc.Id
    worker_start_ticks   = (Get-ProcessStartTicks -ProcessId $workerProc.Id)
    frontend_pid         = $frontendProc.Id
    frontend_start_ticks = (Get-ProcessStartTicks -ProcessId $frontendProc.Id)
    started_at           = (Get-Date).ToUniversalTime().ToString("o")
}
$pidPayload | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

# 9. Verify actual Backend HTTP health readiness
$HealthUrl = "http://${BindHost}:${BackendPort}/api/v1/health"
$DocsUrl = "http://${BindHost}:${BackendPort}/docs"
$FrontendUrl = "http://localhost:${FrontendPort}"

$backendReady = $false
$backendDeadline = (Get-Date).AddSeconds(25)
while ((Get-Date) -lt $backendDeadline) {
    if ($backendProc.HasExited) { break }
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 2
        if ($resp.status -eq "ok") {
            $backendReady = $true
            break
        }
    } catch {
        Start-Sleep -Milliseconds 350
    }
}

if (-not $backendReady) {
    Write-Host "[ERROR] FastAPI backend failed health readiness check ($HealthUrl)." -ForegroundColor Red
    Write-Host "  Log file : $BackendErrLog" -ForegroundColor Yellow
    if (Test-Path $BackendErrLog) {
        Get-Content $BackendErrLog -Tail 25 | Write-Host
    }
    Write-Host "  Cleaning up started processes..." -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot "stop.ps1")
    exit 1
}

# 10. Verify background worker stayed alive
Start-Sleep -Milliseconds 600
if ($workerProc.HasExited) {
    Write-Host "[ERROR] Background worker exited unexpectedly (exit code $($workerProc.ExitCode))." -ForegroundColor Red
    Write-Host "  Log file : $WorkerErrLog" -ForegroundColor Yellow
    if (Test-Path $WorkerErrLog) {
        Get-Content $WorkerErrLog -Tail 25 | Write-Host
    }
    Write-Host "  Cleaning up started processes..." -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot "stop.ps1")
    exit 1
}

# 11. Verify actual Frontend HTTP readiness
$frontendReady = $false
$frontendDeadline = (Get-Date).AddSeconds(45)
while ((Get-Date) -lt $frontendDeadline) {
    if ($frontendProc.HasExited) { break }
    try {
        $feResp = Invoke-WebRequest -Uri $FrontendUrl -UseBasicParsing -TimeoutSec 3
        if ($feResp.StatusCode -ge 200 -and $feResp.StatusCode -lt 400) {
            $frontendReady = $true
            break
        }
    } catch {
        Start-Sleep -Milliseconds 500
    }
}

if (-not $frontendReady) {
    Write-Host "[ERROR] Next.js frontend failed readiness check ($FrontendUrl)." -ForegroundColor Red
    Write-Host "  Log files : $FrontendErrLog , $FrontendLog" -ForegroundColor Yellow
    if (Test-Path $FrontendErrLog) {
        Get-Content $FrontendErrLog -Tail 25 | Write-Host
    }
    if (Test-Path $FrontendLog) {
        Get-Content $FrontendLog -Tail 25 | Write-Host
    }
    Write-Host "  Cleaning up started processes..." -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot "stop.ps1")
    exit 1
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "  Andaaz Se is RUNNING" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "  Frontend App  : $FrontendUrl  (PID $($frontendProc.Id))"
Write-Host "  Backend API   : $HealthUrl  (PID $($backendProc.Id))"
Write-Host "  Swagger Docs  : $DocsUrl"
Write-Host "  Worker        : RUNNING  (PID $($workerProc.Id))"
Write-Host "  Pipeline Mode : $EffectiveMode"
Write-Host "  Logs Folder   : $LogsDir"
Write-Host "  Stop Services : Double-click STOP-ANDAAZ-SE.bat"
Write-Host "==========================================================" -ForegroundColor Green

if (-not $NoBrowser) {
    Start-Process $FrontendUrl | Out-Null
}
exit 0
