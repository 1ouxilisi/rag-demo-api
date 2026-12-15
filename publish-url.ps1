# Sync the current quick-tunnel URL into the portfolio site repo and push only when it changed.
# Called by start-stack.ps1 after the tunnel is up. ASCII only on purpose (PS 5.1 encoding).
$ErrorActionPreference = 'Stop'

$root = 'C:\Users\ASUS\portfolio-real\deploy-api'
$repo = 'C:\Users\ASUS\pages-site-fresh'
$urlFile = Join-Path $root 'CURRENT_URL.txt'

if (-not (Test-Path $urlFile)) { Write-Output 'publish-url: no CURRENT_URL.txt'; exit 0 }
$url = (Get-Content -LiteralPath $urlFile | Select-Object -First 1).Trim()
if ($url -notmatch '^https://[a-z0-9-]+\.trycloudflare\.com$') {
    Write-Output "publish-url: skip, bad url '$url'"
    exit 0
}

if (-not (Test-Path (Join-Path $repo '.git'))) {
    Write-Output "publish-url: cloning site repo"
    git clone https://github.com/1ouxilisi/1ouxilisi.github.io $repo 2>&1 | Out-Null
}

Push-Location $repo
try {
    git pull --ff-only 2>&1 | Out-Null
    $files = @('index.html', 'portfolio-en.html')
    $changed = @()
    foreach ($f in $files) {
        $p = Join-Path $repo $f
        if (-not (Test-Path $p)) { continue }
        $t = Get-Content -LiteralPath $p -Raw -Encoding UTF8
        $n = [regex]::Replace($t, 'https://[a-z0-9-]+\.trycloudflare\.com', $url)
        if ($n -ne $t) {
            [IO.File]::WriteAllText($p, $n, (New-Object System.Text.UTF8Encoding($false)))
            $changed += $f
        }
    }
    if ($changed.Count -eq 0) {
        Write-Output 'publish-url: unchanged'
    } else {
        git add -- index.html portfolio-en.html
        git -c user.name='1ouxilisi' -c user.email='1401360873@qq.com' commit -m "portfolio: sync live demo url" 2>&1 | Out-Null
        git push origin main 2>&1 | Out-Null
        Write-Output ("publish-url: pushed {0} -> {1}" -f $url, ($changed -join ','))
    }
} finally {
    Pop-Location
}