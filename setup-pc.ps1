<#
.SYNOPSIS
    Sets up Vishwakarma on top of an existing ComfyUI installation (or installs ComfyUI if none is found).
.PARAMETER ComfyDir
    Optional path to an existing ComfyUI folder (e.g. C:\ComfyUI or C:\ComfyUI_windows_portable\ComfyUI).
    Auto-detects common ComfyUI paths if omitted.
.PARAMETER ComfyUrl
    Optional URL of an already-running ComfyUI server (default: http://127.0.0.1:8188).
.PARAMETER Model
    3D model / workflow recipe to provision into ComfyUI (default: trellis2).
    Options: trellis2, trellis2-int8, hunyuan3d-2.1, hunyuan3d-2.0, hunyuan3d-2.0-turbo,
             hunyuan3d-2.0-mini-turbo, sf3d, tripo-api, none.
.PARAMETER PaintModel
    Paint model for two-stage Hunyuan3D 2.0 recipes (default: auto).
.PARAMETER Backend
    Compute backend for Vishwakarma's venv: auto (default), directml, rocm, cuda, cpu.
.PARAMETER WithRemoteTunnel
    Also install cloudflared so .\start-remote-mcp.ps1 can expose Vishwakarma over HTTPS.
.PARAMETER InstallGlobalMcp
    Register Vishwakarma skills & local MCP server globally for Claude Code & Antigravity.
.PARAMETER SkipBlender
    Skip automatic Blender check/install via winget.
#>
param(
    [string]$ComfyDir = "",
    [string]$ComfyUrl = "",
    [string]$Model = "trellis2",
    [string]$PaintModel = "auto",
    [ValidateSet("auto", "directml", "rocm", "cuda", "cpu")]
    [string]$Backend = "auto",
    [switch]$WithRemoteTunnel,
    [switch]$InstallGlobalMcp,
    [switch]$SkipBlender
)

$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
Set-Location -LiteralPath $repoRoot

# 1. Ensure Python 3.11+ is available to bootstrap backend\.venv
$bootstrapPy = $null
$venvPy = Join-Path $repoRoot "backend\.venv\Scripts\python.exe"
if (Test-Path -LiteralPath $venvPy) {
    $bootstrapPy = $venvPy
} else {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $bootstrapPy = $pyCmd.Source
    } else {
        Write-Host "[setup-pc] Installing Python 3.12 via winget ..." -ForegroundColor Cyan
        winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
        $bootstrapPy = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
        if (-not (Test-Path -LiteralPath $bootstrapPy)) {
            $bootstrapPy = (Get-Command python).Source
        }
    }
}

# 2. Ensure Headless Blender (4.2+ / 5.x) for rigging & animation
if (-not $SkipBlender) {
    $hasBlender = (Get-Command blender -ErrorAction SilentlyContinue) -or
                  (Get-ChildItem "$env:ProgramFiles\Blender Foundation\Blender*\blender.exe" -ErrorAction SilentlyContinue)
    if (-not $hasBlender) {
        Write-Host "[setup-pc] Installing Blender via winget ..." -ForegroundColor Cyan
        winget install --id BlenderFoundation.Blender -e --accept-source-agreements --accept-package-agreements
    }
}

# 3. Optional Cloudflare Tunnel CLI for Remote Mode
if ($WithRemoteTunnel) {
    $hasCf = (Get-Command cloudflared -ErrorAction SilentlyContinue) -or
             (Test-Path "$env:ProgramFiles\cloudflared\cloudflared.exe") -or
             (Test-Path "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe")
    if (-not $hasCf) {
        Write-Host "[setup-pc] Installing cloudflared via winget ..." -ForegroundColor Cyan
        winget install --id Cloudflare.cloudflared -e --accept-source-agreements --accept-package-agreements
    }
}

# 4. Run cross-GPU Python setup orchestrator
$pyArgs = @(
    (Join-Path $repoRoot "setup_pc.py"),
    "--backend", $Backend,
    "--model", $Model,
    "--paint-model", $PaintModel
)
if ($ComfyDir) { $pyArgs += @("--comfy-dir", $ComfyDir) }
if ($ComfyUrl) { $pyArgs += @("--comfy-url", $ComfyUrl) }

& $bootstrapPy @pyArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 5. Optionally register global skills + MCP
if ($InstallGlobalMcp) {
    & (Join-Path $repoRoot "install-integrations.ps1") -Global
}
