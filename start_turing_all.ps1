# Inicia todos los servicios de Turing + la pantalla al arrancar el PC.
# Los servicios ya en marcha se omiten para evitar duplicados.

$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
if (Test-Path -LiteralPath 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\pythonw.exe') {
    $py = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\pythonw.exe'
} else {
    $pyCommand = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($pyCommand) {
        $py = $pyCommand.Path
    } else {
        $py = 'pythonw.exe'
    }
}
$logDir = Join-Path $dir 'logs'
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

Set-Location -LiteralPath $dir

function Is-Running([string]$scriptName) {
    $procs = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        if ($p.CommandLine -and $p.CommandLine -like "*$scriptName*") {
            return $true
        }
    }
    return $false
}

function Start-Turing([string]$scriptName) {
    Start-Process $py -ArgumentList $scriptName -WorkingDirectory $dir -WindowStyle Hidden
}

# 1) Solar bridge (Modbus -> HTTP :65000)
if (-not (Is-Running 'solar_bridge.py')) {
    Start-Turing 'solar_bridge.py'
    Start-Sleep -Seconds 3
}

# 2) Dashboard web (:65001)
if (-not (Is-Running 'dashboard.py')) {
    Start-Turing 'dashboard.py'
    Start-Sleep -Seconds 2
}

# 3) Luces Tuya (:65002)
if (-not (Is-Running 'lights_bridge.py')) {
    Start-Turing 'lights_bridge.py'
    Start-Sleep -Seconds 2
}

# 4) AC web (:8080) - requiere token Bearer
$token = ''
if (Test-Path -LiteralPath 'WEB_TOKEN.txt') {
    $token = (Get-Content 'WEB_TOKEN.txt' -Raw).Trim()
}
if ($token -and -not (Is-Running 'ac_web.py')) {
    $env:AC_WEB_TOKEN = $token
    Start-Turing 'ac_web.py'
    Start-Sleep -Seconds 2
}

# 5) Pantalla Turing (main.py) - ultimo, para que los sensores encuentren los bridges
if (-not (Is-Running 'main.py')) {
    Start-Turing 'main.py'
}

Write-Host 'Servicios Turing iniciados.'
