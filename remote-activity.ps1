<#
.SYNOPSIS
    Live view of Remote Mode activity: who connects, which tools run, uploads, GPU jobs and results.
.DESCRIPTION
    Run on its own to open a live activity feed next to an already-running hosting session:
        powershell -ExecutionPolicy Bypass -File .\remote-activity.ps1
    start-remote-mcp.ps1 dot-sources this file and calls Update-RemoteActivity every second,
    so the same feed appears in the hosting window under the endpoint and token.
    Press Ctrl+C to close the feed (it never stops the hosting itself).
#>
param(
    [int]$GpuCheckSeconds = 10
)

$script:RaRepo = $PSScriptRoot
$script:RaLogs = Join-Path $PSScriptRoot "backend\logs"
$script:RaRemote = Join-Path $PSScriptRoot "output\remote"
$script:RaOffsets = @{}
$script:RaSeen = @{}
$script:RaGpuBusy = $null
$script:RaLastGpuCheck = [datetime]::MinValue

function Write-RemoteEvent {
    param([string]$Text, [string]$Color = "Gray")
    Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Text) -ForegroundColor $Color
}

function Read-NewLogLines {
    # Returns lines appended to $Path since the last call (handles the log being recreated).
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    $len = (Get-Item -LiteralPath $Path).Length
    $start = if ($script:RaOffsets.ContainsKey($Path)) { $script:RaOffsets[$Path] } else { $len }
    if ($len -lt $start) { $start = 0 }
    $script:RaOffsets[$Path] = $len
    if ($len -eq $start) { return @() }
    try {
        $fs = [System.IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
        try {
            [void]$fs.Seek($start, 'Begin')
            $buf = New-Object byte[] ($len - $start)
            $read = $fs.Read($buf, 0, $buf.Length)
            $text = [System.Text.Encoding]::UTF8.GetString($buf, 0, $read)
        } finally { $fs.Dispose() }
    } catch { return @() }
    # ComfyUI writes ANSI colours and \r progress bars; keep plain lines only.
    $text = $text -replace "\x1b\[[0-9;]*m", ""
    return $text -split "[\r\n]+" | Where-Object { $_.Trim() }
}

function Update-NewFiles {
    param([string]$Dir, [string]$Filter, [string]$Label, [string]$Color, [switch]$Recurse)
    if (-not (Test-Path -LiteralPath $Dir)) { return }
    $files = Get-ChildItem -LiteralPath $Dir -Filter $Filter -File -Recurse:$Recurse -ErrorAction SilentlyContinue
    foreach ($f in $files) {
        if (-not $script:RaSeen.ContainsKey($f.FullName)) {
            $script:RaSeen[$f.FullName] = $true
            if ($script:RaPrimed) {
                $shown = if ($Recurse) { "$($f.Directory.Name)\$($f.Name)" } else { $f.Name }
                Write-RemoteEvent ("{0} {1} ({2} KB)" -f $Label, $shown, [int]($f.Length / 1KB)) $Color
            }
        }
    }
}

function Update-GpuState {
    if (((Get-Date) - $script:RaLastGpuCheck).TotalSeconds -lt $GpuCheckSeconds) { return }
    $script:RaLastGpuCheck = Get-Date
    try {
        # ROCm compute does not always show in Windows engine counters, so VRAM use decides "busy" too.
        $util = [Math]::Min(100, ((Get-Counter '\GPU Engine(*)\Utilization Percentage' -ErrorAction Stop).CounterSamples |
            Measure-Object CookedValue -Sum).Sum)
        $vram = ((Get-Counter '\GPU Adapter Memory(*)\Dedicated Usage' -ErrorAction Stop).CounterSamples |
            Measure-Object CookedValue -Maximum).Maximum / 1GB
    } catch { return }
    $busy = $util -gt 30 -or $vram -gt 6
    if ($busy -ne $script:RaGpuBusy) {
        $script:RaGpuBusy = $busy
        if ($busy) { Write-RemoteEvent ("GPU       busy - {0:N0}% load, {1:N1} GB VRAM in use" -f $util, $vram) "Magenta" }
        else { Write-RemoteEvent ("GPU       idle - {0:N1} GB VRAM in use" -f $vram) "DarkGray" }
    }
}

function Update-RemoteActivity {
    # Remote MCP server: one line per connect / tool call / upload / download / rejected attempt.
    foreach ($line in Read-NewLogLines (Join-Path $script:RaLogs "remote-mcp-stderr.log")) {
        if ($line -match "^\[\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d)\] (.*)$") {
            $msg = $Matches[2]
            $color = switch -Regex ($msg) {
                "^REJECTED" { "Red" } "FAILED" { "Red" } "^CONNECT" { "Green" } "^UPLOAD" { "Cyan" }
                "^DOWNLOAD" { "Cyan" } "done in" { "Green" } default { "White" }
            }
            Write-RemoteEvent $msg $color
        } elseif ($line -match "Traceback|Error|Exception") {
            Write-RemoteEvent "SERVER    $line" "Red"
        }
    }
    # ComfyUI: GPU job lifecycle and failures.
    foreach ($line in Read-NewLogLines (Join-Path $script:RaLogs "comfyui-stderr.log")) {
        if ($line -match "got prompt") { Write-RemoteEvent "JOB       started on GPU" "Yellow" }
        elseif ($line -match "Prompt executed in (.+)$") { Write-RemoteEvent "JOB       finished in $($Matches[1].Trim())" "Green" }
        elseif ($line -match "Exception during processing !!! (.*)$") { Write-RemoteEvent "JOB       FAILED - $($Matches[1])" "Red" }
        elseif ($line -match "Requested to load (\S+)") { Write-RemoteEvent "JOB       loading $($Matches[1])" "DarkYellow" }
        elseif ($line -match "To see the GUI go to") { Write-RemoteEvent "COMFYUI   started (ready for GPU jobs)" "DarkYellow" }
    }
    # Files arriving from / produced for the remote user.
    Update-NewFiles (Join-Path $script:RaRemote "uploads") "*" "FILE IN  " "Cyan"
    Update-NewFiles (Join-Path $script:RaRemote "assets") "*.fbx" "RESULT   " "Green" -Recurse
    Update-NewFiles (Join-Path $script:RaRemote "assets") "*.glb" "RESULT   " "Green" -Recurse
    $script:RaPrimed = $true
    Update-GpuState
}

# Prime: start from "now" so old history is not replayed.
$script:RaPrimed = $false
Update-RemoteActivity | Out-Null

if ($MyInvocation.InvocationName -ne '.') {
    $Host.UI.RawUI.WindowTitle = "Vishwakarma remote activity"
    Write-Host "Watching Vishwakarma Remote Mode activity (Ctrl+C closes this view; hosting keeps running)." -ForegroundColor Cyan
    $hosting = if (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue) { "ON" } else { "OFF (start it with the Vishwakarma Hosting shortcut)" }
    Write-RemoteEvent "STATUS    hosting is $hosting" "Cyan"
    while ($true) {
        Update-RemoteActivity
        Start-Sleep -Seconds 1
    }
}
