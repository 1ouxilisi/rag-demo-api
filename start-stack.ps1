# 一键拉起 RAG 服务 + 公网隧道（幂等，可重复执行）
# 用法：powershell -ExecutionPolicy Bypass -File start-stack.ps1

$root   = "C:\Users\ASUS\portfolio-real\deploy-api"
$python = "C:\Users\ASUS\qlora-demo\.venv\Scripts\python.exe"
$cf     = "C:\Users\ASUS\cloudflared\cloudflared.exe"
$cfLog  = "C:\Users\ASUS\cloudflared\err.log"
$port   = 8010

# 0) 本地生成模型（qwen-rag:8b）。探活要 20 秒内回包，模型必须在服务起来前就热着。
$ollamaScript = Join-Path $root "start-ollama.ps1"
if (Test-Path $ollamaScript) {
    & "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File $ollamaScript
}

# 1) 服务进程
$listen = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if (-not $listen) {
    Start-Process -FilePath $python `
        -ArgumentList "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "$port" `
        -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput "$root\server.log" -RedirectStandardError "$root\server.err"
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 800
        try { Invoke-WebRequest "http://127.0.0.1:$port/health" -TimeoutSec 2 -UseBasicParsing | Out-Null; break } catch {}
    }
    Write-Output "service: started"
} else {
    Write-Output "service: already running (pid $($listen[0].OwningProcess))"
}

# 2) 公网隧道（quick tunnel 偶发 429，重试几次）
if (-not (Get-Process cloudflared -ErrorAction SilentlyContinue)) {
    for ($try = 1; $try -le 3; $try++) {
        Start-Process -FilePath $cf `
            -ArgumentList "tunnel", "--url", "http://127.0.0.1:$port", "--no-autoupdate" -WindowStyle Hidden `
            -RedirectStandardOutput "C:\Users\ASUS\cloudflared\out.log" -RedirectStandardError $cfLog
        Start-Sleep -Seconds 12
        if (Select-String -Path $cfLog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -ErrorAction SilentlyContinue) {
            Write-Output "tunnel: started"
            break
        }
        Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        if ($try -lt 3) {
            Write-Output "tunnel: attempt $try failed (quick tunnel rate limit), retrying in 45s"
            Start-Sleep -Seconds 45
        } else {
            Write-Output "tunnel: failed after 3 tries, check C:\Users\ASUS\cloudflared\err.log"
        }
    }
} else {
    Write-Output "tunnel: already running"
}

# 3) 输出当前可访问地址
$url = $null
if (Test-Path $cfLog) {
    $m = Select-String -Path $cfLog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -ErrorAction SilentlyContinue | Select-Object -Last 1
    if ($m) { $url = $m.Matches.Value }
}
Write-Output "local : http://127.0.0.1:$port"
if ($url) { Write-Output "public: $url" } else { Write-Output "public: (未取到，查看 cloudflared\err.log)" }

# 4) 把当前地址落到文件，方便随时查看（地址每次重启隧道会变）
$urlFile = Join-Path $root "CURRENT_URL.txt"
if ($url) {
    Set-Content -LiteralPath $urlFile -Value "$url`r`n# generated at: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -Encoding UTF8
}
# 5) sync the public url into the portfolio site repo (no-op when unchanged)
$pub = Join-Path $root "publish-url.ps1"
if (Test-Path $pub) { & $pub }
