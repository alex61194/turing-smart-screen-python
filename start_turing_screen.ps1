# Inicia unicamente la pantalla Turing Monitor (main.py) y sus puentes locales
$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
Set-Location -LiteralPath $dir

$py = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\python.exe'

function Is-Running([string]$scriptName) {
    $procs = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        if ($p.CommandLine -and $p.CommandLine.ToLower().Contains($scriptName.ToLower())) {
            return $true
        }
    }
    return $false
}

function Start-Service([string]$scriptName) {
    $fullScript = Join-Path $dir $scriptName
    Write-Host "Iniciando: $scriptName"
    Start-Process $py -ArgumentList "`"$fullScript`"" -WorkingDirectory $dir -WindowStyle Hidden
}

# Bridges locales opcionales
if (-not (Is-Running 'solar_bridge.py')) {
    Start-Service 'solar_bridge.py'
    Start-Sleep -Seconds 1
}

if (-not (Is-Running 'ac_web.py') -and (Test-Path -LiteralPath 'WEB_TOKEN.txt')) {
    $env:AC_WEB_TOKEN = (Get-Content 'WEB_TOKEN.txt' -Raw).Trim()
    Start-Service 'ac_web.py'
    Start-Sleep -Seconds 1
}

if (-not (Is-Running 'lights_bridge.py')) {
    Start-Service 'lights_bridge.py'
    Start-Sleep -Seconds 1
}

# Turing Monitor LCD
if (-not (Is-Running 'main.py')) {
    Start-Service 'main.py'
    Write-Host "Turing Monitor LCD iniciado."
} else {
    Write-Host "Turing Monitor LCD ya estaba en ejecucion."
}

# Watchdog
if (-not (Is-Running 'watchdog.py')) {
    Start-Service 'watchdog.py'
    Write-Host "Watchdog supervisor iniciado."
}

