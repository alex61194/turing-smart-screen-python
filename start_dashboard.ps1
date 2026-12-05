# Compatibility for existing Start menu shortcuts. Dashboard is a separate project.
$target = Join-Path (Split-Path -Parent $PSScriptRoot) 'smart-home-dashboard\start_dashboard.ps1'
if (-not (Test-Path -LiteralPath $target)) { throw "No se encuentra el dashboard separado: $target" }
& $target
