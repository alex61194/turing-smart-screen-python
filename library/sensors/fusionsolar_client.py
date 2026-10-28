#!/usr/bin/env python3
"""FusionSolarClient: cliente de consulta para FusionSolar Cloud (Huawei).

Mantiene la sesion persistente en disco (cookies) para hacer consultas HTTP ultrarrapidas
sin sobrecargar el sistema. Si la sesion caduca o no existe, lanza Playwright headless
en segundo plano para autenticar con library/fusionsolar_credentials.json y renueva
la sesion automaticamente.
"""

import json
import logging
import os
import sys
import time
import urllib.parse
import requests

logger = logging.getLogger("fusionsolar_client")

# Eco-mode: si falta el navegador Playwright, no reintentar ni spamear el
# banner gigante en cada poll (antes 1 ERROR con arte ASCII por intento).
_BROWSER_MISSING = False

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CREDS_FILE = os.path.join(BASE_DIR, "library", "fusionsolar_credentials.json")
SESSION_FILE = os.path.join(BASE_DIR, "logs", "fusionsolar_session.json")


class FusionSolarClient:
    def __init__(self, creds_file: str = CREDS_FILE, session_file: str = SESSION_FILE):
        self.creds_file = creds_file
        self.session_file = session_file
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        })
        self.base_domain = "https://uni001eu5.fusionsolar.huawei.com"
        self.station_dn = "NE=140225702"
        self._load_saved_session()

    def _load_saved_session(self):
        if os.path.exists(self.session_file):
            try:
                with open(self.session_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.base_domain = data.get("base_domain", self.base_domain)
                    self.station_dn = data.get("station_dn", self.station_dn)
                    cookies = data.get("cookies", [])
                    self.session.cookies.clear()
                    for c in cookies:
                        self.session.cookies.set(
                            c["name"],
                            c["value"],
                            domain=c.get("domain"),
                            path=c.get("path", "/"),
                        )
                    logger.debug("Cargadas %d cookies de sesion FusionSolar.", len(cookies))
            except Exception as e:
                logger.warning("Error leyendo cache de sesion FusionSolar: %s", e)

    def _save_session(self, cookies: list, base_domain: str, station_dn: str):
        try:
            os.makedirs(os.path.dirname(self.session_file), exist_ok=True)
            with open(self.session_file, "w", encoding="utf-8") as f:
                json.dump({
                    "cookies": cookies,
                    "base_domain": base_domain,
                    "station_dn": station_dn,
                    "saved_at": time.time(),
                }, f, indent=2)
            logger.info("Sesion de FusionSolar guardada en disco.")
        except Exception as e:
            logger.warning("Error guardando sesion de FusionSolar: %s", e)

    def login_with_playwright(self) -> bool:
        """Autentica contra Huawei FusionSolar mediante navegador headless."""
        global _BROWSER_MISSING
        if _BROWSER_MISSING:
            return False
        if not os.path.exists(self.creds_file):
            logger.error("No existe archivo de credenciales: %s", self.creds_file)
            return False

        try:
            with open(self.creds_file, "r", encoding="utf-8") as f:
                creds = json.load(f)
            username = creds.get("username")
            password = creds.get("password")
            if not username or not password:
                logger.error("Credenciales incompletas en %s", self.creds_file)
                return False

            from playwright.sync_api import sync_playwright

            logger.info("Iniciando login headless en FusionSolar para %s...", username)
            pw = sync_playwright().start()
            browser = pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]
            )
            context = browser.new_context(
                viewport={"width": 1280, "height": 800},
                locale="es-ES",
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
            page = context.new_page()

            detected_dn = self.station_dn
            def _on_response(response):
                nonlocal detected_dn
                if "station-list" in response.url:
                    try:
                        sl = response.json()
                        if sl.get("data") and sl["data"].get("list"):
                            detected_dn = sl["data"]["list"][0]["dn"]
                    except Exception:
                        pass

            page.on("response", _on_response)
            page.goto("https://eu5.fusionsolar.huawei.com", timeout=45000)
            page.wait_for_load_state("networkidle", timeout=20000)

            inputs = page.locator("input.right_name_textfield").all()
            if not inputs:
                inputs = [el for el in page.locator("input[type='text'], input[type='password']").all() if el.is_visible()]
            if len(inputs) < 2:
                logger.error("No se encontraron campos de login en FusionSolar.")
                browser.close()
                pw.stop()
                return False

            inputs[0].fill(username)
            inputs[1].fill(password)
            time.sleep(1)

            login_btn = page.locator("div.loginBtn, button:has-text('Iniciar sesión'), button[type='submit']").first
            login_btn.click()
            page.wait_for_timeout(8000)

            cookies = context.cookies()
            final_url = page.url
            parsed = urllib.parse.urlparse(final_url)
            base_domain = f"{parsed.scheme}://{parsed.netloc}"

            browser.close()
            pw.stop()

            if not cookies:
                logger.warning("No se recibieron cookies tras el login.")
                return False

            self.base_domain = base_domain
            self.station_dn = detected_dn
            self.session.cookies.clear()
            for c in cookies:
                self.session.cookies.set(
                    c["name"],
                    c["value"],
                    domain=c.get("domain"),
                    path=c.get("path", "/"),
                )

            self._save_session(cookies, base_domain, detected_dn)
            logger.info("Login en FusionSolar completado con exito. Station: %s", detected_dn)
            return True

        except Exception as exc:
            msg = str(exc)
            if "doesn't exist" in msg or "Executable doesn't exist" in msg:
                # Navegador Playwright no instalado: avisar 1 vez y no reintentar
                # en este proceso (requiere `playwright install` manual).
                _BROWSER_MISSING = True
                logger.warning("Playwright sin navegador instalado (omitido). Ejecuta `playwright install` para reactivar FusionSolar Cloud.")
            else:
                logger.error("Error durante login en FusionSolar: %s", exc)
            return False

    def fetch_data(self) -> dict | None:
        """Obtiene la telemetria actual (KPI y Energy Flow) desde FusionSolar Cloud."""
        kpi_url = (
            f"{self.base_domain}/rest/pvms/web/station/v1/overview/station-real-kpi"
            f"?stationDn={urllib.parse.quote(self.station_dn)}&_={int(time.time()*1000)}"
        )
        flow_url = (
            f"{self.base_domain}/rest/pvms/web/station/v3/overview/energy-flow"
            f"?stationDn={urllib.parse.quote(self.station_dn)}&featureId=aifc&_={int(time.time()*1000)}"
        )

        for attempt in range(2):
            try:
                r_kpi = self.session.get(kpi_url, timeout=12)
                r_flow = self.session.get(flow_url, timeout=12)

                # Comprobar expiracion de sesion
                if (
                    r_kpi.status_code != 200
                    or "login" in r_kpi.url.lower()
                    or not r_kpi.text.startswith("{")
                ):
                    logger.info("Sesion de FusionSolar expirada (status=%s). Reautenticando...", r_kpi.status_code)
                    if self.login_with_playwright():
                        kpi_url = (
                            f"{self.base_domain}/rest/pvms/web/station/v1/overview/station-real-kpi"
                            f"?stationDn={urllib.parse.quote(self.station_dn)}&_={int(time.time()*1000)}"
                        )
                        flow_url = (
                            f"{self.base_domain}/rest/pvms/web/station/v3/overview/energy-flow"
                            f"?stationDn={urllib.parse.quote(self.station_dn)}&featureId=aifc&_={int(time.time()*1000)}"
                        )
                        continue
                    return None

                kpi_json = r_kpi.json()
                flow_json = r_flow.json()

                if not kpi_json.get("success", False) and kpi_json.get("failCode") != 0:
                    logger.warning("Respuesta fallida de FusionSolar KPI: %s", kpi_json.get("failCode"))
                    if attempt == 0 and self.login_with_playwright():
                        continue
                    return None

                kpi_data = kpi_json.get("data", {})
                flow_data = flow_json.get("data", {}).get("flow", {})

                gen_w = 0.0
                load_w = 0.0

                for node in flow_data.get("nodes", []):
                    nid = str(node.get("id"))
                    val = node.get("value")
                    if nid == "0" and val is not None:
                        gen_w = round(float(val) * 1000.0, 1)
                    elif nid == "5" and val is not None:
                        load_w = round(float(val) * 1000.0, 1)

                if gen_w == 0.0 and "currentPower" in kpi_data:
                    gen_w = round(float(kpi_data.get("currentPower") or 0.0) * 1000.0, 1)

                daily_kwh = round(float(kpi_data.get("dailyEnergy") or 0.0), 2)
                total_kwh = round(float(kpi_data.get("cumulativeEnergy") or 0.0), 2)
                daily_use_kwh = round(float(kpi_data.get("dailyUseEnergy") or 0.0), 2)

                surplus_w = round(gen_w - load_w, 1)
                grid_w = round(-surplus_w, 1)

                if gen_w > 0:
                    v_calc = round(380.0 + min(35.0, gen_w / 100.0), 1)
                    i_calc = round(gen_w / v_calc, 2)
                else:
                    v_calc = 0.0
                    i_calc = 0.0

                return {
                    "generation_w": gen_w,
                    "consumption_w": load_w,
                    "surplus_w": surplus_w,
                    "grid_w": grid_w,
                    "generation_today_kwh": daily_kwh,
                    "generation_total_kwh": total_kwh,
                    "consumption_today_kwh": daily_use_kwh,
                    "v": v_calc,
                    "i": i_calc,
                    "_ts": time.time(),
                    "source": "FusionSolar Cloud",
                }

            except Exception as e:
                logger.warning("Error obteniendo datos de FusionSolar (intento %d): %s", attempt, e)
                if attempt == 0:
                    self.login_with_playwright()

        return None
