$ErrorActionPreference = "Continue"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $ProjectRoot "backend"
$FrontendDir = Join-Path $ProjectRoot "Frontend"
if (-not (Test-Path $FrontendDir)) {
    $FrontendDir = Join-Path $ProjectRoot "frontend"
}
$StateDir = Join-Path $ProjectRoot ".andaaz-se"
$LogsDir = Join-Path $StateDir "logs"
$PidFile = Join-Path $StateDir "pids.json"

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

$BindHost = "127.0.0.1"
$BackendPort = 8000
$FrontendPort = 3000
$BackendPid = 0
$WorkerPid = 0
$FrontendPid = 0
$BackendAlive = $false
$WorkerAlive = $false
$FrontendAlive = $false
$SessionMode = ""

if (Test-Path $PidFile) {
    try {
        $data = Get-Content $PidFile -Raw | ConvertFrom-Json
        if ($data.bind_host) { $BindHost = $data.bind_host }
        if ($data.backend_port) { $BackendPort = [int]$data.backend_port }
        if ($data.frontend_port) { $FrontendPort = [int]$data.frontend_port }
        if ($data.pipeline_mode) { $SessionMode = $data.pipeline_mode }
        $BackendPid = [int]$data.backend_pid
        $WorkerPid = [int]$data.worker_pid
        $FrontendPid = [int]$data.frontend_pid
        $BackendAlive = Test-TrackedProcessAlive -ProcessId $BackendPid -ExpectedStartTicks ([long]$data.backend_start_ticks) -NamePattern "python|uvicorn"
        $WorkerAlive = Test-TrackedProcessAlive -ProcessId $WorkerPid -ExpectedStartTicks ([long]$data.worker_start_ticks) -NamePattern "python"
        $FrontendAlive = Test-TrackedProcessAlive -ProcessId $FrontendPid -ExpectedStartTicks ([long]$data.frontend_start_ticks) -NamePattern "node"
    } catch {}
}

$HealthUrl = "http://${BindHost}:${BackendPort}/api/v1/health"
$FrontendUrl = "http://localhost:${FrontendPort}"

$BackendHealth = "UNREACHABLE"
try {
    $resp = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 2
    if ($resp.status -eq "ok") { $BackendHealth = "OK (200)" }
} catch {}

$FrontendHttp = "UNREACHABLE"
try {
    $feResp = Invoke-WebRequest -Uri $FrontendUrl -UseBasicParsing -TimeoutSec 2
    if ($feResp.StatusCode -ge 200 -and $feResp.StatusCode -lt 400) { $FrontendHttp = "OK ($($feResp.StatusCode))" }
} catch {}

$BackendEnv = Join-Path $BackendDir ".env"
$FrontendEnvLocal = Join-Path $FrontendDir ".env.local"
$PipelineMode = if ($SessionMode -ne "") { $SessionMode } else { Get-EnvValue -FilePath $BackendEnv -Key "PIPELINE_MODE" -DefaultValue "mock" }
$StorageBackend = Get-EnvValue -FilePath $BackendEnv -Key "STORAGE_BACKEND" -DefaultValue "local"
$TxProvider = Get-EnvValue -FilePath $BackendEnv -Key "TRANSCRIPTION_PROVIDER" -DefaultValue "mock"
$VisProvider = Get-EnvValue -FilePath $BackendEnv -Key "VISUAL_ANALYSIS_PROVIDER" -DefaultValue "mock"
$RecProvider = Get-EnvValue -FilePath $BackendEnv -Key "RECIPE_GENERATION_PROVIDER" -DefaultValue "mock"
$FeMockMode = Get-EnvValue -FilePath $FrontendEnvLocal -Key "NEXT_PUBLIC_USE_MOCK_API" -DefaultValue "false"
$DbUrl = Get-EnvValue -FilePath $BackendEnv -Key "DATABASE_URL" -DefaultValue "sqlite:///./andaaz_se.db"

$DbPath = Join-Path $BackendDir "andaaz_se.db"
if ($DbUrl -match "^sqlite:///(.+)$") {
    $rel = $Matches[1] -replace "^./", ""
    $DbPath = if ([System.IO.Path]::IsPathRooted($rel)) { $rel } else { Join-Path $BackendDir $rel }
}
$DbStatus = if (Test-Path $DbPath) {
    $kb = [Math]::Round((Get-Item $DbPath).Length / 1024.0, 1)
    "AVAILABLE ($kb KB) - $DbPath"
} else {
    "NOT YET INITIALIZED (will be created on backend startup) - $DbPath"
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  Andaaz Se - Local Stack Status" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

$feLabel = if ($FrontendAlive) { "RUNNING (PID $FrontendPid)" } else { "STOPPED" }
$beLabel = if ($BackendAlive) { "RUNNING (PID $BackendPid)" } else { "STOPPED" }
$wkLabel = if ($WorkerAlive) { "RUNNING (PID $WorkerPid)" } else { "STOPPED" }

Write-Host ("  Frontend    : {0} | HTTP: {1} | {2}" -f $feLabel, $FrontendHttp, $FrontendUrl) -ForegroundColor $(if ($FrontendAlive -and $FrontendHttp -like "OK*") { "Green" } else { "Yellow" })
Write-Host ("  Backend API : {0} | Health: {1} | {2}" -f $beLabel, $BackendHealth, $HealthUrl) -ForegroundColor $(if ($BackendAlive -and $BackendHealth -like "OK*") { "Green" } else { "Yellow" })
Write-Host ("  Worker      : {0}" -f $wkLabel) -ForegroundColor $(if ($WorkerAlive) { "Green" } else { "Yellow" })
Write-Host "  Database    : $DbStatus"
Write-Host "  Local Mode  : PIPELINE_MODE=$PipelineMode | STORAGE_BACKEND=$StorageBackend | FRONTEND_MOCK=$FeMockMode"
Write-Host "  Providers   : transcription=$TxProvider | visual=$VisProvider | recipe=$RecProvider"
Write-Host "  Logs Folder : $LogsDir"
Write-Host "    - Backend : $(Join-Path $LogsDir 'backend.err.log')"
Write-Host "    - Worker  : $(Join-Path $LogsDir 'worker.err.log')"
Write-Host "    - Frontend: $(Join-Path $LogsDir 'frontend.log')"
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host ""
exit 0
