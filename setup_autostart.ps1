# Configura el inicio automático de Turing Monitor en la carpeta de inicio de Windows (Startup folder)
# No requiere permisos de administrador y se ejecuta automáticamente al iniciar sesión.

$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot
$script = Join-Path $dir 'start_turing_all.ps1'

if (-not (Test-Path -LiteralPath $script)) {
    Write-Error "No se encontro $script"
    exit 1
}

$startupFolder = [System.IO.Path]::Combine($env:APPDATA, 'Microsoft\Windows\Start Menu\Programs\Startup')
$vbsPath = Join-Path $startupFolder 'turing_autostart.vbs'

$vbsContent = @"
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""$script""", 0, False
"@

Set-Content -Path $vbsPath -Value $vbsContent -Encoding ASCII

Write-Host "Auto-inicio configurado exitosamente en la carpeta Startup de Windows:"
Write-Host "  $vbsPath"
Write-Host "Todos los servicios de Turing y la pantalla se iniciaran solos al iniciar sesion."
