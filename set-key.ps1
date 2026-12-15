# 写入 LLM / Embedding API Key 并验证（Key 不经过聊天，也不进仓库）
# 用法：
#   .\set-key.ps1              # 交互式，粘贴后不回显
#   .\set-key.ps1 -Key "sk-..."  # 也行，但会留在命令历史里

param(
    [string]$Key
)

$ErrorActionPreference = "Stop"
$root   = "C:\Users\ASUS\portfolio-real\deploy-api"
$envFile = Join-Path $root ".env"
$port    = 8010

if (-not $Key) {
    $sec = Read-Host "粘贴硅基流动 API Key（输入不回显）" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $Key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

$Key = ($Key -replace "\s", "").Trim()
if ($Key.Length -lt 20) { Write-Error "Key 太短，像是没粘贴完整（$($Key.Length) 字符）"; exit 1 }
if ($Key -notmatch "^(sk|pk)-") { Write-Warning "不是 sk-/pk- 开头，请确认复制的是 API Key 而不是密钥 ID" }

# 备份后改写 .env（保留其他行，只替换/追加 LLM_KEY 与 EMB_KEY）
if (Test-Path $envFile) { Copy-Item $envFile "$envFile.bak" -Force }
$lines = @()
if (Test-Path $envFile) { $lines = Get-Content -LiteralPath $envFile -Encoding UTF8 }

function Set-KeyLine($lines, $name, $value) {
    $found = $false
    $out = foreach ($l in $lines) {
        if ($l -match "^\s*$name\s*=") { $found = $true; "$name=$value" } else { $l }
    }
    if (-not $found) { $out = @($out) + "$name=$value" }
    return $out
}

$lines = Set-KeyLine $lines "LLM_KEY" $Key
$lines = Set-KeyLine $lines "EMB_KEY" $Key
[IO.File]::WriteAllLines($envFile, $lines, (New-Object System.Text.UTF8Encoding($false)))
"已写入 .env（原文件备份为 .env.bak）"

# 重启服务让新 Key 生效
$c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($c) { Stop-Process -Id $c[0].OwningProcess -Force; Start-Sleep -Seconds 2 }
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "start-stack.ps1")

# 等探活结果：最多 40 秒
"等待模型探活…"
$status = $null
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 2
    try {
        $h = Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 5
        $status = $h.llm_status
        if ($status -eq "ready" -or $status -eq "invalid") { break }
    } catch {}
}

$h = Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 10
"llm_status : $($h.llm_status)"
"answer_mode: $($h.answer_mode)"
if ($h.llm_error) { "llm_error  : $($h.llm_error)" }
"dense      : $($h.dense_status)"

if ($h.llm_status -eq "ready") {
    "`n成功：已切到生成式回答。打开页面问一句，右下角显示「回答方式 生成式回答」即生效。"
} else {
    "`n未通过。若仍是 401 / 30014 Token is invalid，说明这把 Key 也没在服务端生效——回控制台确认列表里真的出现了新 Key。"
}