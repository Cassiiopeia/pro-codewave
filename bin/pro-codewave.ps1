$ErrorActionPreference = "Stop"

$homeDir = if ($env:PROCODEWAVE_HOME) { $env:PROCODEWAVE_HOME } else { Join-Path $HOME ".pro-codewave" }
$env:PROCODEWAVE_HOME = $homeDir

$pkgDir = $env:PROCODEWAVE_PKG_DIR
if (-not $pkgDir) {
    $candPkg = Split-Path -Parent $PSScriptRoot
    $pkgMarker = Join-Path $candPkg "procodewave\__init__.py"
    $pkgTxt = Join-Path $homeDir "pkg_dir.txt"
    if (Test-Path $pkgMarker) {
        $pkgDir = $candPkg
    } elseif (Test-Path $pkgTxt) {
        $pkgDir = (Get-Content -Path $pkgTxt -TotalCount 1).Trim()
    } else {
        $pkgDir = $homeDir
    }
}
$env:PROCODEWAVE_PKG_DIR = $pkgDir
# an empty entry means the current (scanned) folder
$env:PYTHONPATH = (@($pkgDir, $homeDir, $env:PYTHONPATH) | Where-Object { $_ }) -join ';'

$pyBin = Join-Path $homeDir "venv\Scripts\python.exe"
if (-not (Test-Path $pyBin)) { $pyBin = "python" }

& $pyBin (Join-Path $pkgDir "procodewave\launch.py") @args
exit $LASTEXITCODE
