# Detiene el Dashboard, AC web, Charo (daemon de voz) y Telegram Gateway

$targets = @('dashboard.py', 'ac_web.py', 'gemini_voice_daemon.py', 'telegram_gateway.py')

foreach ($t in $targets) {
    $procs = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        if ($p.CommandLine -and $p.CommandLine -like "*$t*") {
            try {
                Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
                Write-Host "Detenido: $t (PID $($p.ProcessId))"
            } catch {
                Write-Host "No se pudo detener $t (PID $($p.ProcessId)): $_"
            }
        }
    }
}
Start-Sleep -Seconds 1
Write-Host 'Dashboard detenido.'
