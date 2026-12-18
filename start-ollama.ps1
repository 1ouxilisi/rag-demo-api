# Keep the local OpenAI-compatible LLM (Ollama + qwen-rag:8b) alive and warm.
# ASCII only on purpose: Windows PowerShell 5.1 mis-parses UTF-8 scripts without BOM.
$ollama = "C:\Users\ASUS\AppData\Local\Programs\Ollama\ollama.exe"
# Unified store: RAG models (bge-m3, qwen-rag:8b) merged into the main ~/.ollama library (2026-12-16).
$models = "C:\Users\ASUS\.ollama\models"
$model  = "qwen-rag:8b"
$port   = 11434

function Test-Port {
    param([int]$p)
    return [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue)
}

function Invoke-Warm {
    param([int]$numpredict)
    $body = "{`"model`":`"$model`",`"messages`":[{`"role`":`"user`",`"content`":`"ping`"}],`"stream`":false,`"keep_alive`":-1,`"options`":{`"num_predict`":$numpredict}}"
    $r = Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/chat" -Method Post -ContentType "application/json" -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 240
    return [bool]$r
}

if (Test-Port $port) {
    try { Invoke-Warm 1 | Out-Null; Write-Output "llm: already warm"; exit 0 } catch {}
    # Port busy but the model does not answer: drop the listener and restart cleanly.
    # The desktop tray app respawns `ollama serve` with its own (broken) model store, so take it down too.
    Get-Process ollama -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Get-Process "ollama app" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
}

if (-not (Test-Path $models)) { New-Item -ItemType Directory -Force -Path $models | Out-Null }
$env:OLLAMA_MODELS = $models
# Without this the model unloads after 5 idle minutes and the next visitor waits ~40 s.
$env:OLLAMA_KEEP_ALIVE = "-1"
# Keep the chat model and the embedding model resident at the same time; otherwise
# loading bge-m3 evicts the 8B and every ask pays a cold start again.
$env:OLLAMA_MAX_LOADED_MODELS = "2"
Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden `
    -RedirectStandardOutput "$PSScriptRoot\ollama.log" -RedirectStandardError "$PSScriptRoot\ollama.err"

for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 700
    if (Test-Port $port) { break }
}
if (-not (Test-Port $port)) { Write-Output "llm: failed to start"; exit 1 }

# First token after a cold load can take ~60 s on this GPU; keep_alive=-1 pins the model in VRAM.
for ($i = 0; $i -lt 6; $i++) {
    try { Invoke-Warm 1 | Out-Null; Write-Output "llm: ready"; exit 0 } catch { Start-Sleep -Seconds 5 }
}
Write-Output "llm: started but warmup failed"
exit 1