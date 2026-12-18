# Keep the RAG demo alive: check /health every 30s, restart uvicorn if it stops answering,
# restart the tunnel if cloudflared died. ASCII only (PS 5.1 encoding safety).
# Every loop step is wrapped in try/catch: a single failed step must NEVER kill the watchdog
# (2026-12-17/18: an exception from publish-url.ps1 ended the watchdog silently and the
#  service stayed down until someone noticed).

$ErrorActionPreference = 'Continue'
$root   = "C:\Users\ASUS\portfolio-real\deploy-api"
$python = "C:\Users\ASUS\qlora-demo\.venv\Scripts\python.exe"
$port   = 8010
$log    = Join-Path $root "watchdog.log"
$retryLock = Join-Path $root "tunnel-retry.lock"
$ps51   = "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"

function Write-Log([string]$msg) {
    try {
        $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
        Add-Content -LiteralPath $log -Value $line -Encoding UTF8
        if ((Get-Item -LiteralPath $log).Length -gt 2MB) {
            $tail = Get-Content -LiteralPath $log -Tail 200
            Set-Content -LiteralPath $log -Value $tail -Encoding UTF8
        }
    } catch {}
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
    try {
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
    } catch {}
    try {
        Start-Process -FilePath $python `
            -ArgumentList "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "$port" `
            -WorkingDirectory $root -WindowStyle Hidden `
            -RedirectStandardOutput "$root\server.log" -RedirectStandardError "$root\server.err"
    } catch {
        Write-Log "service: spawn failed - $($_.Exception.Message)"
        return $false
    }
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 900
        if (Test-Health) { Write-Log "service: restarted and healthy"; Invoke-Warmup | Out-Null; return $true }
    }
    Write-Log "service: restart attempted, still unhealthy"
    return $false
}

function Test-RetryRunning {
    # retry-tunnel.ps1 writes its pid to tunnel-retry.lock while it is waiting out 429s
    try {
        if (-not (Test-Path -LiteralPath $retryLock)) { return $false }
        $lp = (Get-Content -LiteralPath $retryLock -ErrorAction SilentlyContinue | Select-Object -First 1)
        if (-not $lp) { return $false }
        $p = Get-Process -Id ([int]$lp) -ErrorAction SilentlyContinue
        if ($p -and $p.ProcessName -match 'powershell') { return $true }
        return $false
    } catch { return $false }
}

function Get-CurrentUrl {
    try {
        $f = Join-Path $root "CURRENT_URL.txt"
        if (-not (Test-Path -LiteralPath $f)) { return "" }
        $l = Get-Content -LiteralPath $f -ErrorAction SilentlyContinue | Where-Object { $_ -and ($_ -notmatch '^\s*#') } | Select-Object -First 1
        if ($l) { return $l.Trim() }
    } catch {}
    return ""
}

function Test-PublicHealth {
    # A live cloudflared process is not proof the tunnel still works: check the public URL itself.
    $u = Get-CurrentUrl
    if (-not $u) { return $false }
    try {
        $r = Invoke-WebRequest "$u/health" -TimeoutSec 15 -UseBasicParsing
        return ($r.StatusCode -eq 200 -and $r.Content -match '"ok"\s*:\s*true')
    } catch { return $false }
}

$mutex = New-Object System.Threading.Mutex($false, "rag-demo-watchdog")
if (-not $mutex.WaitOne(0)) {
    Write-Output "watchdog: another instance is already running"
    exit 0
}

Write-Log "watchdog: start (pid $PID)"
$fails = 0
$pubFails = 0
$loop = 0

# grace period: at logon start-stack.ps1 may be starting the service right now
Start-Sleep -Seconds 180

while ($true) {
    Start-Sleep -Seconds 30
    $loop++

    try {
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
    } catch {
        Write-Log "health: check error - $($_.Exception.Message)"
    }

    # tunnel side: cloudflared must be alive, otherwise nobody outside can reach us.
    # retry-tunnel.ps1 can take an hour or two (Cloudflare 429 on quick tunnels), so it
    # runs detached: health checks above keep running while the tunnel waits it out.
    try {
        if (-not (Get-Process cloudflared -ErrorAction SilentlyContinue)) {
            if (Test-RetryRunning) {
                # helper already waiting; keep quiet, just note it once per loop
            } else {
                Write-Log "tunnel: cloudflared gone, starting retry-tunnel.ps1 (detached)"
                Start-Process -FilePath $ps51 `
                    -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $root "retry-tunnel.ps1") `
                    -WindowStyle Hidden
            }
        }
    } catch {
        Write-Log "tunnel: check error - $($_.Exception.Message)"
    }

    # public side: every 10 loops (about 5 min), ask the public URL itself.
    # cloudflared can stay alive while its tunnel is dead (edge reset, stale connection),
    # in which case the local /health is fine but visitors get 502. Three bad checks in a
    # row (>15 min) -> kill cloudflared; the next loop's tunnel branch then provisions a new one.
    try {
        if (($loop % 10) -eq 0) {
            if ((Get-Process cloudflared -ErrorAction SilentlyContinue) -and -not (Test-RetryRunning)) {
                if (Test-PublicHealth) {
                    if ($pubFails -gt 0) {
                        Write-Log "tunnel: public health recovered after $pubFails failed checks"
                    } elseif ($loop -eq 10) {
                        Write-Log "tunnel: public check ok (first of this run)"
                    }
                    $pubFails = 0
                } else {
                    $pubFails++
                    Write-Log "tunnel: public health failed check $pubFails"
                    if ($pubFails -ge 3) {
                        Write-Log "tunnel: public health dead for 3 checks, restarting cloudflared"
                        Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
                        $pubFails = 0
                    }
                }
            }
        }
    } catch {
        Write-Log "tunnel: public check error - $($_.Exception.Message)"
    }
}