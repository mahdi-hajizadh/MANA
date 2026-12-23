$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$VersionPath = Join-Path $Root "VERSION"
if (-not (Test-Path $VersionPath)) {
    throw "VERSION file not found at $VersionPath"
}
$Version = (Get-Content $VersionPath -Raw).Trim()
if ([string]::IsNullOrWhiteSpace($Version)) {
    throw "VERSION file is empty"
}
Write-Host "=== Building Mana v$Version ===" -ForegroundColor Cyan

# Resolve Python (prefer local .venv)
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    $Python = $VenvPython
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $Python = (Get-Command python).Source
} else {
    throw "Python not found. Create .venv or install Python 3.12 and add it to PATH."
}
Write-Host "Using Python: $Python"

# Check .NET SDK
if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
    throw ".NET SDK (dotnet) not found. Install .NET 8 SDK to publish Mana.Overlay."
}

# Publish WPF overlay
$OverlayProj = Join-Path $Root "overlay_wpf\Mana.Overlay.csproj"
$OverlayOut = Join-Path $Root "overlay_wpf\bin\Release\net8.0-windows\publish"
Write-Host "Publishing WPF overlay..." -ForegroundColor Yellow
dotnet publish $OverlayProj -c Release -r win-x64 --self-contained false -o $OverlayOut
if ($LASTEXITCODE -ne 0) {
    throw "dotnet publish failed with exit code $LASTEXITCODE"
}

# Generate icon if missing
$IconPath = Join-Path $Root "packaging\mana.ico"
if (-not (Test-Path $IconPath)) {
    Write-Host "Generating packaging\mana.ico..." -ForegroundColor Yellow
    & $Python (Join-Path $Root "packaging\make_icon.py")
    if ($LASTEXITCODE -ne 0) {
        throw "make_icon.py failed with exit code $LASTEXITCODE"
    }
}

# Build PyInstaller bundle
Write-Host "Building PyInstaller bundle..." -ForegroundColor Yellow
& $Python -m PyInstaller --noconfirm --clean (Join-Path $Root "mana.spec")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

# Create portable zip archive
$DistDir = Join-Path $Root "dist"
$BundleDir = Join-Path $DistDir "Mana"
$ZipPath = Join-Path $DistDir "Mana-v$Version-windows-x64.zip"
if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}
Write-Host "Creating portable archive: $ZipPath" -ForegroundColor Yellow
Compress-Archive -Path (Join-Path $BundleDir "*") -DestinationPath $ZipPath -Force

# Build Inno Setup installer if iscc is available
$Iscc = $null
if (Get-Command iscc -ErrorAction SilentlyContinue) {
    $Iscc = (Get-Command iscc).Source
} else {
    $IsccCandidates = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    )
    foreach ($candidate in $IsccCandidates) {
        if ($candidate -and (Test-Path $candidate)) {
            $Iscc = $candidate
            break
        }
    }
}

if ($Iscc) {
    Write-Host "Building Inno Setup installer with $Iscc..." -ForegroundColor Yellow
    & $Iscc "/DMyAppVersion=$Version" "/O$DistDir" (Join-Path $Root "packaging\mana_installer.iss")
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compiler failed with exit code $LASTEXITCODE"
    }
    Write-Host "OK: $(Join-Path $DistDir "Mana-Setup-v$Version.exe")" -ForegroundColor Green
} else {
    Write-Warning "Inno Setup (iscc) not found; skipping installer build. Portable zip is ready at $ZipPath."
}

Write-Host "=== Release build finished for Mana v$Version ===" -ForegroundColor Green
