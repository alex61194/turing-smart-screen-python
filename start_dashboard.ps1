# Inicia unicamente el Dashboard Web (dashboard.py) y puentes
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

if (-not (Is-Running 'dashboard.py')) {
    Start-Service 'dashboard.py'
    Write-Host "Dashboard Web iniciado en http://127.0.0.1:65001"
} else {
    Write-Host "Dashboard Web ya estaba en ejecucion."
}
