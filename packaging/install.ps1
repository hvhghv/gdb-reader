param(
    [switch]$Uninstall,
    [Alias('--uninstall')]
    [switch]$CliUninstall
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if ($CliUninstall) { $Uninstall = $true }

$PackageDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$ManifestPath = Join-Path $PackageDir 'install-manifest.json'

function Find-Python {
    $names = @('python', 'python3', 'py')
    foreach ($name in $names) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    throw 'Python 3.10+ is required. Install Python or add it to PATH.'
}

function Write-InstallManifest {
    param([object[]]$Items)

    $manifest = [ordered]@{
        app = 'gdb-reader'
        installed_at = (Get-Date).ToString('o')
        package_dir = $PackageDir
        items = $Items
    }
    $manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $ManifestPath -Encoding UTF8
}

function Invoke-Uninstall {
    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
        Write-Host 'No install-manifest.json found; package directory will be removed by the updater.'
        return
    }

    $manifest = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
    $externalItems = @($manifest.items | Where-Object { $_.external -eq $true })
    if ($externalItems.Count -eq 0) {
        Write-Host 'No external files, services, scheduled tasks, or registry items were registered.'
        return
    }

    Write-Host 'External items recorded by the installer:'
    $externalItems | Format-Table type, target, uninstall_action -AutoSize
    $answer = Read-Host 'Type yes to let this script remove external items'
    if ($answer -ne 'yes') {
        Write-Host 'External item cleanup skipped.'
        return
    }

    foreach ($item in $externalItems) {
        if (($item.type -eq 'file' -or $item.type -eq 'directory') -and $item.created_by_installer -eq $true) {
            Remove-Item -LiteralPath $item.target -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

if ($Uninstall) {
    Invoke-Uninstall
    return
}

$python = Find-Python
$venvDir = Join-Path $PackageDir 'venv'
if (-not (Test-Path -LiteralPath $venvDir -PathType Container)) {
    & $python -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create Python venv.' }
}

Write-InstallManifest -Items @(
    [ordered]@{
        type = 'directory'
        target = $venvDir
        created_at = (Get-Date).ToString('o')
        created_by_installer = $true
        external = $false
        uninstall_action = 'removed with package directory'
    }
)

Write-Host "Installed gdb-reader package at: $PackageDir"
Write-Host "Start with: $(Join-Path $PackageDir 'start.ps1')"
