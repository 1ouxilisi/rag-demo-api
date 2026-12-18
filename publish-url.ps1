# Sync the current quick-tunnel URL into the portfolio site repo and push only when it changed.
# Called by start-stack.ps1 and retry-tunnel.ps1. Never throws, always exits 0 (the caller is
# the watchdog's lifeline; a git failure must not take it down). ASCII only (PS 5.1 encoding).
$ErrorActionPreference = 'Continue'

$root = 'C:\Users\ASUS\portfolio-real\deploy-api'
$repo = 'C:\Users\ASUS\pages-site-fresh'
$urlFile = Join-Path $root 'CURRENT_URL.txt'

if (-not (Test-Path -LiteralPath $urlFile)) { Write-Output 'publish-url: no CURRENT_URL.txt'; exit 0 }
$url = (Get-Content -LiteralPath $urlFile | Select-Object -First 1).Trim()
if ($url -notmatch '^https://[a-z0-9-]+\.trycloudflare\.com$') {
    Write-Output "publish-url: skip, bad url '$url'"
    exit 0
}

if (-not (Test-Path (Join-Path $repo '.git'))) {
    Write-Output 'publish-url: cloning site repo'
    & git clone https://github.com/1ouxilisi/1ouxilisi.github.io $repo 2>&1 | Out-Null
}

Push-Location -LiteralPath $repo
try {
    $pull = & git pull --ff-only 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        $one = ($pull -replace '\s+', ' ').Trim()
        Write-Output ("publish-url: pull failed ({0}) {1}" -f $LASTEXITCODE, $one)
        exit 0
    }

    $files = @('index.html', 'portfolio-en.html')
    $changed = @()
    foreach ($f in $files) {
        $p = Join-Path $repo $f
        if (-not (Test-Path -LiteralPath $p)) { continue }
        $t = Get-Content -LiteralPath $p -Raw -Encoding UTF8
        $n = [regex]::Replace($t, 'https://[a-z0-9-]+\.trycloudflare\.com', $url)
        if ($n -ne $t) {
            [IO.File]::WriteAllText($p, $n, (New-Object System.Text.UTF8Encoding($false)))
            $changed += $f
        }
    }

    if ($changed.Count -gt 0) {
        & git add -- index.html portfolio-en.html 2>&1 | Out-Null
        $msg = "portfolio: sync live demo url"
        & git -c user.name=1ouxilisi -c user.email=1401360873@qq.com commit -m $msg 2>&1 | Out-Null
    }

    # push when we changed something, or when an earlier run left an unpushed commit behind
    $ahead = (& git rev-list --count origin/main..HEAD 2>$null | Out-String).Trim()
    if ($changed.Count -eq 0 -and ($ahead -notmatch '^[1-9]')) {
        Write-Output 'publish-url: unchanged'
        exit 0
    }

    $pushed = $false
    for ($i = 1; $i -le 4; $i++) {
        $out = & git push origin main 2>&1 | Out-String
        if ($LASTEXITCODE -eq 0) { $pushed = $true; break }
        $err = ($out -replace '\s+', ' ').Trim()
        Write-Output ("publish-url: push attempt {0} failed - {1}" -f $i, $err)
        Start-Sleep -Seconds 20
    }
    if ($pushed) {
        Write-Output ("publish-url: pushed {0} -> {1}" -f $url, ($changed -join ','))
    } else {
        Write-Output ("publish-url: push gave up, commit stays local -> {0}" -f $url)
    }
} catch {
    Write-Output ("publish-url: error - {0}" -f $_.Exception.Message)
} finally {
    Pop-Location
}
exit 0