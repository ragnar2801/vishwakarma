<#
.SYNOPSIS
    Starts Vishwakarma in Remote Mode (Streamable HTTP MCP + Artifact Server + Cloudflare Tunnel).
    When working locally on this PC, you do NOT need to run this script — use local stdio MCP / CLI as usual.
.PARAMETER Port
    Local port for the HTTP MCP server (default: 8765).
.PARAMETER HostAddress
    Bind address for the HTTP MCP server (default: 127.0.0.1 — exposed only via tunnel).
.PARAMETER Token
    Optional Bearer token override. If omitted, reuses or auto-generates backend\logs\remote-token.txt.
.PARAMETER RotateToken
    Generate and save a fresh Bearer token.
.PARAMETER NoTunnel
    Run only the local HTTP MCP server without starting cloudflared (useful for Tailscale or LAN).
.PARAMETER CloudflareTunnelToken
    Optional Cloudflare Named Tunnel token (from Zero Trust dashboard) for a permanent custom domain URL.
.PARAMETER PublicUrl
    Optional public base URL override (auto-detected from Cloudflare headers when omitted).
#>
param(
    [int]$Port = 8765,
    [string]$HostAddress = "127.0.0.1",
    [string]$Token = "",
    [switch]$RotateToken,
    [switch]$NoTunnel,
    [string]$CloudflareTunnelToken = "",
    [string]$PublicUrl = ""
)

$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
$pythonExe = Join-Path $repoRoot "backend\.venv\Scripts\python.exe"
$logsDir = Join-Path $repoRoot "backend\logs"
$tokenFile = Join-Path $logsDir "remote-token.txt"

if (-not (Test-Path -LiteralPath $pythonExe)) {
    throw "Backend Python venv not found at: $pythonExe"
}
New-Item -ItemType Directory -Force -Path $logsDir | Out-Null

function Resolve-CloudflaredExe {
    $cmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path $env:ProgramFiles "cloudflared\cloudflared.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "cloudflared\cloudflared.exe"),
        (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\cloudflared.exe")
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path -LiteralPath $c)) { return $c }
    }
    return $null
}

function New-RandomToken {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
    $b64 = [Convert]::ToBase64String($bytes)
    return $b64.Replace('+', '-').Replace('/', '_').TrimEnd('=')
}

