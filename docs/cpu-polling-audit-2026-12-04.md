# Espirometrías Data Center · CPU y sondeo

4 de diciembre de 2026 · Rama codex/espiro-critical-cpu-polling · Base de producción 97d55c1

## Incidente y atribución

La pantalla de detalle de Revisión médica enviaba un GET a /revision-medica/<id>/cola/ al abrirse y repetía el GET cada 60 segundos mientras estaba visible. El cliente usaba setInterval desde 117ade8, del 14 de julio. La agenda tenía un intervalo de 15 segundos, un primer GET a los 3 segundos y otra actualización al volver a la pestaña. Ambos métodos omitían el envío si document.hidden era verdadero, pero conservaban sus relojes y permitían que la vuelta a la pestaña se cruzara con un GET pendiente.

El 4 de diciembre entre 07:06:45 y 07:56:45 ART, el despliegue dpl_HznjrtsosfyAuctCVjDCHUrAQMGm registró 50 GET distintos, todos 200 y MISS, a la cola. El intervalo entre GET fue de alrededor de 60 segundos. La consulta agrupada devolvió 213 líneas de log, con accesos internos a /_vercel/ping, inicialización de WhiteNoise y el acceso Django asociados al mismo identificador. El usuario había observado 221 registros en su consulta. La deduplicación permite confirmar una cadencia compatible con una pestaña visible, sin identificar quién la abrió ni cuántas pestañas había. Fue la única ruta que apareció en el agrupamiento de esa ventana. No aparecieron clusters de errores de runtime en esa consulta.

