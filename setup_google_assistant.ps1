# Google Assistant + Home Assistant Setup Script
# Ejecuta este script en PowerShell como administrador

$ErrorActionPreference = "Stop"
$GCLOUD = "wsl -d Ubuntu -u alex /home/alex/google-cloud-sdk/bin/gcloud"
$HA_CONFIG = "C:\Users\Alex\Desktop\turing-original\homeassistant"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Google Assistant - Home Assistant Setup"
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Step 1: Auth
Write-Host "PASO 1: Autenticación en Google Cloud" -ForegroundColor Yellow
Write-Host "Se abrirá tu navegador. Inicia sesión con tu cuenta de Google." -ForegroundColor Yellow
Write-Host ""

$authUrl = & wsl -d Ubuntu -u alex /home/alex/google-cloud-sdk/bin/gcloud auth login --launch-browser 2>&1
Write-Host $authUrl

# Extract auth URL
if ($authUrl -match "https://accounts.google.com/o/oauth2/auth\?response_type=code") {
    Start-Process $authUrl
    Write-Host "Si el navegador no se abre, copia esta URL manualmente:" -ForegroundColor Yellow
    Write-Host $authUrl -ForegroundColor Gray
}

# Wait for user to complete auth
Write-Host ""
Write-Host "Completa la autenticación en el navegador y presiona ENTER cuando termines..." -ForegroundColor Yellow
Read-Host

# Step 2: Create project
Write-Host "`nPASO 2: Creando proyecto..." -ForegroundColor Yellow
$projectName = "ha-google-$(Get-Date -Format 'yyyyMMddHHmmss')"
& wsl -d Ubuntu -u alex /home/alex/google-cloud-sdk/bin/gcloud projects create $projectName --name="Home Assistant Google" 2>&1
& wsl -d Ubuntu -u alex /home/alex/google-cloud-sdk/bin/gcloud config set project $projectName 2>&1
Write-Host "Proyecto: $projectName" -ForegroundColor Green

# Step 3: Enable APIs
Write-Host "`nPASO 3: Habilitando APIs..." -ForegroundColor Yellow
& wsl -d Ubuntu -u alex /home/alex/google-cloud-sdk/bin/gcloud services enable assistant.googleapis.com homegraph.googleapis.com 2>&1
Write-Host "APIs habilitadas" -ForegroundColor Green

# Step 4: Create service account
Write-Host "`nPASO 4: Creando cuenta de servicio..." -ForegroundColor Yellow
& wsl -d Ubuntu -u alex /home/alex/google-cloud-sdk/bin/gcloud iam service-accounts create ha-ga-sa --display-name="Home Assistant Google Assistant" 2>&1
$saEmail = "ha-ga-sa@$projectName.iam.gserviceaccount.com"
& wsl -d Ubuntu -u alex /home/alex/google-cloud-sdk/bin/gcloud iam service-accounts keys create "/mnt/c/Users/Alex/Desktop/turing-original/homeassistant/ga_service_account.json" --iam-account=$saEmail 2>&1
Write-Host "Clave guardada en: $HA_CONFIG\ga_service_account.json" -ForegroundColor Green

# Step 5: Write YAML config
Write-Host "`nPASO 5: Generando configuración YAML..." -ForegroundColor Yellow
$gaYaml = @"

google_assistant:
  project_id: "$projectName"
  service_account: !include ga_service_account.json
  report_state: true
  expose_domains:
    - climate
    - light
    - switch
    - sensor
  expose_by_default: true
  entity_config:

"@

Add-Content -Path "$HA_CONFIG\configuration.yaml" -Value $gaYaml
Write-Host "Configuración añadida a configuration.yaml" -ForegroundColor Green

# Step 6: Instructions
Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "SETUP COMPLETADO" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Ahora haz esto:" -ForegroundColor Yellow
Write-Host "1. Ve a https://console.cloud.google.com/apis/credentials/consent" -ForegroundColor White
Write-Host "   - Configura pantalla de consentimiento OAuth como 'Externo'" -ForegroundColor White
Write-Host "   - Añade tu email como 'usuario de prueba'" -ForegroundColor White
Write-Host "2. Ve a https://console.cloud.google.com/apis/credentials" -ForegroundColor White
Write-Host "   - Crea ID de cliente OAuth 2.0 (Aplicación web)" -ForegroundColor White
Write-Host "   - URI de redirección: https://oauth-redirect.googleusercontent.com/r/$projectName" -ForegroundColor White
Write-Host "3. Reinicia Home Assistant" -ForegroundColor White
Write-Host "4. En Google Home App: Añadir → Funciona con Google Home → 'Home Assistant'" -ForegroundColor White
Write-Host ""
Write-Host "Project ID: $projectName" -ForegroundColor Cyan
