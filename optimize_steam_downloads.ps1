# ==============================================================================
# Script de Optimización de Descargas de Steam y Descompresión en Disco
# ==============================================================================

Write-Host "Iniciando optimizacion de descargas para Steam..." -ForegroundColor Cyan

# 1. Rutas de librerías de Steam detectadas
$steamPaths = @(
    "C:\Program Files (x86)\Steam",
    "D:\SteamLibrary",
    "E:\SteamLibrary"
)

# 2. Añadir exclusiones en Windows Defender (elimina cuello de botella de CPU/Disco)
Write-Host "Anadiendo exclusiones en Windows Defender para Steam..." -ForegroundColor Yellow
foreach ($p in $steamPaths) {
    if (Test-Path $p) {
        Write-Host "  + Excluyendo carpeta: $p"
        Add-MpPreference -ExclusionPath $p -ErrorAction SilentlyContinue
    }
}

# Excluir ejecutables de Steam del análisis en tiempo real
$steamProcesses = @("steam.exe", "steamservice.exe", "steamwebhelper.exe")
foreach ($proc in $steamProcesses) {
    Write-Host "  + Excluyendo proceso: $proc"
    Add-MpPreference -ExclusionProcess $proc -ErrorAction SilentlyContinue
}

# 3. Optimizar Registry de Steam (Rate de conexión y prioridad)
Write-Host "Ajustando parametros de conexion en Steam Registry..." -ForegroundColor Yellow
$steamReg = "HKCU:\Software\Valve\Steam"
if (Test-Path $steamReg) {
    Set-ItemProperty -Path $steamReg -Name "Rate" -Value 786432 -Type DWord -ErrorAction SilentlyContinue
}

# 4. Desactivar subida P2P de Windows Delivery Optimization (que satura el ancho de banda)
Write-Host "Configurando Windows Delivery Optimization en modo HTTP directo..." -ForegroundColor Yellow
$doReg = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization"
if (-not (Test-Path $doReg)) {
    New-Item -Path $doReg -Force | Out-Null
}
Set-ItemProperty -Path $doReg -Name "DODownloadMode" -Value 1 -Type DWord -ErrorAction SilentlyContinue

# 5. Flush de DNS para refrescar servidores CDN de Steam (Akamai/Fastly/Valve)
Write-Host "Limpiando cache DNS para encontrar los mejores servidores CDN..." -ForegroundColor Yellow
Clear-DnsClientCache
ipconfig /flushdns

Write-Host "Optimizacion de Steam completada con exito." -ForegroundColor Green