Los 70 minutos acumulados y el pico diario de unos 34 minutos son datos de la pantalla de consumo facilitados por el usuario. Las consultas de CPU activa, p95 de duración, memoria y recuentos agregados por ruta devolvieron HTTP 402 por requerir Observability Plus. La CLI de consumo devolvió 404. Hobby aplicó una hora de retención al consultar logs del día anterior. La ruta de cola causa carga periódica demostrada, pero los datos no permiten asignarle el pico diario ni ordenar las rutas por CPU facturada. [Logs de Vercel](https://vercel.com/docs/logs/runtime) · [Observability Query](https://vercel.com/docs/query) · [Medición de Functions](https://vercel.com/docs/functions/usage-and-pricing)

## Arquitectura y alcance

- Producción ejecuta Django WSGI en una función Python 3.12, región cle1, con las rutas de la aplicación enviadas a api/index.py. Las páginas Django usan plantillas y XHR. Hay una interfaz Next separada que consume endpoints Django, sin un mecanismo de polling equivalente en el código revisado. Postgres y archivos remotos se usan a través de los adaptadores existentes. Los benchmarks de este informe fuerzan SQLite y archivos locales temporales.
- La imagen del estudio se carga mediante un POST a /vista-previa/ y luego un GET por página que se muestra. La cola solo actualiza navegación y pendientes. En Chromium contra Django, al cambiar de pestaña y al pulsar **Actualizar cola** no se repitió el POST de vista previa. La imagen de un PDF sintético se decodificó y desapareció el indicador de carga.
- La cola traía todos los estudios de la fecha y todos sus adjuntos para filtrarlos en Python. El estado de agenda ya limitaba los estudios a hoy, pero leía versiones históricas de informes y columnas amplias. La búsqueda de revisión cargaba relaciones completas para calcular los totales globales. Los tres casos tienen comparaciones locales en este informe.
- EXPLAIN QUERY PLAN en SQLite confirmó el uso de clinic_enc_date_deleted_idx para cola y agenda y del índice por encounter_id para adjuntos e informes. Los contadores globales de búsqueda todavía recorren las atenciones sin borrado y ordenan. Los planes de Postgres quedan pendientes.
- Las páginas de estadística, las búsquedas amplias y la agenda de unos 1,32 MB de HTML con 60 filas merecen mediciones específicas si siguen lentas. Hay oportunidades de acotar datos repetidos. Un índice adicional, paginación distinta o cacheo de parte de la respuesta requiere un plan de consulta y una comprobación del flujo.
- La carga de un PDF podía extraer su texto hasta tres veces e invocar OCR dos veces para identidad y medidas. Esto es un costo por carga, separado del sondeo. PDFium, ONNX, OpenCV, NumPy y DOCX se importan cuando se necesitan. El CPU del OCR es una fuente plausible de picos, con volumen de cargas en producción pendiente de medir.
- El aviso de /tmp/ClinicaEspiro/staticfiles/ ocurre al inicializar WhiteNoise sin STATIC_ROOT preexistente. Los finders sirven de todos modos los archivos del proyecto y de Django. Los estáticos públicos probados devolvieron 200 con max-age=60. El aviso por sí solo no distingue un cold start de infraestructura. Una variante local de indexación bajo demanda redujo la inicialización de WhiteNoise de 11,6 a 0,025 ms, con ~2,7% de diferencia en el arranque completo, CPU sin mejora demostrada y estáticos más lentos. Se conserva la configuración. Los 162,96 MB del log del build son la caché de compilación, no una medida del bundle ni del storage facturado.
- Los otros temporizadores relevantes son locales o puntuales: actualización visual de Bronco cada segundo, guardados con espera corta, mensaje de carga de vista previa y diálogo de impresión. No se encontró HTMX periódico, service worker, SSE, WebSocket ni cron configurado en el despliegue. El health check público responde desde Django. Las lecturas remotas y la latencia de Postgres quedan fuera de las cifras locales. La aplicación usa la conexión definida por el entorno y la revisión no cambió el ciclo de conexión.

## Correcciones

1. La revisión visible arranca con 60 segundos entre consultas. Tras respuestas idénticas pasa a 2, 4 y 5 minutos. Un cambio observado vuelve a poner el intervalo en un minuto. Por defecto, tras cinco minutos sin actividad del usuario, la cola se pausa aunque la ficha siga visible. El movimiento de puntero, clic, scroll, toque, teclado o recuperación del foco reanuda y actualiza al instante. **Actualizar cola** también permite hacerlo a demanda. **Mantener cola en vivo** desactiva la pausa por inactividad y consulta cada minuto mientras la pestaña está visible; ocultar la pestaña siempre la pausa. Una novedad puede demorar hasta el siguiente envío automático o esperar al regreso del médico si la cola está en pausa.
2. Agenda y revisión comparten un solo temporizador y una solicitud activa por página. Al ocultar o abandonar la página se cancela el próximo envío y se aborta la petición del cliente. Una función que Vercel ya recibió puede terminar en el servidor. La agenda conserva su ritmo de 15 segundos porque sus filas, signos vitales y estados pueden cambiar durante la atención. Fallos transitorios aplican espera exponencial hasta cinco minutos y un resultado correcto restablece el ritmo. Un 401, 403, 404 o redirección detiene el sondeo de esa página.
3. Django filtra adjuntos y estados de la cola en SQL con EXISTS y selecciona solo el nombre y hora necesarios. La agenda pide la versión más reciente por tipo de informe. La búsqueda de revisión calcula sus contadores con relaciones y columnas acotadas. Las respuestas de estado son privadas y no se almacenan en caché compartida. El análisis reutiliza el texto y el OCR dentro de una sola carga, conservando el cálculo clínico y la distinción PRE/POST.
4. Se evaluó compartir respuestas entre pestañas. Las ocultas quedan suspendidas y dos ventanas visibles pueden actualizarse por separado. Compartir nombres y estado entre documentos del mismo origen añadiría problemas de sesión e invalidación. Pasar la cola a eventos requiere autenticar el canal y emitir eventos para cada cambio pertinente. Se conservó el transporte actual. Un ETag generaría una invocación y seguiría necesitando leer el estado para detectar cambios. Tampoco se cachean versiones de estado clínico entre sesiones.

## Antes y después · banco sintético

Base 97d55c1 y rama de trabajo, en el mismo equipo Windows y Django 6.0.5/Python 3.14.3. SQLite en memoria y archivos únicamente sintéticos en un directorio temporal. El escenario de cola y búsqueda usó 60 estudios por fecha y 20 días históricos. Agenda de estado usó 60 estudios y tres versiones por tipo de informe para los revisados. Las tablas miden CPU de proceso acumulada con muestras calientes, latencia de la petición local, y pico rastreado por Python. El pico excluye memoria nativa y no equivale al RSS ni a memoria provisionada. La latencia no incluye redes de producción. Windows registra CPU con resolución limitada, de ahí que se agreguen varias solicitudes.

| Recorrido | Solicitudes | CPU acumulada antes → después | p50 / p95 antes → después | SQL | Respuesta | Pico Python |
|---|---:|---:|---|---:|---:|---:|
| Cola | 50 | 469 → 172 ms (−63%) | 9,01 / 11,87 → 3,30 / 3,39 ms | 7 → 6 | 545 B | 522 → 71 KiB |
| Estado de agenda | 120 | 2828 → 2016 ms (−29%) | 22,35 / 31,69 → 16,32 / 20,63 ms | 6 → 5 | 100.366 B | 1096 → 743 KiB |
| Búsqueda en revisión | 50 | 7313 → 2125 ms (−71%) | 146,23 / 167,51 → 41,51 / 48,03 ms | 8 → 7 | 57.160 B | 10.922 → 2496 KiB |
| PDF escaneado | 8 | 48,86 → 22,52 s (−54%) | 693,80 / 705,03 → 317,66 / 406,58 ms | 16 → 16 | 315 B | 42.166 → 42.154 KiB |
| PDF con texto | 30 | 469 → 219 ms (−53%) | 14,40 / 17,37 → 8,68 / 9,22 ms | 19 → 19 | 366 B | 160 → 160 KiB |
| Generar DOCX | 30 | 828 → 719 ms | 26,77 / 34,64 → 23,57 / 24,30 ms | 13 → 12 | 80 B, confirmación | 2466 → 2465 KiB |

| Navegación y búsqueda | p50 / p95 antes → después | SQL | Bytes después |
|---|---|---:|---:|
| Abrir agenda | 71,50 / 78,44 → 69,70 / 76,09 ms | 9 | 1.317.871 |
| Listado de pacientes | 16,83 / 17,77 → 16,54 / 16,91 ms | 7 | 109.924 |
| Ficha de atención | 4,71 / 4,96 → 4,60 / 4,68 ms | 8 | 47.177 |
| Buscar por DNI sintético | 6,55 / 6,82 → 6,37 / 6,54 ms | 6 | 377 |
| Buscar estudios | 16,10 / 16,40 → 15,57 / 15,85 ms | 6 | 5254 |

El primer PDF escaneado tardó 1637 → 1248 ms, frente a p50 caliente de 694 → 318 ms. La primera carga de agenda tardó 138 → 132 ms, frente a p50 de 71 → 70 ms. Son primeras llamadas locales, con inicialización de librerías cuando corresponde, y no cold starts medidos en Vercel. Diferencias pequeñas en navegación y DOCX se tratan como comprobación de que no hubo una degradación apreciable en la muestra. El escaneo ejercita OCR real. Las pruebas de regresión verifican por separado la lectura de identidad y del FEV1 POST a partir de una sola inferencia.

## Reposo, varias pestañas y recuperación

Una ejecución de 900,01 segundos con el intervalo adaptativo sin el corte por inactividad redujo los GET de 15 a 5 por ficha visible sin cambios. Dos documentos visibles pasaron de 30 a 10 GET en total. La agenda pasó de 61 a 60 GET por documento visible. Los documentos ocultos registraron 0 GET en ambos casos y todos refrescaron una vez al volver. La medición usa Chromium y un servidor HTTP local con las funciones que inicializan y actualizan la cola en las plantillas anteriores y nuevas. El servidor de prueba sostiene un estado sintético fijo y la visibilidad se controla por documento.

Con el corte por inactividad, la medición final de 900,01 segundos obtuvo estos recuentos. Se excluyen la carga inicial de HTML y estáticos y la comprobación posterior de regreso a cada pestaña.

| Escenario, tiempo real | GET antes | GET después |
|---|---:|---:|
| Una revisión visible abandonada, modo por defecto | 15 | 3 (−80%) |
| Dos revisiones visibles abandonadas, total | 30 | 6 (−80%) |
| Una revisión visible con «Mantener cola en vivo» | 15 | 5 (−67%) |
| Una revisión oculta | 0 | 0 |
| Una agenda visible | 61 | 60 |
| Una agenda oculta | 0 | 0 |

Todas las pestañas ocultas respondieron con un refresco al volver a la vista. La prueba con reloj controlado confirmó además que no se hace ningún GET en la revisión visible después del corte mientras siga sin actividad.

| Escenario continuo sin cambios | 1 hora | 8 horas | 24 horas |
|---|---:|---:|---:|
| Una revisión visible, anterior | 60 | 480 | 1440 |
| Una revisión visible abandonada, modo por defecto | ~3 | ~3 | ~3 |
| Una revisión visible con «Mantener cola en vivo» | ~14 | ~98 | ~290 |
| Una agenda visible, ambas versiones | ~240 | ~1920 | ~5760 |
| Una pestaña oculta todo el período, ambas versiones | 0 | 0 | 0 |

Son **estimaciones**, sin navegación, errores ni recuperación de foco. Una ficha abandonada desde que se abrió deja de lanzar solicitudes al minuto cinco. Con cola estable el conteo estimado cae de 1440 a unas 3 en 24 h (−99,8%). Con la modalidad en vivo cae de 1440 a unas 290 (−80%). Dos pantallas visibles duplican sus conteos respectivos. La pestaña oculta ya evitaba nuevos GET con las APIs de visibilidad del navegador. La mejora comprobable ahí es eliminar el temporizador y abortar una descarga pendiente, sin un porcentaje de reducción de GET que calcular desde cero. Si se aplica el costo medio de CPU del fixture de cola (~9,38 ms antes y ~3,44 ms después), los GET de una revisión estable representan ~13,5 segundos de CPU antes, ~0,01 segundos en abandono con el modo por defecto y ~1,0 segundo con el modo en vivo en 24 h. La extrapolación corresponde a CPU de proceso local de esa ruta. Excluye costo de arranque, latencia de Postgres y otras pantallas. No predice la facturación ni implica un tope de consumo.

La simulación controlada en Chromium comprobó restauración de visibilidad, cancelación, eventos repetidos sin solicitudes duplicadas, un solo registro por ruta, ausencia de XHR superpuestas, esperas de 120 y 240 segundos tras HTTP 503, retorno a 60 segundos tras recuperación, detención por 403 y pausa/restauración con pagehide/pageshow. Con la cola en vivo se comprobó progresión 60/120/240/300 segundos, regreso a 60 segundos al detectar cambios y actualización a demanda. En el modo por defecto se comprobó que, tras cinco minutos sin actividad, no sale ningún GET durante otros quince minutos simulados. Un evento de puntero sintético no reanuda el sondeo y un movimiento real sí. También se cortó la red del navegador y se comprobó que el primer reintento llegó al servidor después de la espera de 120 segundos. La prueba contra Django comprobó la imagen de un estudio, el aviso de nueva ficha, la agenda y la separación entre sus GET y el POST de vista previa.

## Seguridad y riesgos

- Permisos y sesión conservados. Las pruebas comprueban que un usuario autenticado sin permiso médico recibe 403 en la cola. Estado de agenda y cola con private, no-store, sin datos clínicos en el benchmark, sin nuevas credenciales y sin compartir respuestas entre pestañas. SQLite y storage temporal aislados. Los archivos de producción y registros clínicos quedaron fuera de las pruebas.
- El esquema no cambia. Los casos que requieren revisión en staging son la pausa de la cola durante lectura prolongada y el modo en vivo, el plan de las consultas EXISTS y Window en Postgres, y el comportamiento con archivos devueltos por el storage real. Se detectó una contraseña compartida fija en la configuración existente. Su rotación y el reemplazo por cuentas individuales deben coordinarse con los puestos clínicos en un cambio separado.
- El resultado médico sigue dependiendo del flujo existente de validación. El OCR sigue aplicando los mismos criterios. No se certificó ausencia total de regresiones ni una reducción del 80% de toda la cuenta de Vercel.

## Reproducción y publicación

- Usar una copia de 97d55c1 para el argumento --project y repetir con la raíz de esta rama. Ejecutar python scripts/benchmark_review_queue.py y, para agenda, python scripts/benchmark_review_queue.py --scenario agenda_state --history-days 0 --report-versions 3 --repetitions 120. Ejecutar python scripts/benchmark_clinical_flows.py --repetitions 30 --scan-repetitions 8. Los scripts se ejecutan con los requisitos del proyecto y usan datos sintéticos.
- Con Playwright y Chromium disponibles en un entorno local, ejecutar node scripts/benchmark_polling.mjs para pruebas con reloj controlado y node scripts/benchmark_polling.mjs 900 para medición de reposo. POLLING_BASELINE permite elegir el commit anterior; POLLING_CHROMIUM_PATH permite indicar un navegador instalado. El banco usa HTTP local con datos sintéticos para contar tráfico y visibilidad controlada. No envía solicitudes a Vercel.
- Pasaron las 188 pruebas Django en el commit 0086d6b, incluidas las 39 pruebas de agenda y navegación médica ejecutadas también por separado durante el ajuste. Pasaron las cuatro simulaciones Playwright. El flujo autenticado con PDF sintético cargó el JavaScript vía WhiteNoise y decodificó la imagen, antes y después de pausar y reanudar la cola. Django confirmó que no hay cambios de migraciones pendientes.
- Para publicar, revisar la rama y su diff contra main. Hacer primero una vista previa con datos aislados y comprobar agenda, cola, PDF escaneado, impresión y sesión vencida. Comparar en Vercel el uso de proyecto y las invocaciones distintas en ventanas de trabajo equivalentes. Promover solo con autorización. Para volver atrás, restaurar el deployment anterior en Vercel o revertir los commits del cambio en main. La reversión no necesita tocar la base de datos. [Deployments y rollback en Vercel](https://vercel.com/docs/deployments)

## Archivos y prioridades siguientes

| Archivos | Cambio |
|---|---|
| static/clinic-polling.js | Ciclo de vida, reintento, cálculo de inactividad, reanudación, cancelación y actualización manual |
| templates/clinic/doctor_review_detail.html | Intervalo adaptativo, pausa visible, actualización manual y opción para mantener la cola en vivo |
| templates/clinic/dashboard.html | Reutiliza el controlador sin cambiar el flujo de agenda |
| src/clinic/views.py | Consultas de estado y contadores, encabezados privados, entrada al análisis |
| src/clinic/pdf_intake.py | Reutiliza texto y OCR de cada PDF |
| src/clinic/tests.py | Regresiones de permisos, consulta, versiones, casos PRE/POST |
| scripts/benchmark_polling.mjs y scripts/benchmark_*.py | Reproducción local A/B |

1. Medir CPU de proyecto e invocaciones únicas después de publicar en una ventana acordada con el consultorio. Anotar volumen de cargas OCR y uso de agenda para separar el consumo repetitivo del de operaciones intensivas.
2. Medir agenda, que conserva cuatro consultas/minuto y un HTML grande. Si concentra costos, perfilar el payload por fila y evaluar diferencias incrementales con revisión de las actualizaciones concurrentes.
3. Medir el camino de vista previa de PDFs sin sugerencia cacheada, donde una apertura puede volver a ejecutar análisis. Deduplicar solo después de comprobar cómo se retoman los fallos de lectura.
4. Revisar planes Postgres para los contadores históricos y estadísticas. Considerar servir estáticos por CDN y reducir bundle OCR únicamente con medidas de tamaño, arranque y equivalencia de lectura.

| Dimensión | Antes | Después local | Motivo |
|---|---:|---:|---|
| Eficiencia energética | 4/10 | 8/10 | Cadencia estable reducida y reuso de OCR. Falta confirmar CPU facturada y el costo de la agenda visible. |
| Rendimiento | 5/10 | 8/10 | Cola, agenda de estado y cargas más rápidas. El HTML de inicio y los costos de red siguen pendientes de validar. |
| Arquitectura | 6/10 | 8/10 | Temporizador común, consultas acotadas y procesamiento por archivo, sin infraestructura nueva. Persiste el sondeo visible de agenda. |
| Estabilidad | 6/10 | 8/10 | Menos carreras y reintentos controlados, permisos y visualización comprobados localmente. Falta validar tráfico y almacenamiento reales. |
