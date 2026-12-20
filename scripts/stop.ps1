$ErrorActionPreference = "Continue"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$StateDir = Join-Path $ProjectRoot ".andaaz-se"
$PidFile = Join-Path $StateDir "pids.json"

function Stop-ProcessTreeSafe {
    param(
        [int]$ProcessId,
        [long]$ExpectedStartTicks,
        [string]$NamePattern,
        [string]$Label
    )
    if ($ProcessId -le 0) {
        Write-Host "[Andaaz Se] $Label : no PID recorded." -ForegroundColor DarkGray
        return $false
    }

    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($null -eq $proc) {
        Write-Host "[Andaaz Se] $Label (PID $ProcessId) is already stopped." -ForegroundColor DarkGray
        return $false
    }

    if ($proc.ProcessName -notmatch $NamePattern) {
        Write-Host "[Andaaz Se] Skipping $Label PID $ProcessId ($($proc.ProcessName)) - process name does not match expected '$NamePattern'." -ForegroundColor Yellow
        return $false
    }

    if ($ExpectedStartTicks -gt 0) {
        try {
            $actualTicks = $proc.StartTime.ToUniversalTime().Ticks
            $diffSec = [Math]::Abs(($actualTicks - $ExpectedStartTicks) / 10000000.0)
            if ($diffSec -gt 5.0) {
                Write-Host "[Andaaz Se] Skipping $Label PID $ProcessId - start time mismatch (PID was reused by another process)." -ForegroundColor Yellow
                return $false
            }
        } catch {
            Write-Host "[Andaaz Se] Skipping $Label PID $ProcessId - unable to verify process start time." -ForegroundColor Yellow
            return $false
        }
    }

    # Find and stop direct/nested child processes spawned by this tracked process (e.g., Next.js worker children)
    $allProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
    $toStop = New-Object System.Collections.Generic.List[int]
    $queue = New-Object System.Collections.Generic.Queue[int]
    $queue.Enqueue($ProcessId)
    while ($queue.Count -gt 0) {
        $parentId = $queue.Dequeue()
        foreach ($child in ($allProcs | Where-Object { $_.ParentProcessId -eq $parentId })) {
            $cid = [int]$child.ProcessId
            if (-not $toStop.Contains($cid)) {
                $toStop.Add($cid)
                $queue.Enqueue($cid)
            }
        }
    }

    # Stop children first (reverse depth order), then parent
    for ($i = $toStop.Count - 1; $i -ge 0; $i--) {
        $childId = $toStop[$i]
        $childProc = Get-Process -Id $childId -ErrorAction SilentlyContinue
        if ($null -ne $childProc -and ($childProc.ProcessName -match "node|python|uvicorn|esbuild|cmd|conhost")) {
            Stop-Process -Id $childId -Force -ErrorAction SilentlyContinue
        }
    }

    Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "[Andaaz Se] Stopped $Label (PID $ProcessId)." -ForegroundColor Green
    return $true
}

if (-not (Test-Path $PidFile)) {
    Write-Host "[Andaaz Se] No active launcher state found (.andaaz-se\pids.json). Nothing to stop." -ForegroundColor Yellow
    exit 0
}

try {
    $data = Get-Content $PidFile -Raw | ConvertFrom-Json
    Stop-ProcessTreeSafe -ProcessId ([int]$data.frontend_pid) -ExpectedStartTicks ([long]$data.frontend_start_ticks) -NamePattern "node" -Label "Next.js Frontend" | Out-Null
    Stop-ProcessTreeSafe -ProcessId ([int]$data.worker_pid) -ExpectedStartTicks ([long]$data.worker_start_ticks) -NamePattern "python" -Label "Background Worker" | Out-Null
    Stop-ProcessTreeSafe -ProcessId ([int]$data.backend_pid) -ExpectedStartTicks ([long]$data.backend_start_ticks) -NamePattern "python|uvicorn" -Label "FastAPI Backend" | Out-Null
} catch {
    Write-Host "[Andaaz Se] Warning while reading pids.json: $($_.Exception.Message)" -ForegroundColor Yellow
} finally {
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

Write-Host "[Andaaz Se] Shutdown complete. Database, uploaded videos, and logs were preserved." -ForegroundColor Cyan
exit 0
