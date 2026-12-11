$ErrorActionPreference = "Stop"

$homeDir = if ($env:DIFFGUARD_HOME) { $env:DIFFGUARD_HOME } else { Join-Path $HOME ".diffguard" }
$env:DIFFGUARD_HOME = $homeDir

$pkgDir = $env:DIFFGUARD_PKG_DIR
if (-not $pkgDir) {
    $candPkg = Split-Path -Parent $PSScriptRoot
    $pkgMarker = Join-Path $candPkg "diffguard\__init__.py"
    $pkgTxt = Join-Path $homeDir "pkg_dir.txt"
    if (Test-Path $pkgMarker) {
        $pkgDir = $candPkg
    } elseif (Test-Path $pkgTxt) {
        $pkgDir = (Get-Content -Path $pkgTxt -TotalCount 1).Trim()
    } else {
        $pkgDir = $homeDir
    }
}
$env:DIFFGUARD_PKG_DIR = $pkgDir
$env:PYTHONPATH = "$pkgDir;$homeDir;$($env:PYTHONPATH)"

$pyBin = Join-Path $homeDir "venv\Scripts\python.exe"
if (-not (Test-Path $pyBin)) { $pyBin = "python" }

& $pyBin -m diffguard @args
exit $LASTEXITCODE
