# ==============================================================================
# Script de Optimización Avanzada de Red y Latencia (Gaming & High Throughput)
# Tarjeta de Red: Intel(R) Ethernet Controller I225-V
# ==============================================================================

Write-Host "Iniciando optimizacion de red..." -ForegroundColor Cyan

# 1. Configuración de DNS de Ultrabaja Latencia (Cloudflare 1.1.1.1 + 1.0.0.1 + Google 8.8.8.8)
$adapter = Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.Name -like 'Ethernet*' } | Select-Object -First 1
if ($adapter) {
    Write-Host "Configurando DNS ultrarrapidos en $($adapter.Name)..." -ForegroundColor Yellow
    Set-DnsClientServerAddress -InterfaceIndex $adapter.ifIndex -ServerAddresses ("1.1.1.1", "1.0.0.1", "8.8.8.8")
}

# 2. Ajuste del Stack TCP/IP Global para Minima Latencia y Maximo Ancho de Banda
Write-Host "Optimizando parametros TCP/IP globales..." -ForegroundColor Yellow
netsh int tcp set global autotuninglevel=normal
netsh int tcp set global rss=enabled
netsh int tcp set global rsc=disabled
netsh int tcp set global ecncapability=enabled
netsh int tcp set global timestamps=disabled
netsh int tcp set global fastopen=enabled
netsh int tcp set global fastopenfallback=enabled
netsh int tcp set global hystart=enabled
netsh int tcp set global prr=enabled
netsh int tcp set global nonsackrttresiliency=disabled
netsh int tcp set global maxsynretransmissions=2

# Congestion Provider: CUBIC / BBR si esta disponible
try {
    netsh int tcp set supplemental template=custom congestionprovider=cubic
} catch {}

# 3. Optimizacion de Registro (Desactivar Network Throttling de Windows)
Write-Host "Desactivando throttling de red en Windows Registry..." -ForegroundColor Yellow
$sysProfile = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
if (Test-Path $sysProfile) {
    Set-ItemProperty -Path $sysProfile -Name "NetworkThrottlingIndex" -Value 0xFFFFFFFF -Type DWord
    Set-ItemProperty -Path $sysProfile -Name "SystemResponsiveness" -Value 0 -Type DWord
}

$gameTasks = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games"
if (Test-Path $gameTasks) {
    Set-ItemProperty -Path $gameTasks -Name "GPU Priority" -Value 8 -Type DWord
    Set-ItemProperty -Path $gameTasks -Name "Priority" -Value 6 -Type DWord
    Set-ItemProperty -Path $gameTasks -Name "Scheduling Category" -Value "High" -Type String
    Set-ItemProperty -Path $gameTasks -Name "SFIO Priority" -Value "High" -Type String
}

# 4. Desactivar Nagle's Algorithm (TcpAckFrequency y TCPNoDelay en interfaces activas)
Write-Host "Eliminando retardo de Nagle (TcpAckFrequency & TCPNoDelay)..." -ForegroundColor Yellow
$interfacesPath = "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
Get-ChildItem $interfacesPath | ForEach-Object {
    $ipKey = $_.PSPath
    Set-ItemProperty -Path $ipKey -Name "TcpAckFrequency" -Value 1 -Type DWord -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $ipKey -Name "TCPNoDelay" -Value 1 -Type DWord -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $ipKey -Name "TcpDelAckTicks" -Value 0 -Type DWord -ErrorAction SilentlyContinue
}

# 5. Flush y Reindexación de la Caché DNS
Write-Host "Limpiando cache DNS y refrescando interfaz..." -ForegroundColor Yellow
Clear-DnsClientCache
ipconfig /flushdns

Write-Host "Optimizacion de red completada con exito." -ForegroundColor Green
