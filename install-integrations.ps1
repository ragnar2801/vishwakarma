<#
.SYNOPSIS
    Installs Vishwakarma skills (vishwakarma + unity-3d-gamedev), Unity UPM packages (com.vishwakarma.unity and optionally com.vishwakarma.studio), and MCP server into a target Unity project or globally for Claude Code & Antigravity.
.PARAMETER TargetProject
    Optional path to a game workspace (syncs .agent/skills/*, .claude/skills/*, .mcp.json, and Packages/com.vishwakarma.unity when a Unity project is detected; use the UPM Git URL for com.vishwakarma.studio for live updates, or pass -IncludeStudio to embed a local copy).
.PARAMETER Global
    Switch to install all skills and the MCP server globally for both Claude Code and Antigravity.
.PARAMETER SkipUnityPackage
    Switch to skip embedding com.vishwakarma.unity (and com.vishwakarma.studio) into <TargetProject>/Packages/ when TargetProject is a Unity project.
.PARAMETER IncludeStudio
    Switch to also embed unity/com.vishwakarma.studio into <TargetProject>/Packages/com.vishwakarma.studio (UPM Git URL in manifest.json is recommended for live updates).
#>
param(
    [string]$TargetProject = "",
    [switch]$Global,
    [string]$RemoteUrl = "",
    [string]$RemoteToken = "",
    [switch]$SkipUnityPackage,
    [switch]$IncludeStudio
)

$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
$skillsRoot = Join-Path $repoRoot "skills"
$unityPkgSource = Join-Path $repoRoot "unity\com.vishwakarma.unity"
$studioPkgSource = Join-Path $repoRoot "unity\com.vishwakarma.studio"
$pythonExe = Join-Path $repoRoot "backend\.venv\Scripts\python.exe"

function Sync-AllSkillsTo([string]$DestSkillsRoot) {
    New-Item -ItemType Directory -Force -Path $DestSkillsRoot | Out-Null
    foreach ($legacyName in @("model-designer", "threejs-3d-gamedev")) {
        $legacyDir = Join-Path $DestSkillsRoot $legacyName
        if (Test-Path -LiteralPath $legacyDir) {
            Remove-Item -LiteralPath $legacyDir -Recurse -Force
            Write-Output "Removed legacy skill '$legacyName' -> $legacyDir"
        }
    }
    foreach ($skillDir in Get-ChildItem -LiteralPath $skillsRoot -Directory) {
        $targetDir = Join-Path $DestSkillsRoot $skillDir.Name
        if (Test-Path -LiteralPath $targetDir) {
            Remove-Item -LiteralPath $targetDir -Recurse -Force
        }
        Copy-Item -LiteralPath $skillDir.FullName -Destination $targetDir -Recurse -Force
        Write-Output "Installed skill '$($skillDir.Name)' -> $targetDir"
    }
}

function Merge-McpConfigFile([string]$ConfigPath) {
    $parent = Split-Path -Parent $ConfigPath
    New-Item -ItemType Directory -Force -Path $parent | Out-Null

    $rootObj = @{ mcpServers = @{} }
    if (Test-Path -LiteralPath $ConfigPath) {
        $raw = (Get-Content -LiteralPath $ConfigPath -Raw -ErrorAction SilentlyContinue)
        if ($raw -and $raw.Trim().Length -gt 0) {
            $parsed = $raw | ConvertFrom-Json
            $existingServers = @{}
            if ($null -ne $parsed.mcpServers) {
                foreach ($prop in $parsed.mcpServers.PSObject.Properties) {
                    if ($prop.Name -ne "model-designer") {
                        $existingServers[$prop.Name] = $prop.Value
                    }
                }
            }
            $rootObj["mcpServers"] = $existingServers
        }
    }

    if ($RemoteUrl) {
        $normalizedUrl = $RemoteUrl.Trim().TrimEnd('/')
        if (-not $normalizedUrl.EndsWith("/mcp")) {
            $normalizedUrl = "$normalizedUrl/mcp"
        }
        $entry = @{ serverUrl = $normalizedUrl }
        if ($RemoteToken) {
            $entry["headers"] = @{ Authorization = "Bearer $($RemoteToken.Trim())" }
        }
        $rootObj["mcpServers"]["vishwakarma"] = $entry
    } else {
        $rootObj["mcpServers"]["vishwakarma"] = @{
            command = $pythonExe
            args    = @("-m", "vishwakarma.interfaces.mcp_server")
            env     = @{
                PYTHONNOUSERSITE = "1"
                PYTHONUTF8       = "1"
            }
        }
    }

    $jsonText = $rootObj | ConvertTo-Json -Depth 8
    [System.IO.File]::WriteAllText($ConfigPath, $jsonText + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
    Write-Output "Updated MCP server config -> $ConfigPath"
}

if ($TargetProject) {
    $resolvedTarget = (Resolve-Path -LiteralPath $TargetProject).Path
    Sync-AllSkillsTo (Join-Path $resolvedTarget ".agent\skills")
    Sync-AllSkillsTo (Join-Path $resolvedTarget ".claude\skills")
    Merge-McpConfigFile (Join-Path $resolvedTarget ".mcp.json")

    $unityManifest = Join-Path $resolvedTarget "Packages\manifest.json"
    $unityVersion  = Join-Path $resolvedTarget "ProjectSettings\ProjectVersion.txt"
    if ((-not $SkipUnityPackage) -and (Test-Path -LiteralPath $unityManifest) -and (Test-Path -LiteralPath $unityVersion) -and (Test-Path -LiteralPath $unityPkgSource)) {
        $destPkg = Join-Path $resolvedTarget "Packages\com.vishwakarma.unity"
        if (Test-Path -LiteralPath $destPkg) {
            Remove-Item -LiteralPath $destPkg -Recurse -Force
        }
        Copy-Item -LiteralPath $unityPkgSource -Destination $destPkg -Recurse -Force
        Write-Output "Installed embedded Unity package 'com.vishwakarma.unity' -> $destPkg"

        if ($IncludeStudio -and (Test-Path -LiteralPath $studioPkgSource)) {
            $destStudioPkg = Join-Path $resolvedTarget "Packages\com.vishwakarma.studio"
            if (Test-Path -LiteralPath $destStudioPkg) {
                Remove-Item -LiteralPath $destStudioPkg -Recurse -Force
            }
            Copy-Item -LiteralPath $studioPkgSource -Destination $destStudioPkg -Recurse -Force
            Write-Output "Installed embedded Unity package 'com.vishwakarma.studio' -> $destStudioPkg"
        }
    }
}

if ($Global) {
    # 1. Antigravity global skills & MCP configs (~/.gemini/config/ & ~/.gemini/antigravity/)
    Sync-AllSkillsTo (Join-Path $env:USERPROFILE ".gemini\config\skills")
    Merge-McpConfigFile (Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json")
    Merge-McpConfigFile (Join-Path $env:USERPROFILE ".gemini\antigravity\mcp_config.json")

    # 2. Claude Code global skills (~/.claude/skills/)
    Sync-AllSkillsTo (Join-Path $env:USERPROFILE ".claude\skills")

    # 3. Claude Code user-scoped MCP server via official CLI
    $claudeCmd = Get-Command claude -ErrorAction SilentlyContinue
    if ($claudeCmd) {
        $prevErr = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & $claudeCmd.Source mcp remove --scope user model-designer *> $null
        & $claudeCmd.Source mcp remove --scope user vishwakarma *> $null
        $ErrorActionPreference = $prevErr
        if ($RemoteUrl) {
            $normalizedUrl = $RemoteUrl.Trim().TrimEnd('/')
            if (-not $normalizedUrl.EndsWith("/mcp")) { $normalizedUrl = "$normalizedUrl/mcp" }
            if ($RemoteToken) {
                & $claudeCmd.Source mcp add --scope user --transport http vishwakarma $normalizedUrl --header "Authorization: Bearer $($RemoteToken.Trim())"
            } else {
                & $claudeCmd.Source mcp add --scope user --transport http vishwakarma $normalizedUrl
            }
        } else {
            & $claudeCmd.Source mcp add --scope user vishwakarma -e PYTHONNOUSERSITE=1 -e PYTHONUTF8=1 -- $pythonExe -m vishwakarma.interfaces.mcp_server
        }
        Write-Output "Registered user-scoped MCP server 'vishwakarma' in Claude Code."
    } else {
        Write-Warning "Claude CLI not found on PATH; skipped 'claude mcp add --scope user'."
    }
}

if (-not $TargetProject -and -not $Global) {
    Write-Output "Usage:"
    Write-Output "  .\install-integrations.ps1 -Global"
    Write-Output "  .\install-integrations.ps1 -TargetProject C:\path\to\my-unity-game"
}