# 1. Resolve or generate Bearer token (stored in gitignored backend\logs\remote-token.txt)
if (-not $Token) {
    if ($env:VISHWAKARMA_API_TOKEN -and -not $RotateToken) {
        $Token = $env:VISHWAKARMA_API_TOKEN.Trim()
    } elseif ((Test-Path -LiteralPath $tokenFile) -and -not $RotateToken) {
        $Token = (Get-Content -LiteralPath $tokenFile -Raw).Trim()
    } else {
        $Token = New-RandomToken
        [System.IO.File]::WriteAllText($tokenFile, $Token + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
        Write-Host "Generated new API token -> $tokenFile" -ForegroundColor Cyan
    }
}

$cloudflaredExe = $null
if (-not $NoTunnel) {
    $cloudflaredExe = Resolve-CloudflaredExe
    if (-not $cloudflaredExe) {
        throw "cloudflared was not found. Install it with: winget install --id Cloudflare.cloudflared -e"
    }
}

$serverProc = $null
$tunnelProc = $null
$serverStdErr = Join-Path $logsDir "remote-mcp-stderr.log"
$tunnelStdErr = Join-Path $logsDir "cloudflared-stderr.log"

try {
    # 2. Launch the Streamable HTTP MCP + Artifact server
    $env:PYTHONNOUSERSITE = "1"
    $env:PYTHONUTF8 = "1"
    $env:VISHWAKARMA_API_TOKEN = $Token

    $serverArgs = @(
        "-m", "vishwakarma.interfaces.http_mcp_server",
        "--host", $HostAddress,
        "--port", "$Port"
    )
    if ($PublicUrl) {
        $serverArgs += @("--public-url", $PublicUrl)
    }

    Write-Host "Starting Vishwakarma Remote MCP server on http://${HostAddress}:${Port} ..." -ForegroundColor Cyan
    $serverProc = Start-Process -FilePath $pythonExe `
        -ArgumentList $serverArgs `
        -WorkingDirectory $repoRoot `
        -NoNewWindow `
        -PassThru `
        -RedirectStandardError $serverStdErr

    # Wait for /health to come up
    $healthy = $false
    # Up to 60 s: the first start after boot imports the TRELLIS.2 add-on stack (open3d, meshlib, triton)
    for ($i = 0; $i -lt 120; $i++) {
        if ($serverProc.HasExited) {
            $errText = if (Test-Path $serverStdErr) { Get-Content $serverStdErr -Raw } else { "" }
            throw "Remote MCP server exited prematurely (code $($serverProc.ExitCode)).`n$errText"
        }
        try {
            $res = Invoke-RestMethod -Uri "http://127.0.0.1:${Port}/health" -TimeoutSec 2
            if ($res.status -eq "ok") { $healthy = $true; break }
        } catch {}
        Start-Sleep -Milliseconds 500
    }
    if (-not $healthy) {
        throw "Timed out waiting for http://127.0.0.1:${Port}/health"
    }

    $liveBaseUrl = if ($PublicUrl) { $PublicUrl.TrimEnd('/') } else { "http://${HostAddress}:${Port}" }

    # 3. Launch Cloudflare Tunnel (unless -NoTunnel)
    if (-not $NoTunnel) {
        if (Test-Path -LiteralPath $tunnelStdErr) { Remove-Item -LiteralPath $tunnelStdErr -Force }
        if ($CloudflareTunnelToken) {
            Write-Host "Starting Cloudflare Named Tunnel ..." -ForegroundColor Cyan
            $tunnelArgs = @("tunnel", "--no-autoupdate", "run", "--token", $CloudflareTunnelToken)
        } else {
            Write-Host "Starting Cloudflare Quick Tunnel -> http://127.0.0.1:${Port} ..." -ForegroundColor Cyan
            $tunnelArgs = @("tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:${Port}")
        }

        $tunnelProc = Start-Process -FilePath $cloudflaredExe `
            -ArgumentList $tunnelArgs `
            -WorkingDirectory $repoRoot `
            -NoNewWindow `
            -PassThru `
            -RedirectStandardError $tunnelStdErr

        if (-not $CloudflareTunnelToken) {
            $urlRegex = [regex]'https://[a-z0-9-]+\.trycloudflare\.com'
            for ($i = 0; $i -lt 40; $i++) {
                if ($tunnelProc.HasExited) {
                    $tErr = if (Test-Path $tunnelStdErr) { Get-Content $tunnelStdErr -Raw } else { "" }
                    throw "cloudflared exited prematurely (code $($tunnelProc.ExitCode)).`n$tErr"
                }
                if (Test-Path -LiteralPath $tunnelStdErr) {
                    $content = Get-Content -LiteralPath $tunnelStdErr -Raw -ErrorAction SilentlyContinue
                    if ($content) {
                        $m = $urlRegex.Match($content)
                        if ($m.Success) {
                            $liveBaseUrl = $m.Value
                            break
                        }
                    }
                }
                Start-Sleep -Milliseconds 500
            }
        }
    }

    $mcpUrl = "$liveBaseUrl/mcp"
    $uploadUrl = "$liveBaseUrl/upload"
    $healthUrl = "$liveBaseUrl/health"

    Write-Host ""
    Write-Host "==================================================================" -ForegroundColor Green
    Write-Host "  Vishwakarma Remote MCP Server is LIVE" -ForegroundColor Green
    Write-Host "==================================================================" -ForegroundColor Green
    Write-Host "  MCP Endpoint : $mcpUrl"
    Write-Host "  Upload URL   : $uploadUrl"
    Write-Host "  Health URL   : $healthUrl"
    Write-Host "  Bearer Token : $Token"
    Write-Host ""
    Write-Host "--- Claude Code (run on laptop / remote machine) -----------------" -ForegroundColor Yellow
    Write-Host "claude mcp add --transport http vishwakarma `"$mcpUrl`" --header `"Authorization: Bearer $Token`""
    Write-Host ""
    Write-Host "--- Antigravity / .mcp.json snippet ------------------------------" -ForegroundColor Yellow
    $snippet = @{
        mcpServers = @{
            vishwakarma = @{
                serverUrl = $mcpUrl
                headers   = @{
                    Authorization = "Bearer $Token"
                }
            }
        }
    } | ConvertTo-Json -Depth 6
    Write-Host $snippet
    Write-Host "==================================================================" -ForegroundColor Green
    Write-Host "Press Ctrl+C (or close this window) to stop both the tunnel and the remote MCP server." -ForegroundColor Cyan
    Write-Host ""
    Write-Host "--- Live remote activity -----------------------------------------" -ForegroundColor Yellow
    . (Join-Path $repoRoot "remote-activity.ps1")
    Write-RemoteEvent "STATUS    hosting is ON - waiting for the remote user" "Cyan"

    # Keep running until Ctrl+C or a child exits, printing remote activity as it happens
    while ($true) {
        try { Update-RemoteActivity } catch { }
        if ($serverProc.HasExited) {
            Write-Warning "Remote MCP server exited (code $($serverProc.ExitCode))."
            break
        }
        if ($tunnelProc -and $tunnelProc.HasExited) {
            Write-Warning "cloudflared exited (code $($tunnelProc.ExitCode))."
            break
        }
        Start-Sleep -Seconds 1
    }
} finally {
    Write-Host "`nShutting down Vishwakarma Remote Mode..." -ForegroundColor Cyan
    if ($tunnelProc -and -not $tunnelProc.HasExited) {
        Stop-Process -Id $tunnelProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($serverProc -and -not $serverProc.HasExited) {
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
}
