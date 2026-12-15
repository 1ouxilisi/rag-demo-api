# Keep the RAG demo alive: check /health every 60s, restart uvicorn if it stops answering,
# restart the tunnel if cloudflared died. ASCII only (PS 5.1 encoding safety).

$root   = "C:\Users\ASUS\portfolio-real\deploy-api"
$python = "C:\Users\ASUS\qlora-demo\.venv\Scripts\python.exe"
$port   = 8010
$log    = Join-Path $root "watchdog.log"

function Write-Log([string]$msg) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Add-Content -LiteralPath $log -Value $line -Encoding UTF8
    if ((Get-Item -LiteralPath $log).Length -gt 2MB) {
        $tail = Get-Content -LiteralPath $log -Tail 200
        Set-Content -LiteralPath $log -Value $tail -Encoding UTF8
    }
}

function Test-Health {
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$port/health" -TimeoutSec 8 -UseBasicParsing
        return ($r.StatusCode -eq 200 -and $r.Content -match '"ok"\s*:\s*true')
    } catch { return $false }
}

function Invoke-Warmup {
    # A restarted uvicorn leaves Ollama cold: the first real visitor would wait 20-30s.
    # Fire one throwaway question so the model is back in VRAM before anyone arrives.
    $body = '{"question":"\u4ee5\u592a\u5e01\u6700\u65b0\u4ef7\u683c"}'
    $t0 = Get-Date
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$port/v1/ask" -Method Post -Body $body `
            -Headers @{ "X-Warmup" = "1" } `
            -ContentType "application/json" -TimeoutSec 180 -UseBasicParsing
        $sec = [int]((Get-Date) - $t0).TotalSeconds
        Write-Log "warmup: first answer in ${sec}s (status $($r.StatusCode))"
        return $true
    } catch {
        $sec = [int]((Get-Date) - $t0).TotalSeconds
        Write-Log "warmup: failed after ${sec}s - $($_.Exception.Message)"
        return $false
    }
}

function Start-Service {
    # kill a zombie listener on our port only (8000 belongs to wslrelay, never touch it)
    $listen = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($listen) {
        foreach ($pid5 in ($listen | Select-Object -ExpandProperty OwningProcess -Unique)) {
            try {
                $p = Get-Process -Id $pid5 -ErrorAction Stop
                if ($p.ProcessName -match 'python') {
                    Stop-Process -Id $pid5 -Force -ErrorAction SilentlyContinue
                    Write-Log "killed zombie python pid $pid5 on port $port"
                }
            } catch {}
        }
        Start-Sleep -Seconds 2
    }
    Start-Process -FilePath $python `
        -ArgumentList "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "$port" `
        -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput "$root\server.log" -RedirectStandardError "$root\server.err"
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 900
        if (Test-Health) { Write-Log "service: restarted and healthy"; Invoke-Warmup | Out-Null; return $true }
    }
    Write-Log "service: restart attempted, still unhealthy"
    return $false
}

$mutex = New-Object System.Threading.Mutex($false, "rag-demo-watchdog")
if (-not $mutex.WaitOne(0)) {
    Write-Output "watchdog: another instance is already running"
    exit 0
}

Write-Log "watchdog: start (pid $PID)"
$fails = 0

# grace period: at logon start-stack.ps1 may be starting the service right now
Start-Sleep -Seconds 180

while ($true) {
    Start-Sleep -Seconds 30
    if (Test-Health) {
        if ($fails -gt 0) { Write-Log "health: recovered after $fails failed checks" }
        $fails = 0
    } else {
        $fails++
        Write-Log "health: failed check $fails"
        if ($fails -ge 2) {
            Start-Service | Out-Null
            $fails = 0
        }
    }

    # tunnel side: cloudflared must be alive, otherwise nobody outside can reach us
    if (-not (Get-Process cloudflared -ErrorAction SilentlyContinue)) {
        Write-Log "tunnel: cloudflared gone, running retry-tunnel.ps1"
        $retry = Join-Path $root "retry-tunnel.ps1"
        if (Test-Path $retry) {
            & "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File $retry
        }
        $pub = Join-Path $root "publish-url.ps1"
        if (Test-Path $pub) { & $pub | Out-Null }
    }
}