# Retry the Cloudflare quick tunnel until it provisions, then record the URL.
# Quick tunnels get HTTP 429 when too many are created from one IP in a short window,
# so this waits it out instead of failing the whole stack startup.
$root   = "C:\Users\ASUS\portfolio-real\deploy-api"
$cf     = "C:\Users\ASUS\cloudflared\cloudflared.exe"
$cfLog  = "C:\Users\ASUS\cloudflared\err.log"
$port   = 8010
$urlFile = Join-Path $root "CURRENT_URL.txt"

for ($i = 1; $i -le 12; $i++) {
    if (Get-Process cloudflared -ErrorAction SilentlyContinue) {
        $m = Select-String -Path $cfLog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -ErrorAction SilentlyContinue | Select-Object -Last 1
        if ($m) { Set-Content -LiteralPath $urlFile -Value "$($m.Matches.Value)`r`n# generated at: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -Encoding UTF8; exit 0 }
        Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    }
    Start-Process -FilePath $cf -ArgumentList "tunnel", "--url", "http://127.0.0.1:$port", "--no-autoupdate" -WindowStyle Hidden `
        -RedirectStandardOutput "C:\Users\ASUS\cloudflared\out.log" -RedirectStandardError $cfLog
    Start-Sleep -Seconds 20
    $m = Select-String -Path $cfLog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -ErrorAction SilentlyContinue | Select-Object -Last 1
    if ($m) {
        Set-Content -LiteralPath $urlFile -Value "$($m.Matches.Value)`r`n# generated at: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -Encoding UTF8
        Add-Content -LiteralPath (Join-Path $root "tunnel-retry.log") -Value "$(Get-Date -Format 'HH:mm:ss') OK $($m.Matches.Value)"
        exit 0
    }
    Add-Content -LiteralPath (Join-Path $root "tunnel-retry.log") -Value "$(Get-Date -Format 'HH:mm:ss') try $i failed"
    Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 540
}
exit 1