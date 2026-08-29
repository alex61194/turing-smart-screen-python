# Activa el Dashboard (:65001) + Charo voz + AC web (:8080) + Telegram Gateway
# Evita duplicados: solo arranca lo que no este ya corriendo.

$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
Set-Location -LiteralPath $dir

$pyw = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\pythonw.exe'
$py  = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\python.exe'
if (-not (Test-Path $pyw)) { $pyw = 'pythonw.exe' }
if (-not (Test-Path $py))  { $py  = 'python.exe' }

$logDir = Join-Path $dir 'logs'
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

function Is-Running([string]$scriptName) {
    $procs = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        if ($p.CommandLine -and $p.CommandLine -like "*$scriptName*") { return $true }
    }
    return $false
}

# 1) Dashboard web (:65001)
if (-not (Is-Running 'dashboard.py')) {
    Start-Process $pyw -ArgumentList 'dashboard.py' -WorkingDirectory $dir -WindowStyle Hidden
    Start-Sleep -Seconds 3
}

# 2) AC web (:8080)
if (-not (Is-Running 'ac_web.py')) {
    $token = ''
    $tokenFile = Join-Path $dir 'WEB_TOKEN.txt'
    if (Test-Path -LiteralPath $tokenFile) { $token = (Get-Content $tokenFile -Raw).Trim() }
    if ($token) { $env:AC_WEB_TOKEN = $token }
    Start-Process $pyw -ArgumentList 'ac_web.py' -WorkingDirectory $dir -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

# 3) Charo voz (daemon)
if (-not (Is-Running 'gemini_voice_daemon.py')) {
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    Start-Process $py -ArgumentList 'gemini_voice_daemon.py' `
        -WorkingDirectory $dir -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir "charo_daemon_$stamp.log") `
        -RedirectStandardError  (Join-Path $logDir "charo_daemon_${stamp}_err.log")
    Start-Sleep -Seconds 2
}

# 4) Telegram Gateway (si esta habilitado)
$tgConfig = Join-Path $dir 'library\telegram_config.json'
if (Test-Path -LiteralPath $tgConfig) {
    try {
        $json = Get-Content $tgConfig -Raw | ConvertFrom-Json
        if ($json.enabled -and -not (Is-Running 'telegram_gateway.py')) {
            Start-Process $pyw -ArgumentList 'telegram_gateway.py' -WorkingDirectory $dir -WindowStyle Hidden
            Start-Sleep -Seconds 1
        }
    } catch {}
}

# Abrir el dashboard en el navegador
Start-Process 'http://localhost:65001/'
