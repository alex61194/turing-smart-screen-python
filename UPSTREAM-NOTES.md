# Mejoras del oficial y forks adaptadas a esta implementación

Fuentes consultadas el 9 de octubre de 2026:

- Oficial: `mathoudebine/turing-smart-screen-python`, commit `2b33ab4f00a096916dd6a1174441a53a7ec33b03`.
- Fork: `JacquesBronk/turing-smart-screen-python`, rama `display-platform`, commit `776ad3cb2b348e1f318a5453bd10351740f25beb`.
- Referencia adicional: `pilahito/turing-smart-screen-linux`, orientado a instalación y servicios Linux; no se han incorporado sus scripts Linux en este equipo Windows.

## Del oficial

Se adapta el historial del área ocupada por un texto de [lcd_comm.py](https://github.com/mathoudebine/turing-smart-screen-python/blob/2b33ab4f00a096916dd6a1174441a53a7ec33b03/library/lcd/lcd_comm.py). Un valor más corto vuelve a pintar también el área del valor anterior. Se conserva la lógica local de contenedores y anclajes, en lugar de reemplazar la función completa y cambiar los diseños personalizados.

Se adapta la apariencia clara/oscura del sistema del [configurador oficial](https://github.com/mathoudebine/turing-smart-screen-python/blob/2b33ab4f00a096916dd6a1174441a53a7ec33b03/configure.py). La implementación local utiliza una alternativa nativa de Windows para la barra de título y la lectura del registro, para funcionar aunque las dependencias opcionales de apariencia no estén instaladas.

Las restricciones de Pillow, NumPy y Python.NET se actualizan siguiendo el [archivo oficial de dependencias](https://github.com/mathoudebine/turing-smart-screen-python/blob/2b33ab4f00a096916dd6a1174441a53a7ec33b03/requirements.txt), para las versiones que ya tiene instalado el Python 3.12 del equipo y con las que se ejecutaron las pruebas. No se realiza una actualización masiva de paquetes.

## Del fork display-platform

Se adapta el cálculo de bandas cambiadas de [apps/common.py](https://github.com/JacquesBronk/turing-smart-screen-python/blob/776ad3cb2b348e1f318a5453bd10351740f25beb/apps/common.py). A diferencia del ejemplo del fork, aquí se integra en el driver REV A que usa la pantalla existente, admite widgets y parches que se solapan y conserva la cola de envío. La imagen recordada solo se actualiza al terminar el envío. Un error, reconexión, borrado o cambio de orientación invalida la referencia. Los usuarios directos de la biblioteca conservan el envío original salvo que habiliten partial_updates; la aplicación lo habilita por defecto y permite desactivarlo en config.yaml.

Se adapta la rotación y recarga de YAML de [apps/carousel.py](https://github.com/JacquesBronk/turing-smart-screen-python/blob/776ad3cb2b348e1f318a5453bd10351740f25beb/apps/carousel.py) a los temas ya existentes. Utiliza el scheduler, el renderizador y los sensores de esta implementación; no abre otro puerto ni crea un proceso de pantalla adicional. El carrusel se entrega desactivado en carousel.yaml. Exige el mismo tamaño y orientación, conserva la última configuración válida y se pausa cuando RTSS detecta un juego. No se incorporan Prometheus, expresiones eval, comandos Linux de red ni exploraciones de la LAN.

Se corrige también el problema REV A documentado en [DISPLAY.md](https://github.com/JacquesBronk/turing-smart-screen-python/blob/776ad3cb2b348e1f318a5453bd10351740f25beb/DISPLAY.md): Clear conserva la orientación real, incluso si cambió después de encolarse el borrado.

## Conservación y límites

Se conservan sensores, RTSS, MAHM, RGB, suspensión, credenciales y temas personalizados. No se ha incorporado el original mediante merge, porque eso volvería a mezclar archivos retirados del dashboard y sustituiría modificaciones locales. Se han aplicado cambios seleccionados con respaldo.

La comprobación del envío usa un puerto simulado y archivos binarios de referencia. Las cifras de bytes son de las pruebas, no una medición de fluidez en la pantalla física. Los procesos que ya estaban abiertos necesitan reiniciarse para cargar el código actualizado.

El código conserva GPL-3.0-or-later y la atribución del código del que procede. No se ha hecho commit ni push.
