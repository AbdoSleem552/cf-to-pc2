param(
    [string]$Version = "",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if ($Version.Trim()) {
    $cleanVer = (python scripts/resolve_version.py --version $Version.Trim()).Trim()
} else {
    $cleanVer = (python scripts/resolve_version.py).Trim()
}
if ($LASTEXITCODE -ne 0 -or -not $cleanVer) {
    throw "Failed to resolve version from pyproject.toml"
}

if (-not $SkipTests) {
    Write-Host "[1/4] Running ruff lint..." -ForegroundColor Cyan
    python -m ruff check ai_bridge python_app pc2_bridge scripts tests examples
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[2/4] Running mypy typecheck..." -ForegroundColor Cyan
    python -m mypy
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[3/4] Running extension and pytest suites..." -ForegroundColor Cyan
    node --test tests/extension/test_extension_utils.js
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python -m pytest -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[4/4] Building single-file Windows EXE ($cleanVer) with PyInstaller..." -ForegroundColor Cyan
python -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed. Run: python -m pip install pyinstaller"
}

if (Test-Path "build") { Remove-Item -Recurse -Force "build" }

python -m PyInstaller --noconfirm --clean --windowed --onefile --name cf-to-pc2 `
    --icon "assets/app_icon.ico" `
    --hidden-import=dearpygui `
    --collect-binaries dearpygui `
    --add-data "prompts;prompts" `
    --add-data "assets;assets" `
    python_app/main.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$exePath = Join-Path $PSScriptRoot "dist\cf-to-pc2.exe"
if (-not (Test-Path $exePath)) {
    throw "Expected EXE not found at $exePath"
}

$distConfig = Join-Path $PSScriptRoot "dist\config.json"
$exampleConfig = Join-Path $PSScriptRoot "config.example.json"
if (-not (Test-Path $distConfig) -and (Test-Path $exampleConfig)) {
    Copy-Item $exampleConfig $distConfig
}

$stageDir = Join-Path $PSScriptRoot "dist\release_stage"
if (Test-Path $stageDir) { Remove-Item -Recurse -Force $stageDir }
New-Item -ItemType Directory -Force -Path $stageDir | Out-Null
Copy-Item $exePath (Join-Path $stageDir "cf-to-pc2.exe") -Force
if (Test-Path $exampleConfig) { Copy-Item $exampleConfig (Join-Path $stageDir "config.json") -Force }
$extDir = Join-Path $PSScriptRoot "extension"
if (Test-Path $extDir) { Copy-Item -Recurse $extDir (Join-Path $stageDir "extension") -Force }
$readme = Join-Path $PSScriptRoot "README.md"
if (Test-Path $readme) { Copy-Item $readme (Join-Path $stageDir "README.md") -Force }

$zipPath = Join-Path $PSScriptRoot "dist\cf-to-pc2-$cleanVer-windows.zip"
Compress-Archive -Path "$stageDir\*" -DestinationPath $zipPath -Force
Remove-Item -Recurse -Force $stageDir

$extZipPath = Join-Path $PSScriptRoot "dist\extension.zip"
if (Test-Path $extDir) {
    Compress-Archive -Path $extDir -DestinationPath $extZipPath -Force
}

if (Get-Command "ie4uinit.exe" -ErrorAction SilentlyContinue) {
    ie4uinit.exe -show | Out-Null
}

$sizeMb = [math]::Round((Get-Item $exePath).Length / 1MB, 2)
$zipMb = [math]::Round((Get-Item $zipPath).Length / 1MB, 2)
Write-Host "Build succeeded: $exePath ($sizeMb MB)" -ForegroundColor Green
Write-Host "Release archive: $zipPath ($zipMb MB)" -ForegroundColor Green
