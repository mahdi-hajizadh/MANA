# Build the soft WPF overlay used when Mana wakes up
dotnet build "$PSScriptRoot\overlay_wpf\Mana.Overlay.csproj" -c Release
if ($LASTEXITCODE -eq 0) {
  Write-Host "OK: overlay_wpf\bin\Release\net8.0-windows\Mana.Overlay.exe"
}
