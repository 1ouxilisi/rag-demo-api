# Retry the Cloudflare quick tunnel until it provisions, then record the URL.
# Quick tunnels get HTTP 429 when too many are created from one IP in a short window,
# so this waits it out instead of failing the whole stack startup.
# Runs detached from the watchdog: writes tunnel-retry.lock (pid) while active.
# ASCII only (PS 5.1 encoding safety).
$ErrorActionPreference = 'Continue'
$root    = "C:\Users\ASUS\portfolio-real\deploy-api"
$cf      = "C:\Users\ASUS\cloudflared\cloudflared.exe"
$cfLog   = "C:\Users\ASUS\cloudflared\err.log"
$port    = 8010
$urlFile = Join-Path $root "CURRENT_URL.txt"
$lock    = Join-Path $root "tunnel-retry.lock"
$tlog    = Join-Path $root "tunnel-retry.log"

# one retry helper at a time
if (Test-Path -LiteralPath $lock) {
    $old = (Get-Content -LiteralPath $lock -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($old -and (Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue)) { exit 0 }
}
Set-Content -LiteralPath $lock -Value $PID -Encoding ASCII

function Publish-Url {
    $pub = Join-Path $root "publish-url.ps1"
    if (-not (Test-Path -LiteralPath $pub)) { return }
    try {
        $out = & $pub 2>&1 | Out-String
        Add-Content -LiteralPath $tlog -Value ("{0} publish-url: {1}" -f (Get-Date -Format 'HH:mm:ss'), ($out -replace '\s+', ' ').Trim())
    } catch {
        Add-Content -LiteralPath $tlog -Value ("{0} publish-url error: {1}" -f (Get-Date -Format 'HH:mm:ss'), $_.Exception.Message)
    }
}

try {
    # 24 tries, ~5 min apart: covers a bit over two hours of 429 window
    for ($i = 1; $i -le 24; $i++) {
        if (Get-Process cloudflared -ErrorAction SilentlyContinue) {
            $m = Select-String -Path $cfLog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -ErrorAction SilentlyContinue | Select-Object -Last 1
            if ($m) {
                Set-Content -LiteralPath $urlFile -Value "$($m.Matches.Value)`r`n# generated at: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -Encoding UTF8
                Add-Content -LiteralPath $tlog -Value "$(Get-Date -Format 'HH:mm:ss') OK $($m.Matches.Value)"
                Publish-Url
                exit 0
            }
            Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        }
        Start-Process -FilePath $cf -ArgumentList "tunnel", "--url", "http://127.0.0.1:$port", "--no-autoupdate" -WindowStyle Hidden `
            -RedirectStandardOutput "C:\Users\ASUS\cloudflared\out.log" -RedirectStandardError $cfLog
        Start-Sleep -Seconds 20
        $m = Select-String -Path $cfLog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -ErrorAction SilentlyContinue | Select-Object -Last 1
        if ($m) {
            Set-Content -LiteralPath $urlFile -Value "$($m.Matches.Value)`r`n# generated at: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -Encoding UTF8
            Add-Content -LiteralPath $tlog -Value "$(Get-Date -Format 'HH:mm:ss') OK $($m.Matches.Value)"
            Publish-Url
            exit 0
        }
        Add-Content -LiteralPath $tlog -Value "$(Get-Date -Format 'HH:mm:ss') try $i failed"
        Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        if ($i -lt 24) { Start-Sleep -Seconds 300 }
    }
    Add-Content -LiteralPath $tlog -Value "$(Get-Date -Format 'HH:mm:ss') gave up after 24 tries"
} finally {
    Remove-Item -LiteralPath $lock -ErrorAction SilentlyContinue
}
exit 1