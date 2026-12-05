# Detiene TODO el ecosistema Turing (pantalla, watchdog y puentes).
# Crea .turing_stop para que el watchdog NO resucite nada; los scripts
# iniciar_* lo borran al arrancar.

$ErrorActionPreference = 'Continue'
$dir = $PSScriptRoot
Set-Location -LiteralPath $dir

# Freno anti-resurreccion: el watchdog lo respeta en cada ciclo
New-Item -ItemType File -Path (Join-Path $dir '.turing_stop') -Force | Out-Null
Write-Host "[turing] Freno .turing_stop activado (el watchdog no reabrira nada)."

$py = 'C:\Users\Alex\AppData\Local\Programs\Python\Python312\python.exe'
$order = @('watchdog.py', 'main.py', 'ac_web.py', 'solar_bridge.py', 'lights_bridge.py', 'power_handler.py')

foreach ($script in $order) {
    $code = @"
import psutil, sys
target = sys.argv[1].lower()
killed = 0
for p in psutil.process_iter(['pid', 'name', 'cmdline']):
    try:
        if 'python' not in (p.info.get('name') or '').lower():
            continue
        cl = p.info.get('cmdline') or []
        if len(cl) >= 2 and cl[1].lower().endswith('\\' + target):
            p.kill()
            killed += 1
    except Exception:
        pass
print(killed)
"@
    try {
        $n = & $py -c $code $script 2>$null
        Write-Host ("[turing] {0}: {1} proceso(s) detenido(s)." -f $script, $n)
    } catch {
        Write-Host ("[turing] {0}: no se pudo comprobar." -f $script)
    }
    Start-Sleep -Milliseconds 400
}

Write-Host "[turing] Detenido. Para arrancar: iniciar_turing_todo.bat (borra el freno solo)."
