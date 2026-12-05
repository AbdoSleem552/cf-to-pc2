param(
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not $SkipTests) {
    Write-Host "[1/4] Running ruff lint..." -ForegroundColor Cyan
    python -m ruff check python_app pc2_bridge tests
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[2/4] Running mypy typecheck..." -ForegroundColor Cyan
    python -m mypy python_app pc2_bridge
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "[3/4] Running extension and pytest suites..." -ForegroundColor Cyan
    node --test tests/test_extension_utils.js
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python -m pytest -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[4/4] Building single-file Windows EXE with PyInstaller..." -ForegroundColor Cyan
python -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed. Run: python -m pip install pyinstaller"
}

if (Test-Path "build") { Remove-Item -Recurse -Force "build" }

python -m PyInstaller --noconfirm --clean --windowed --onefile --name cf-to-pc2 `
    --icon "assets/app_icon.ico" `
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

if (Get-Command "ie4uinit.exe" -ErrorAction SilentlyContinue) {
    ie4uinit.exe -show | Out-Null
}

$sizeMb = [math]::Round((Get-Item $exePath).Length / 1MB, 2)
Write-Host "Build succeeded: $exePath ($sizeMb MB)" -ForegroundColor Green
