$ErrorActionPreference = "Continue"

$BackendDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PidFile = Join-Path $BackendDir ".run\pids.json"

function Stop-AndaazProcess {
    param(
        [int]$ProcessId,
        [string]$Label
    )
    if ($ProcessId -le 0) { return }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -eq $proc) {
        Write-Host "[Andaaz Se] $Label (PID $ProcessId) is already stopped." -ForegroundColor DarkGray
        return
    }
    if ($proc.ProcessName -notmatch "python|uvicorn") {
        Write-Host "[Andaaz Se] Skipping PID $ProcessId ($($proc.ProcessName)) - not a Python/uvicorn process." -ForegroundColor Yellow
        return
    }
    Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "[Andaaz Se] Stopped $Label (PID $ProcessId)." -ForegroundColor Green
}

if (-not (Test-Path $PidFile)) {
    Write-Host "[Andaaz Se] No active .run\pids.json found." -ForegroundColor Yellow
    exit 0
}

try {
    $data = Get-Content $PidFile -Raw | ConvertFrom-Json
    Stop-AndaazProcess -ProcessId ([int]$data.worker_pid) -Label "Background Worker"
    Stop-AndaazProcess -ProcessId ([int]$data.api_pid) -Label "FastAPI Server"
} finally {
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}
