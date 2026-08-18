#!/bin/bash
# Google Assistant + Home Assistant setup script
GCLOUD=/home/alex/google-cloud-sdk/bin/gcloud
HA_CONFIG=/mnt/c/Users/Alex/Desktop/turing-original/homeassistant

echo "=========================================="
echo "Google Assistant - Home Assistant Setup"
echo "=========================================="
echo ""
echo "PASO 1: Autenticación en Google Cloud"
echo "Se abrirá tu navegador. Inicia sesión con tu cuenta de Google."
echo ""

$GCLOUD auth login --update-adc --quiet 2>&1

echo ""
echo "PASO 2: Creando proyecto..."
PROJECT="ha-google-$(date +%s)"
$GCLOUD projects create $PROJECT --name="Home Assistant Google" --quiet 2>&1
$GCLOUD config set project $PROJECT --quiet
echo "Proyecto: $PROJECT"

echo ""
echo "PASO 3: Habilitando APIs..."
$GCLOUD services enable assistant.googleapis.com homegraph.googleapis.com --quiet 2>&1
echo "APIs habilitadas"

echo ""
echo "PASO 4: Creando cuenta de servicio..."
$GCLOUD iam service-accounts create ha-ga-sa \
    --display-name="Home Assistant Google Assistant" --quiet 2>&1
SA_EMAIL="ha-ga-sa@$PROJECT.iam.gserviceaccount.com"
$GCLOUD iam service-accounts keys create $HA_CONFIG/ga_service_account.json \
    --iam-account=$SA_EMAIL --quiet 2>&1
echo "Service Account creada: $SA_EMAIL"
echo "Clave guardada en: $HA_CONFIG/ga_service_account.json"

echo ""
echo "=========================================="
echo "SETUP COMPLETADO"
echo "=========================================="
echo ""
echo "Project ID: $PROJECT"
echo ""
echo "Ahora ve a https://console.cloud.google.com/apis/credentials/consent"
echo "y configura la pantalla de consentimiento OAuth:"
echo "- User Type: Externo"
echo "- Añade tu email como usuario de prueba"
echo ""
echo "Luego añade esto a configuration.yaml:"
echo ""
cat << GAEOF
google_assistant:
  project_id: "$PROJECT"
  service_account: !include ga_service_account.json
  report_state: true
  expose_domains:
    - climate
    - light
    - switch
    - sensor
  expose_by_default: true
GAEOF
echo ""
echo "Después reinicia HA y en Google Home App añade 'Home Assistant'"
