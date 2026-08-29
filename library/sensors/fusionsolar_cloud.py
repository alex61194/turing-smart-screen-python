#!/usr/bin/env python3
"""FusionSolarCloudMonitor: adaptador sobre el monitor original.

El módulo original se perdió del disco; la implementación real y probada
(bridge Modbus local + scraper Playwright del portal FusionSolar) sigue viva
en ``library.sensors.sensors_custom._FusionSolarMonitor``. Este envoltorio
recupera la clase que ``dashboard.py`` importa al arrancar:

    from library.sensors.fusionsolar_cloud import FusionSolarCloudMonitor
    _FUSION_MONITOR = FusionSolarCloudMonitor(credentials_path=...)
    _FUSION_MONITOR.start()
    _FUSION_MONITOR.ready   -> bool
    _FUSION_MONITOR.get(clave)

El parámetro ``credentials_path`` se acepta por compatibilidad: la
implementación delegada carga sus credenciales y su caché en disco sola.
"""

from .sensors_custom import _FusionSolarMonitor

__all__ = ["FusionSolarCloudMonitor"]


class FusionSolarCloudMonitor:
    def __init__(self, credentials_path=None):
        self._impl = _FusionSolarMonitor.get_instance()

    def start(self):
        self._impl.start()

    def stop(self):
        self._impl.stop()

    @property
    def ready(self):
        return self._impl.ready

    def get(self, key):
        return self._impl.get(key)
