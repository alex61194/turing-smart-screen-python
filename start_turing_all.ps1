# Inicia servicios Turing + pantalla. Por defecto SIN dashboard (eco-mode).
# Uso: start_turing_all.ps1 (ligero, es lo que lanza la tarea al iniciar Windows)
#      start_turing_all.ps1 -WithDashboard (completo manual)
param([switch]$WithDashboard, [switch]$ValidateOnly)

$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
# Read-only launcher check: no processes, logs, flags or device connections.
if ($ValidateOnly) {
    $required = @('solar_bridge.py','lights_bridge.py','ac_web.py','main.py','watchdog.py')
    foreach ($name in $required) {
        if (-not (Test-Path -LiteralPath (Join-Path $dir $name))) { throw "Falta el servicio: $name" }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $dir 'config.yaml'))) { throw 'Falta config.yaml' }
    Write-Output ('Lanzador validado: ' + ($required -join ', '))
    return
}
Set-Location -LiteralPath $dir

$logDir = Join-Path $dir 'logs'
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}
$startupLog = Join-Path $logDir 'startup.log'

function Log-Message([string]$msg) {
    $timestamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $entry = "[$timestamp] $msg"
    Write-Host $entry
    Add-Content -Path $startupLog -Value $entry -Encoding UTF8
}

Log-Message "=== Iniciando secuencia de arranque de Turing Monitor ==="

# Quita el freno de parada manual (detener_turing_todo.bat lo crea)
Remove-Item -LiteralPath (Join-Path $dir '.turing_stop') -Force -ErrorAction SilentlyContinue
New-Item -ItemType File -Path (Join-Path $dir '.turing_nodashboard') -Force | Out-Null
Log-Message "Pantalla Turing y servicios locales. Dashboard separado."

if (Test-Path -LiteralPath 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\pythonw.exe') {
    $py = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\pythonw.exe'
} elseif (Test-Path -LiteralPath 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\python.exe') {
    $py = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\python.exe'
} else {
    $pyCommand = Get-Command pythonw.exe, python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pyCommand) {
        $py = $pyCommand.Path
    } else {
        $py = 'pythonw.exe'
    }
}

Log-Message "Python interpreter: $py"
$pyCheck = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\python.exe'
if (-not (Test-Path -LiteralPath $pyCheck)) { $pyCheck = $py }

function Is-Running([string]$scriptName) {
    try {
        $code = @"
import psutil, sys, os
target = sys.argv[1].lower()
me = os.getpid()
found = False
for p in psutil.process_iter(['pid', 'name']):
    try:
        if p.pid == me:
            continue
        if 'python' in (p.info.get('name') or '').lower():
            if target in ' '.join(p.cmdline() or []).lower():
                found = True
                break
    except Exception:
        pass
sys.exit(0 if found else 1)
"@
        $check = & $pyCheck -c $code $scriptName 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Start-Turing([string]$scriptName) {
    Log-Message "Iniciando servicio: $scriptName"
    $fullScript = Join-Path $dir $scriptName
    $proc = Start-Process $py -ArgumentList "`"$fullScript`"" -WorkingDirectory $dir -WindowStyle Hidden -PassThru
    try { $proc.PriorityClass = 'BelowNormal' } catch {}
}

# 1) Solar bridge (Modbus -> HTTP :65000)
if (-not (Is-Running 'solar_bridge.py')) {
    Start-Turing 'solar_bridge.py'
    Start-Sleep -Seconds 2
} else {
    Log-Message "solar_bridge.py ya esta en ejecucion."
}

# 3) Luces Tuya (:65002)
if (-not (Is-Running 'lights_bridge.py')) {
    Start-Turing 'lights_bridge.py'
    Start-Sleep -Seconds 2
} else {
    Log-Message "lights_bridge.py ya esta en ejecucion."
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
} elseif (Is-Running 'ac_web.py') {
    Log-Message "ac_web.py ya esta en ejecucion."
}

# 5) Pantalla Turing (main.py) - ultimo, para que los sensores encuentren los bridges
if (-not (Is-Running 'main.py')) {
    Start-Turing 'main.py'
    Start-Sleep -Seconds 3
    Log-Message "main.py iniciado."
} else {
    Log-Message "main.py ya esta en ejecucion."
}

# 6) Watchdog supervisor (supervisa y reinicia automaticamente cualquier caida)
if (-not (Is-Running 'watchdog.py')) {
    Start-Turing 'watchdog.py'
    Log-Message "Watchdog supervisor iniciado."
} else {
    Log-Message "Watchdog supervisor ya esta en ejecucion."
}

Log-Message "Todos los servicios Turing verificados e iniciados."

# Legacy explicit option: delegate to the independent manual dashboard launcher.
if ($WithDashboard) {
    & (Join-Path $dir 'start_dashboard.ps1')
}
