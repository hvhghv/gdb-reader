param(
    [string]$HostAddress = '127.0.0.1',
    [int]$Port = 8765,
    [switch]$Open
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$Root = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$VenvPython = Join-Path $Root 'venv\Scripts\python.exe'
$Python = if (Test-Path -LiteralPath $VenvPython -PathType Leaf) { $VenvPython } else { 'python' }
$Args = @('-m', 'gdb_reader.server', '--host', $HostAddress, '--port', [string]$Port)
if ($Open) { $Args += '--open' }

Push-Location $Root
try {
    & $Python @Args
} finally {
    Pop-Location
}
