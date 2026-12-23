<#
.SYNOPSIS
    One-click local release build script for Mana v1.0 on Windows (x64).

.DESCRIPTION
    1. Builds the standalone Python AI sidecar via packaging/build_sidecar.py
       and places it in app/src-tauri/binaries/mana-sidecar-<target-triple>.exe.
    2. Installs frontend dependencies (npm ci) and builds the Vite React UI.
    3. Runs `npx tauri build --bundles msi,nsis` to produce .msi and .exe installers.
#>

$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$AppDir = Join-Path $Root "app"
$BundleDir = Join-Path $AppDir "src-tauri\target\release\bundle"

Set-Location $Root

Write-Host "=== Building Mana v1.0 (Windows) ===" -ForegroundColor Cyan

# Resolve Python interpreter (prefer local .venv)
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    $Python = $VenvPython
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $Python = (Get-Command python).Source
} else {
    throw "Python not found. Create .venv or install Python 3.12 and add it to PATH."
}
Write-Host "Using Python: $Python"

# Check required host tools
foreach ($tool in @("node", "npm", "cargo", "rustc")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "Required tool '$tool' not found in PATH."
    }
}

# Step 1: Build standalone Python sidecar for Tauri externalBin
Write-Host "`n[1/3] Building standalone sidecar..." -ForegroundColor Yellow
& $Python (Join-Path $Root "packaging\build_sidecar.py")
if ($LASTEXITCODE -ne 0) {
    throw "Sidecar build failed with exit code $LASTEXITCODE"
}

# Step 2: Build frontend
Write-Host "`n[2/3] Building frontend..." -ForegroundColor Yellow
Push-Location $AppDir
try {
    if (Test-Path (Join-Path $AppDir "package-lock.json")) {
        npm ci
    } else {
        npm install
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Frontend dependency install failed with exit code $LASTEXITCODE"
    }

    npm run build
    if ($LASTEXITCODE -ne 0) {
        throw "Frontend build failed with exit code $LASTEXITCODE"
    }

    # Step 3: Build Tauri installers (.msi and .exe via NSIS)
    Write-Host "`n[3/3] Building Tauri installers (msi, nsis)..." -ForegroundColor Yellow
    if (Test-Path (Join-Path $AppDir "node_modules\.bin\tauri.cmd")) {
        npx tauri build --bundles msi,nsis
    } else {
        npx --yes @tauri-apps/cli@2 build --bundles msi,nsis
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Tauri build failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

Write-Host "`n=== Mana v1.0 Windows installers ready ===" -ForegroundColor Green
foreach ($sub in @("msi", "nsis")) {
    $dir = Join-Path $BundleDir $sub
    if (Test-Path $dir) {
        Get-ChildItem -Path $dir -File | ForEach-Object {
            Write-Host "  - $($_.FullName)" -ForegroundColor Green
        }
    }
}
