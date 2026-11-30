$ErrorActionPreference = 'Stop'
$pidFile = Join-Path $PSScriptRoot 'logs\server.pid'
if (-not (Test-Path -LiteralPath $pidFile)) { exit 0 }
$serverId = [int](Get-Content -LiteralPath $pidFile)
$processes = @(Get-CimInstance Win32_Process)
$server = $processes | Where-Object ProcessId -EQ $serverId
if (-not $server) { exit 0 }
$python = [regex]::Escape((Join-Path $PSScriptRoot '.venv\Scripts\python.exe'))
$launcher = [regex]::Escape((Join-Path $PSScriptRoot 'Start-ComfyUI.ps1'))
if ($server.CommandLine -notmatch "$python|$launcher") {
    throw 'The recorded process no longer belongs to this installation.'
}
$family = [System.Collections.Generic.List[int]]::new()
$family.Add($serverId)
for ($index = 0; $index -lt $family.Count; $index++) {
    foreach ($child in ($processes | Where-Object ParentProcessId -EQ $family[$index])) {
        $family.Add([int]$child.ProcessId)
    }
}
for ($index = $family.Count - 1; $index -ge 0; $index--) {
    Stop-Process -Id $family[$index] -Force -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
