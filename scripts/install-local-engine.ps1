[CmdletBinding()]
param(
    [ValidateSet("ghidra", "radare2", "rizin")]
    [string]$Engine = "ghidra",

    [Parameter(Mandatory = $true)]
    [string]$Source,

    [switch]$Clean
)

$ErrorActionPreference = "Stop"

function Test-EngineLayout {
    param(
        [string]$EngineName,
        [string]$Root
    )

    if ($EngineName -eq "ghidra") {
        return (Test-Path -LiteralPath (Join-Path $Root "support\analyzeHeadless.bat")) -or
            (Test-Path -LiteralPath (Join-Path $Root "support\analyzeHeadless"))
    }

    if ($EngineName -eq "radare2") {
        return (Test-Path -LiteralPath (Join-Path $Root "bin\r2.exe")) -or
            (Test-Path -LiteralPath (Join-Path $Root "r2.exe")) -or
            (Test-Path -LiteralPath (Join-Path $Root "bin\r2")) -or
            (Test-Path -LiteralPath (Join-Path $Root "r2"))
    }

    return (Test-Path -LiteralPath (Join-Path $Root "bin\rizin.exe")) -or
        (Test-Path -LiteralPath (Join-Path $Root "rizin.exe")) -or
        (Test-Path -LiteralPath (Join-Path $Root "bin\rizin")) -or
        (Test-Path -LiteralPath (Join-Path $Root "rizin"))
}

$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$engineRoot = Join-Path $repoRoot "engines"
$sourcePath = (Resolve-Path -LiteralPath $Source).Path
$destination = Join-Path $engineRoot $Engine

if (-not (Test-EngineLayout -EngineName $Engine -Root $sourcePath)) {
    throw "Source does not look like a portable $Engine installation: $sourcePath"
}

New-Item -ItemType Directory -Path $engineRoot -Force | Out-Null

if ($Clean -and (Test-Path -LiteralPath $destination)) {
    $engineRootFull = [System.IO.Path]::GetFullPath($engineRoot)
    $destinationFull = [System.IO.Path]::GetFullPath($destination)
    if (-not $destinationFull.StartsWith($engineRootFull, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove path outside engines root: $destinationFull"
    }
    Remove-Item -LiteralPath $destinationFull -Recurse -Force
}

New-Item -ItemType Directory -Path $destination -Force | Out-Null

$copyArgs = @(
    $sourcePath,
    $destination,
    "/E",
    "/R:2",
    "/W:1",
    "/NFL",
    "/NDL",
    "/NJH",
    "/NJS",
    "/NP"
)

& robocopy @copyArgs | Out-Null
$exitCode = $LASTEXITCODE
if ($exitCode -gt 7) {
    throw "robocopy failed with exit code $exitCode"
}

Write-Host "Installed $Engine engine into: $destination"
Write-Host "Restart gdb-reader backend to use the local engine."
