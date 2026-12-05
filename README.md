# Turing Smart Screen: implementación de Alex

Proyecto activo para la pantalla USB. Conserva main.py, configure.py, theme-editor.py, library/, res/, tests/ y los servicios locales usados por los sensores.

- Arranque: iniciar_solo_pantalla.bat o iniciar_turing_todo.bat.
- Arranque automático: start_turing_all.ps1; conserva la misma ruta del Escritorio.
- Dashboard manual: ../smart-home-dashboard/iniciar_solo_dashboard.bat.
- Archivo de experimentos y respaldo de la separación: ../turing-archivo-20261009/.

Los puentes solar_bridge.py, ac_web.py y lights_bridge.py permanecen aquí porque la pantalla los utiliza. El dashboard conserva copias de compatibilidad; no debe arrancarse un segundo juego de servicios en los mismos puertos. El supervisor de Turing solo gestiona pantalla y puentes.

Se conserva el historial Git y los cambios locales previos. Los archivos movidos aparecerán como eliminaciones en Git hasta que se decida registrar la separación. No se ha hecho commit ni push.

Código derivado de https://github.com/mathoudebine/turing-smart-screen-python. Se conservan LICENSE y los avisos GPL-3.0-or-later.

## Limpieza de archivos redundantes

Los lanzadores start_turing_screen.ps1 y start_turing_autostart.ps1 delegan en start_turing_all.ps1, conservando los accesos existentes. La opción -ValidateOnly comprueba los archivos de arranque sin iniciar servicios.

Los generadores de fondos y vistas previas se encuentran en tools/design/. Resuelven sus recursos desde la raíz de Turing aunque se ejecuten desde otra carpeta.

Los ejemplos de temas y residuos antiguos están en ../turing-archivo-20261009/limpieza-redundantes/. Los temas personalizados, las fuentes, los registros recientes y las cachés de sensores permanecen aquí.

La instalación heredada de Home Assistant está en ../home-assistant-legacy/. No forma parte del arranque de Turing. El entorno virtual se ha conservado como instalación histórica: los ejecutables auxiliares pueden contener rutas antiguas.

## Mejoras incorporadas del oficial y forks

- Corrección de restos de texto al reducirse un valor, adaptada del oficial (#1070), conservando los contenedores y anclajes personalizados.
- Renderizado parcial REV A: la pantalla envía las zonas que cambian y omite imágenes idénticas. Se compara en el consumidor de la cola; la caché se invalida al fallar o reconectar el puerto. Puede desactivarse con display.PARTIAL_UPDATES: false en config.yaml.
- Clear() conserva la orientación anterior y se procesa como una transacción completa.
- Configurador con apariencia clara/oscura del sistema y barra de título Windows.
- Carrusel opcional de tus temas en carousel.yaml: cambiar enabled a true activa la rotación sin reiniciar; dwell indica los segundos de cada tema. Solo acepta temas del mismo tamaño y orientación. La detección de gaming pausa el carrusel. Por defecto continúa desactivado.
- Se conservan todos los comandos pendientes de la pantalla; ya no se descartan actualizaciones de widgets distintos al acumularse trabajo.

Las fuentes y los límites de la adaptación están documentados en UPSTREAM-NOTES.md. No se ha actualizado en bloque el entorno Python.
