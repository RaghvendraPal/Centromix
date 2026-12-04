$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$venv = Join-Path $PSScriptRoot ".venv"
$python = Join-Path $venv "Scripts\python.exe"
$serviceBuildRoot = Join-Path $env:TEMP ("verge-central-service-" + [guid]::NewGuid().ToString("N"))

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "Python 3.14 is required. Install it from python.org and enable the Windows py launcher."
}
& py -3.14 --version
if ($LASTEXITCODE -ne 0) {
    throw "Python 3.14 is required for a repeatable Windows build. Install Python 3.14 and rerun this script."
}
if (-not (Get-Command node -ErrorAction SilentlyContinue) -or -not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "Node.js 20 LTS or newer is required."
}

if (-not (Test-Path $python)) {
    & py -3.14 -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "Failed to create the desktop build virtual environment." }
}
& $python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip in the desktop build environment." }
& $python -m pip install -e (Join-Path $root "backend")
if ($LASTEXITCODE -ne 0) { throw "Failed to install backend build dependencies." }
& $python -m pip install -r (Join-Path $root "packaging\windows\requirements-build.txt")
if ($LASTEXITCODE -ne 0) { throw "Failed to install UI and packaging dependencies." }

Push-Location $PSScriptRoot
try {
    npm ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "Failed to install Electron packaging dependencies." }
    New-Item -ItemType Directory -Path $serviceBuildRoot | Out-Null
    & $python -m PyInstaller --noconfirm `
        --distpath $serviceBuildRoot `
        --workpath (Join-Path $PSScriptRoot "build\pyinstaller-work") `
        (Join-Path $root "packaging\windows\verge-service.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed to bundle the local services." }
    $env:VERGE_SERVICE_DIR = Join-Path $serviceBuildRoot "verge-service"
    npm run dist:win
    if ($LASTEXITCODE -ne 0) { throw "Electron Builder failed to create the Windows installer." }
}
finally {
    Remove-Item Env:\VERGE_SERVICE_DIR -ErrorAction SilentlyContinue
    Pop-Location
    if (Test-Path $serviceBuildRoot) {
        Remove-Item -LiteralPath $serviceBuildRoot -Recurse -Force
    }
}

Write-Host "Windows installer is in $(Join-Path $PSScriptRoot 'dist')"
