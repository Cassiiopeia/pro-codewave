[CmdletBinding()]
param(
    [string]$HomeDir = (Join-Path $HOME ".pro-codewave"),
    [switch]$InstallHooks,
    [string]$InstallRepoHooks = "",
    [switch]$InstallJoern,
    [switch]$SkipJoern,
    [string]$JdkUrl = "https://api.adoptium.net/v3/binary/latest/21/ga/windows/x64/jdk/hotspot/normal/eclipse?project=jdk",
    [string]$JoernUrl = "https://github.com/joernio/joern/releases/latest/download/joern-cli.zip",
    [switch]$SkipVenv,
    [switch]$Offline
)

$ErrorActionPreference = "Stop"
$pkgRoot = $PSScriptRoot
$resolvedHome = [System.IO.Path]::GetFullPath($HomeDir)

Write-Host "[*] procodewave package : $pkgRoot"
Write-Host "[*] Runtime home       : $resolvedHome"

foreach ($sub in @("bin", "hooks", "cache")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $resolvedHome $sub) | Out-Null
}

# Record package path (UTF-8 without BOM so cmd.exe wrappers read cleanly)
[System.IO.File]::WriteAllText((Join-Path $resolvedHome "pkg_dir.txt"), $pkgRoot, (New-Object System.Text.UTF8Encoding($false)))

foreach ($f in @("pro-codewave", "pro-codewave.cmd", "pro-codewave.ps1")) {
    Copy-Item -LiteralPath (Join-Path $pkgRoot "bin\$f") -Destination (Join-Path $resolvedHome "bin\$f") -Force
}
foreach ($f in @("post-merge", "post-rewrite", "pre-commit", "commit-msg", "pre-push", "post-checkout")) {
    Copy-Item -LiteralPath (Join-Path $pkgRoot "hooks\$f") -Destination (Join-Path $resolvedHome "hooks\$f") -Force
}

if (-not $SkipVenv) {
    $venvDir = Join-Path $resolvedHome "venv"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        Write-Host "[*] Creating Python venv..."
        & python -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw "Failed to create Python venv." }
    }
    $wheelsDir = Join-Path $pkgRoot "wheels"
    $reqFile = Join-Path $pkgRoot "requirements.txt"
    Write-Host "[*] Installing Python dependencies..."
    if ($Offline) {
        if (-not (Test-Path $wheelsDir)) { throw "-Offline requires $wheelsDir" }
        & $venvPy -m pip install --no-index --find-links $wheelsDir -r $reqFile -q
        if ($LASTEXITCODE -ne 0) { throw "Failed to install Python dependencies from local wheels." }
    } else {
        & $venvPy -m pip install --upgrade pip -q
        if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }
        & $venvPy -m pip install -r $reqFile -q
        if ($LASTEXITCODE -ne 0) { throw "Failed to install Python dependencies." }
    }
    # YAML 프로파일용 (선택): 못 받으면 .pro-codewave.json 사용
    if ($Offline) { & $venvPy -m pip install --no-index --find-links $wheelsDir pyyaml -q 2>$null }
    else { & $venvPy -m pip install pyyaml -q }
    if ($LASTEXITCODE -ne 0) { Write-Warning "pyyaml unavailable: use .pro-codewave.json" }
}

# 내부망(-Offline): 미러 주소를 직접 준 경우에만 JDK/Joern 다운로드
if ($Offline -and -not ($PSBoundParameters.ContainsKey("JdkUrl") -and $PSBoundParameters.ContainsKey("JoernUrl"))) {
    Write-Host "[*] Offline: skipping JDK/Joern download (pass -JdkUrl and -JoernUrl to use a mirror)"
    $SkipJoern = $true
}

if (-not $SkipJoern) {
    $toolsDir = Join-Path $resolvedHome "tools"
    New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null

    $secProto = [Net.ServicePointManager]::SecurityProtocol
    if ($secProto -ne 0 -and -not ($secProto -band [Net.SecurityProtocolType]::Tls12)) {
        [Net.ServicePointManager]::SecurityProtocol = $secProto -bor [Net.SecurityProtocolType]::Tls12
    }

    $prevProgress = $ProgressPreference
    $ProgressPreference = "SilentlyContinue"
    try {
        if (-not (Get-ChildItem -Path $toolsDir -Filter "jdk-*" -Directory -ErrorAction SilentlyContinue)) {
            $jdkZip = Join-Path $env:TEMP "procodewave_jdk21.zip"
            Write-Host "[*] Downloading JDK 21..."
            try {
                Invoke-WebRequest -Uri $JdkUrl -OutFile $jdkZip -UseBasicParsing
                Expand-Archive -Path $jdkZip -DestinationPath $toolsDir -Force
            } catch {
                Write-Warning "Failed to download/install JDK 21 ($($_.Exception.Message)). Continuing without local JDK 21."
            } finally {
                Remove-Item $jdkZip -Force -ErrorAction SilentlyContinue
            }
        }

        if (-not (Test-Path (Join-Path $toolsDir "joern-cli\joern.bat"))) {
            $joernZip = Join-Path $env:TEMP "procodewave_joern.zip"
            Write-Host "[*] Downloading Joern CLI..."
            try {
                Invoke-WebRequest -Uri $JoernUrl -OutFile $joernZip -UseBasicParsing
                Expand-Archive -Path $joernZip -DestinationPath $toolsDir -Force
            } catch {
                Write-Warning "Failed to download/install Joern CLI ($($_.Exception.Message)). Continuing with git grep fallback."
            } finally {
                Remove-Item $joernZip -Force -ErrorAction SilentlyContinue
            }
        }
    } finally {
        $ProgressPreference = $prevProgress
    }
}

if ($InstallHooks) {
    $hooksPath = (Join-Path $resolvedHome "hooks").Replace("\", "/")
    $existing = (& git config --global core.hooksPath 2>$null)
    if ($existing -and $existing -ne $hooksPath) {
        Write-Warning "Existing global core.hooksPath ($existing) will be replaced by $hooksPath."
    }
    & git config --global core.hooksPath $hooksPath
    Write-Host "[+] Global core.hooksPath set to: $hooksPath"
}

if ($InstallRepoHooks) {
    $repoTop = (& git -C $InstallRepoHooks rev-parse --show-toplevel 2>$null)
    if (-not $repoTop) { throw "Not a git repository: $InstallRepoHooks" }
    $repoHooksDir = Join-Path $repoTop ".git\hooks"
    New-Item -ItemType Directory -Force -Path $repoHooksDir | Out-Null
    Copy-Item -Path (Join-Path $pkgRoot "hooks\post-merge") -Destination $repoHooksDir -Force
    Copy-Item -Path (Join-Path $pkgRoot "hooks\post-rewrite") -Destination $repoHooksDir -Force
    Write-Host "[+] Repo hooks installed to: $repoHooksDir"
}

Write-Host "[*] Verifying installation..."
$env:PROCODEWAVE_HOME = $resolvedHome
$env:PROCODEWAVE_PKG_DIR = $pkgRoot
& (Join-Path $resolvedHome "bin\pro-codewave.cmd") doctor --repo-path $pkgRoot
if ($LASTEXITCODE -ne 0) { throw "Verification failed (pro-codewave doctor exit=$LASTEXITCODE)." }
Write-Host "[+] Done. Add '$resolvedHome\bin' to PATH for global 'pro-codewave' command."
