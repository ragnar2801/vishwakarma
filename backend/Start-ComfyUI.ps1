$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
try {
    $running = Invoke-RestMethod -Uri 'http://127.0.0.1:8188/system_stats' -TimeoutSec 2
} catch {
    $running = $null
}
if ($running.system) {
    Start-Process 'http://127.0.0.1:8188'
    exit 0
}
$env:HF_HOME = Join-Path $PSScriptRoot '.cache\huggingface'
$env:TORCH_HOME = Join-Path $PSScriptRoot '.cache\torch'
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONUTF8 = '1'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'The project Python environment is missing.' }
New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$PID | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'logs\server.pid')
Set-Location -LiteralPath (Join-Path $PSScriptRoot 'ComfyUI')
& $python -s main.py --listen 127.0.0.1 --port 8188 --lowvram --reserve-vram 1.5 --use-pytorch-cross-attention --disable-pinned-memory --disable-dynamic-vram --disable-comfy-compiler --auto-launch
exit $LASTEXITCODE
