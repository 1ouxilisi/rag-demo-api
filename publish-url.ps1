# Sync the current quick-tunnel URL into the portfolio site repo and push only when it changed.
# Called by start-stack.ps1 and retry-tunnel.ps1. Never throws, always exits 0 (the caller is
# the watchdog's lifeline; a git failure must not take it down). ASCII only (PS 5.1 encoding).
#
# Path A: local git repo (pull --ff-only, edit, commit, push with retries).
# Path B: when git / github.com is unreachable, fall back to the GitHub contents API
#         (api.github.com answers while github.com:443 is reset; token comes from the
#         Windows Credential Manager entry GCM stored for https://github.com).
$ErrorActionPreference = 'Continue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

$root = 'C:\Users\ASUS\portfolio-real\deploy-api'
$repo = 'C:\Users\ASUS\pages-site-fresh'
$urlFile = Join-Path $root 'CURRENT_URL.txt'
$siteRepo = '1ouxilisi/1ouxilisi.github.io'
# index.html keeps the live URL in data-api (the visible link points at the stable redirect page
# https://1ouxilisi.github.io/rag-demo/), rag-demo/index.html is that redirect page itself.
$files = @('index.html', 'rag-demo/index.html')

if (-not (Test-Path -LiteralPath $urlFile)) { Write-Output 'publish-url: no CURRENT_URL.txt'; exit 0 }
$url = (Get-Content -LiteralPath $urlFile | Select-Object -First 1).Trim()
if ($url -notmatch '^https://[a-z0-9-]+\.trycloudflare\.com$') {
    Write-Output "publish-url: skip, bad url '$url'"
    exit 0
}

function Get-GhToken {
    # read the token GCM stored in Windows Credential Manager (target: git:https://github.com)
    try {
        if (-not ('CredLite' -as [type])) {
            Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class CredLite {
    [DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    public static extern bool CredRead(string target, int type, int reservedFlag, out IntPtr credential);
    [DllImport("advapi32.dll", SetLastError=true)]
    public static extern void CredFree(IntPtr cred);
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    public struct CREDENTIAL {
        public int Flags; public int Type; public string TargetName; public string Comment;
        public long LastWritten; public int CredentialBlobSize; public IntPtr CredentialBlob;
        public int Persist; public int AttributeCount; public IntPtr Attributes;
        public string TargetAlias; public string UserName;
    }
    public static string Read(string target) {
        IntPtr p = IntPtr.Zero;
        if (!CredRead(target, 1, 0, out p)) return null;
        try {
            CREDENTIAL c = (CREDENTIAL)Marshal.PtrToStructure(p, typeof(CREDENTIAL));
            return Marshal.PtrToStringUni(c.CredentialBlob, c.CredentialBlobSize / 2);
        } finally { CredFree(p); }
    }
}
"@
        }
        $u = $null
        try { $u = [CredLite]::Read('git:https://github.com') } catch {}
        if (-not $u) { try { $u = [CredLite]::Read('git:https://x-access-token@github.com') } catch {} }
        return $u
    } catch { return $null }
}

function Invoke-ApiSync([string]$url) {
    # operate on the REMOTE copy: GET content -> regex replace -> PUT (never sends stale local files)
    $tok = Get-GhToken
    if (-not $tok) { Write-Output 'publish-url: api fallback skipped (no token)'; return }
    $hdr = @{ Authorization = "Bearer $tok"; Accept = 'application/vnd.github+json'; 'User-Agent' = 'rag-demo-api' }
    foreach ($f in $files) {
        try {
            $meta = Invoke-RestMethod -Uri "https://api.github.com/repos/$siteRepo/contents/${f}?ref=main" -Headers $hdr -TimeoutSec 25
            $txt = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(($meta.content -replace '\s', '')))
            $new = [regex]::Replace($txt, 'https://[a-z0-9-]+\.trycloudflare\.com', $url)
            if ($new -eq $txt) { Write-Output "publish-url: api $f already current"; continue }
            $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($new))
            $body = @{ message = 'portfolio: sync live demo url'; content = $b64; sha = $meta.sha; branch = 'main' } | ConvertTo-Json -Compress
            $res = Invoke-RestMethod -Method Put -Uri "https://api.github.com/repos/$siteRepo/contents/$f" -Headers $hdr `
                -Body ([Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json' -TimeoutSec 45
            Write-Output ("publish-url: api pushed {0} -> commit {1}" -f $f, $res.commit.sha.Substring(0, 7))
        } catch {
            Write-Output ("publish-url: api {0} failed - {1}" -f $f, $_.Exception.Message)
        }
    }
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
        Write-Output 'publish-url: trying api fallback'
        Invoke-ApiSync $url
        exit 0
    }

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
        & git add -- $files 2>&1 | Out-Null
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
        if ($i -lt 4) { Start-Sleep -Seconds 15 }
    }
    if ($pushed) {
        Write-Output ("publish-url: pushed {0} -> {1}" -f $url, ($changed -join ','))
    } else {
        Write-Output ("publish-url: git push gave up, trying api fallback -> {0}" -f $url)
        Invoke-ApiSync $url
    }
} catch {
    Write-Output ("publish-url: error - {0}" -f $_.Exception.Message)
    try { Invoke-ApiSync $url } catch {}
} finally {
    Pop-Location
}
exit 0