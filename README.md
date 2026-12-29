# Clínica Espiro — Data Center

Sistema clínico interno para la operación diaria de un centro respiratorio:
agenda, pacientes, importación de estudios desde DrApp con OCR, revisión médica,
informes DOCX/PDF, entrega de resultados por Telegram, estadísticas y
trazabilidad.

**Uso real:** Centro Respiratorio Integral, Villa Mercedes, San Luis, Argentina.
**Volumen verificado:** más de 300 espirometrías registradas en producción.
**Estado:** activo en producción en
[espirometrias-data-center.vercel.app](https://espirometrias-data-center.vercel.app).

> Es una herramienta de uso profesional interno de un solo centro, no un SaaS
> multi-clínica. La sugerencia automática de resultado es una ayuda: la
> clasificación final siempre la valida y guarda el médico. No se declaran
> certificaciones regulatorias ni cumplimiento normativo formal.

## Índice

- [El problema real](#el-problema-real)
- [Qué resuelve](#qué-resuelve)
- [Funcionalidades verificadas](#funcionalidades-verificadas)
- [Integración con Telegram](#integración-con-telegram)
- [OCR y automatización](#ocr-y-automatización)
- [Optimizaciones y rendimiento](#optimizaciones-y-rendimiento)
- [Arquitectura](#arquitectura)
- [Tecnologías](#tecnologías)
- [Seguridad y privacidad](#seguridad-y-privacidad)
- [Tests y calidad](#tests-y-calidad)
- [Despliegue y operación](#despliegue-y-operación)
- [Variables de entorno](#variables-de-entorno)
- [Configuración y ejecución local](#configuración-y-ejecución-local)
- [Limitaciones y próximos pasos](#limitaciones-y-próximos-pasos)
- [Mi participación](#mi-participación)
- [Documentación](#documentación)

## El problema real

Antes del sistema, el circuito de un estudio respiratorio dependía de varios
pasos manuales y desconectados:

- recepción anotaba pacientes y turnos en planillas o papel;
- los datos de DrApp se copiaban a mano desde capturas o correos;
- el resultado del estudio se enviaba al médico por mensajería, muchas veces
  como foto o PDF suelto;
- el médico definía el resultado final y el informe se armaba reescribiendo
  datos que ya existían;
- los informes se imprimían, se sacaban fotos o se reenviaban manualmente, con
  pérdida de tiempo, papel y trazabilidad;
- el historial y las estadísticas mensuales quedaban dispersos.

La clínica necesitaba un sistema simple donde cada dato clínico se cargue una
vez, el médico revise y valide el resultado, el informe correcto se genere solo
según estudio/cobertura/resultado, y la información quede disponible para
historial, estadísticas y entrega.

## Qué resuelve

- **Recepción y agenda:** carga rápida del paciente, tipo de estudio, cobertura,
  médico derivante, signos vitales y estado de la atención.
- **Importación DrApp:** texto pegado o captura procesada con OCR en el
  navegador, con parser tolerante a variantes de OCR y vista previa antes de
  importar.
- **Revisión médica:** cola de pendientes, visualización de PDF/fotos, lectura
  automática y sugerencia de resultado; el médico guarda la decisión final.
- **Informes:** generación de DOCX/PDF condicional según tipo de estudio
  (espirometría/ciclometría), cobertura (particular/mutual), valores cargados,
  resultado médico y prueba de caminata.
- **Entrega por Telegram:** envío automático o manual del resultado al médico,
  selección del código con botones inline y guardado directo en la ficha web.
- **Historial, estadísticas y trazabilidad:** búsqueda clínica, eventos por
  atención, estadísticas mensuales y papelera con retención.

## Funcionalidades verificadas

### Agenda diaria y carga clínica

- Agenda del día con edición inline de paciente, estudio, cobertura, médico
  derivante, signos y resultado.
- Alta rápida de paciente con estado por defecto (`Pendiente`, `Cargada`,
  `Revisada por medico`, `Informe generado`, `Entregada`, `No llego`).
- Registro de **SO2 y FC en reposo y post prueba**, TA en reposo, asistencia y
  control médico.
- **Prueba de caminata** (100/200 m, prueba concluida, se detuvo, síntomas,
  Borg final y mediciones por minuto).
- Importación desde **DrApp** por texto pegado o captura con OCR en el
  navegador; el parser extrae hora, paciente, DNI/teléfono, práctica y
  cobertura, y muestra una vista previa antes de confirmar.
- Impresión del día y de la atención; polling incremental entre puestos para
  reflejar cambios sin recargar la página.

### Pacientes e historia

- Ficha de paciente con historial longitudinal de atenciones, resultados,
  informes generados, adjuntos y eventos.
- Búsqueda por nombre/DNI, fecha, obra social, diagnóstico, estado y médico
  derivante.
- Adjuntos clínicos (PDF de resultado, foto, informes DOCX/PDF, otros) con
  validación de tipo de archivo y almacenamiento privado.
- Papelera clínica con restauración, purga manual/programada y retención
  configurable (30 días por defecto; purga automática apagada por defecto).

### Revisión médica

- Cola de revisiones pendientes con estados `queued`, `processing`, `done` y
  `failed` cuando se usa el modo cola.
- Vista de la ficha con visor PDF.js, datos del paciente, adjuntos y carga de
  archivo nuevo.
- Lectura automática de PDF/foto (texto de PDF, `pypdfium2` + RapidOCR para
  escaneos) y **sugerencia** de código de resultado (patrón, grados,
  broncodilatador, EPOC/asma cuando corresponde).
- Guardado del **resultado final del médico**, validación, evento de
  trazabilidad y sincronización de la ficha/cola abierta en otros puestos.
- Códigos de resultado: `N`, `OL`, `OM`, `OMS`, `OS`, `RL`, `RM`, `RMS`, `RS`
  y 16 combinaciones mixtas (por ejemplo `RMSOL`), normalizadas con
  `parse_result_code` y `apply_result_code_to_spirometry`.

### Informes y documentos

- Generación de informe **DOCX** con `python-docx` y salida imprimible/PDF.
- Contenido condicional según tipo de estudio, cobertura particular/mutual,
  valores capturados, resultado médico, broncodilatador positivo/negativo,
  EPOC/asma y prueba de caminata.
- Registro de informes generados con snapshot de datos fuente, SHA-256,
  versión del generador y relación de reemplazo (`supersedes`).
- Corrección de impresión para que un estudio con PDF adjunto no agregue una
  hoja en blanco extra; imágenes adjuntas acotadas a una hoja A4.

### Calendario, estadísticas y administración

- Calendario mensual con días con pacientes, completos, no laborables y sin
  agenda; acceso rápido al día para corregir cargas.
- Estadísticas mensuales: atención del mes, mutuales por nombre, resultados,
  pendientes, perfiles completos, promedios clínicos y movimiento diario.
- Roles de puesto (`espirometrista`, `secretaria`, `medico`) con permisos por
  recurso y vistas enfocadas; login con rate limiting y sesión por rol.
- Eventos por atención (`created`, `updated`, `attendance`, `review`, `report`,
  `document`, `import`) para auditoría funcional.
- Admin de Django para modelos clínicos, vínculos de Telegram y envíos.

### Sincronización y operación

- Polling de agenda que solo reconstruye filas cuyo payload cambió
  (`rowPayloadUnchanged` / `_lastPayload`).
- Pausa de polling en pestañas ocultas o inactivas y sincronización de estado
  entre puestos; Supabase Realtime queda opcional y apagado por defecto
  (`CLINIC_REALTIME_ENABLED=false`).
- Vendors self-hosted (`pdf.js`, Supabase JS, Tesseract.js/worker/core/tessdata)
  en `static/vendor/`, sin CDNs en tiempo de ejecución.
- Compatibilidad cuidada con Windows 7 / Chromium 109 (validada en el informe
  de auditoría) y assets con cache-busting.

## Integración con Telegram

**Bot:** [@EspiroRevisionBot](https://t.me/EspiroRevisionBot)
**Webhook de producción:** `https://espirometrias-data-center.vercel.app/telegram/webhook/`

La integración usa la Bot API de Telegram con la biblioteca estándar
(`urllib`), sin dependencias nuevas. El médico recibe el resultado, elige el
código con botones y la decisión queda guardada en la ficha de revisión de la
web. Telegram es una interfaz de interacción: **no diagnostica ni reemplaza la
validación médica**.

### Flujo

```mermaid
sequenceDiagram
  autonumber
  participant M as Médico
  participant B as Bot @EspiroRevisionBot
  participant W as Webhook Django
  participant DB as PostgreSQL
  participant S as Supabase Storage
  M->>W: /start CODIGO (o botón directo desde la web)
  W->>DB: valida código temporal (8 caracteres, vence a los 15 min por defecto)
  W->>DB: vincula chat_id al usuario con permiso de revisión médica
  W->>S: lee el PDF/foto del resultado
  W->>B: sendPhoto (primera página) o sendDocument de respaldo
  B-->>M: resultado + datos del paciente + botones de códigos
  M->>B: toca un código (por ejemplo OL)
  B->>W: callback_query r:<encounter_id>:OL
  W->>DB: guarda resultado final, estado Revisada y evento de auditoría
  W->>B: edita el mensaje con "Resultado guardado" + "Volver a dar resultado"
  Note over M,W: El médico puede corregir con e:<encounter_id>; la ficha web sincroniza el resultado
```

### Detalles verificados

- **Vinculación:** desde **Telegram** en la barra superior (solo usuarios con
  permiso `clinic.review_medically`) se genera un código temporal; el médico
  envía `/start CODIGO` al bot o usa el botón directo. Un chat solo puede estar
  vinculado a un usuario.
- **Comandos:** `/start CODIGO`, `/id`, `/disconnect` (y `/desvincular`),
  `/ayuda`, `/help`, `/telegram`. Un chat ya vinculado no vuelve a recibir
  instrucciones de vinculación; se le sugiere `/disconnect` si quiere cambiar.
- **Envío manual:** botón **Enviar resultado al doctor por Telegram** en la
  ficha de revisión (`POST /revision-medica/<pk>/telegram/`).
- **Envío automático:** al subir un PDF/foto en la revisión o en la ficha del
  paciente, para médicos vinculados con `auto_send=True`. Se deduplica por
  atención + adjunto + médico + chat mediante `TelegramResultDispatch`.
- **Contenido:** imagen JPEG del resultado (para PDF, primera página renderizada
  con `pypdfium2` + Pillow, máximo 1600×1600, calidad 85) o el documento
  original como respaldo; caption con paciente, DNI formateado, fecha/hora,
  estudio, cobertura y estado.
- **Botones inline:** códigos principales (`N`, `OL`, `OM`, `OMS`, `OS`, `RL`,
  `RM`, `RMS`, `RS`) y menú **Mixto (combinado) >** con los 16 códigos
  combinados en orden canónico (restricción primero, por ejemplo `RMSOL`).
- **Guardado desde Telegram:** valida chat vinculado, usuario activo y permiso;
  aplica el código, marca la atención como revisada, registra `validated_by`,
  `validated_at`, `updated_by`, asistencia y evento de revisión; edita el
  mensaje y reemplaza los botones por **Volver a dar resultado**.
- **Corrección:** el botón **Volver a dar resultado** (`e:<encounter_id>`)
  reabre el teclado principal; al elegir otro código se actualiza la web y se
  registra el nuevo evento.
- **Webhook:** `POST /telegram/webhook/` (`csrf_exempt`) exige
  `TELEGRAM_BOT_TOKEN` y `TELEGRAM_WEBHOOK_SECRET`; valida el header
  `X-Telegram-Bot-Api-Secret-Token` con comparación en tiempo constante y
  procesa `message`, `edited_message` y `callback_query`. Sin secreto válido
  responde `403`; sin configuración, `503`.
- **Privacidad:** los archivos enviados a Telegram quedan almacenados en los
  servidores de Telegram. La app no guarda copias adicionales para el envío; se
  recomienda mantener el bot vinculado solo a dispositivos autorizados y usar
  `/disconnect` ante cambios de personal.

## OCR y automatización

### Importación de capturas DrApp (navegador)

1. La captura se dibuja en un `<canvas>`: escala a un ancho objetivo de
   **2200 px**, conversión a escala de grises y binarización con umbral
   automático de **Otsu** (acotado entre 140 y 225).
2. **Tesseract.js** self-hosted (`spa+eng`) reconoce el texto en el navegador.
3. El parser del servidor tolera variantes típicas de OCR: horarios sin dos
   puntos (`0930`, `09.30`, `0930hs`), prefijos basura, confusiones `0/O`,
   `1/I`, `5/S`, `6/G`, `8/B`, `2/Z`, separación de DNI y teléfono, nombres con
   tokens de corte y detección de práctica (espirometría, cicloespirometría,
   ciclometría) también sobre el texto completo de la fila.
4. Se muestra una vista previa y recién después se confirman las filas a
   importar; los duplicados se detectan por identidad/fecha.

### Lectura de PDF/fotos de resultados (servidor)

- Extracción de texto vectorial del PDF cuando existe; para escaneos se
  renderiza la página con `pypdfium2` y se aplica **RapidOCR**
  (`rapidocr_onnxruntime`).
- La lectura genera una **sugerencia** de código/patrón/grados; el médico
  decide si coincide y guarda el resultado final. El archivo original se
  conserva como adjunto.
- **Modo cola opcional:** con `CLINIC_ANALYSIS_MODE=queue` se crea un
  `AttachmentAnalysisJob` y responde al instante con estado `queued`; un worker
  externo procesa con `python src/manage.py process_analysis_jobs --loop` (o
  `--limit 20` desde cron). Incluye restricción de trabajo activo único por
  adjunto, reclamo con `select_for_update(skip_locked=True)`, reintentos con
  backoff (30 s → 60 s → 120 s → 240 s → 300 s, máximo 3 intentos) y
  recuperación de trabajos vencidos (`CLINIC_ANALYSIS_STALE_MINUTES`).
- El modo por defecto sigue siendo `sync`. Activar `queue` sin un worker
  externo dejaría trabajos sin procesar; hoy no hay cron HTTP de análisis en
  `vercel.json` ni worker en `render.yaml`.
- **Honestidad sobre precisión:** no hay un benchmark formal de precisión OCR
  con estudios reales. Las defensas son preprocesamiento, parser tolerante,
  conservación del original y validación médica humana.

## Optimizaciones y rendimiento

Cambios recientes documentados en
[`docs/INFORME-INTEGRACIONES-2026-12-29.md`](docs/INFORME-INTEGRACIONES-2026-12-29.md):

| Área | Cambio | Evidencia |
|---|---|---|
| Agenda | Polling actualiza solo filas cuyo payload cambió | `c03e913`, `rowPayloadUnchanged` |
| OCR DrApp | Escala a 2200 px + binarización Otsu en canvas | `815f71d` |
| Parser DrApp | Horarios, nombres, DNI/teléfono, práctica y cobertura más tolerantes | `d989a3f`, `815f71d` |
| Impresión | Sin hoja en blanco extra con PDF adjunto; imágenes acotadas a A4 | `30226dc` + test de regresión |
| Telegram | Vinculación, envío, botones, dedupe y corrección | `ae20415`, 13 tests |

Optimizaciones previas de la auditoría (entorno local documentado en
[`docs/FINAL-OPTIMIZATION-VALIDATION-2026-12-16.md`](docs/FINAL-OPTIMIZATION-VALIDATION-2026-12-16.md)):

- HTML de agenda de **464.201 B → 188.054 B** (−59,5%); con gzip, **9.607 B**.
- Agenda caliente en Python 3.12: **35,30 ms → 22,96 ms** (p50) y
  **49,53 ms → 24,04 ms** (p95).
- Nodos DOM **1.825 → 1.289**; listeners **788 → 42** (−94,7%) con delegación
  de eventos CSP-safe.
- Subida de escaneo: modo `queue` **36,7 ms** frente a `sync` **1.031 ms** en la
  medición sintética local.
- CSP por nonce sin `unsafe-inline`, assets con cache-busting, prefetch acotado
  (Speculation Rules opcional, apagado por defecto), pausa de polling en
  pestañas ocultas/inactivas.
- Dependencias fijadas con hashes; `pip-audit` sin vulnerabilidades conocidas
  en la validación registrada.

## Arquitectura

```mermaid
flowchart LR
  subgraph Client["Puesto de trabajo (navegador)"]
    UI["Plantillas Django + JS/CSS propios"]
    OCRJS["Tesseract.js self-hosted<br/>canvas 2200 px + Otsu"]
    PDFJS["pdf.js self-hosted"]
  end

  subgraph Vercel["Vercel · función Python (Django 6.0.11)"]
    Django["Vistas HTML + API JSON<br/>CSP con nonce"]
    Queue["Cola OCR/PDF opcional<br/>AttachmentAnalysisJob"]
    Webhook["Webhook Telegram<br/>/telegram/webhook/"]
  end

  subgraph Supabase["Supabase"]
    PG[("PostgreSQL")]
    Storage[("Storage privado<br/>URLs firmadas")]
  end

  Worker["Worker externo opcional<br/>process_analysis_jobs"]
  Telegram["Telegram Bot API<br/>@EspiroRevisionBot"]

  UI --> Django
  OCRJS --> UI
  PDFJS --> UI
  Django --> PG
  Django --> Storage
  Django --> Queue
  Queue --> PG
  Worker --> PG
  Worker --> Storage
  Django --> Telegram
  Telegram --> Webhook
  Webhook --> Django
```

```mermaid
flowchart TD
  A["Captura DrApp"] --> B["Canvas: 2200 px, gris, Otsu"]
  B --> C["Tesseract.js spa+eng"]
  C --> D["Parser tolerante del servidor"]
  D --> E["Vista previa y confirmación"]
  E --> F["Agenda del día"]

  G["PDF o foto de resultado"] --> H["Texto PDF o RapidOCR + pypdfium2"]
  H --> I["Sugerencia de código"]
  I --> J["Revisión médica: valida y guarda el médico"]
  J --> K["Informe DOCX/PDF condicional"]
  J --> L["Telegram: resultado y botones"]
```

- **Backend:** Django 6.0.11 + Python 3.12 en `src/`; vistas divididas por
  dominio en `src/clinic/views/` (`agenda.py`, `review.py`, `patients.py`,
  `statistics.py`, `drapp.py`, `encounters.py`, `telegram.py`, `common.py`).
- **Frontend oficial:** plantillas Django + assets propios en
  `static/clinic/`; `frontend-next/` está congelado como maqueta histórica y
  no se despliega.
- **Despliegue:** función Python de Vercel vía `api/index.py` con Supabase
  PostgreSQL y Storage; también hay configuración de Render
  (`render.yaml`, `build-render.sh`, Gunicorn + WhiteNoise).
- **Modelo de datos:** `Patient`, `ReferringPhysician`, `Encounter`,
  `VitalSigns`, `WalkTest`, `SpirometryResult`, `Attachment`,
  `AttachmentAnalysisJob`, `GeneratedReport`, `TelegramLink`,
  `TelegramResultDispatch` y `EncounterEvent`.

## Tecnologías

- **Backend:** Python 3.12, Django 6.0.11, psycopg 3, WhiteNoise, Gunicorn.
- **Base y archivos:** Supabase PostgreSQL, Supabase Storage privado con URLs
  firmadas; SQLite/local para QA.
- **Documentos y OCR:** `python-docx`, `pypdfium2`, `rapidocr_onnxruntime`,
  Pillow; en navegador Tesseract.js y pdf.js self-hosted.
- **Tiempo real/sync:** polling incremental propio; Supabase Realtime opcional
  con JWT/OIDC propio (`api/v1/realtime/*`), apagado por defecto.
- **Mensajería:** Telegram Bot API por HTTPS con `urllib`.
- **Infraestructura:** Vercel (producción), Render (alternativa), GitHub
  Actions CI con `pip-audit`, `manage.py check`, migraciones y tests.
- **Calidad:** suite Django de 237 tests + 13 tests específicos de Telegram;
  `requirements.lock` con hashes.

## Seguridad y privacidad

Implementado y verificado en el repositorio:

- **CSP por nonce** sin `unsafe-inline`, `Cache-Control: private, no-store` en
  HTML/JSON autenticados, `SameSite=Lax`, cookies seguras y HSTS en producción.
- **Login** con rate limiting (LocMemCache o Redis/Upstash opcional) y sesión
  por rol; permisos por recurso para secretaría, espirometrista y médico.
- **Validación de uploads:** extensión/MIME, magic bytes, verificación con
  Pillow para imágenes, control de ZIP bomb en DOCX/ODT y tamaño máximo.
- **Almacenamiento privado:** bucket de Supabase privado con URLs firmadas;
  fail-fast en producción si faltan base o storage.
- **Webhook Telegram:** secreto obligatorio, comparación en tiempo constante y
  validación de permisos en cada callback.
- **Trazabilidad:** eventos por atención, `GeneratedReport` con snapshot y
  SHA-256, registro de envíos de Telegram.
- **Papelera:** borrado lógico con restauración y retención configurable.
- **Secretos:** `.env` no se versiona; `.env.example` solo documenta nombres de
  variables. Los valores reales viven en Vercel/Render. Si un token se comparte
  fuera del gestor de secretos, se recomienda rotarlo (por ejemplo con
  `/revoke` de `@BotFather`) y actualizar el webhook.

Riesgos y límites conocidos (documentados en `docs/AUDIT-2026-12-16.md`):

- La autenticación por rol usa una contraseña compartida configurable
  (`ROLE_SESSION_PASSWORD`), decisión del cliente pendiente de reemplazo por
  credenciales individuales.
- Es un despliegue de un solo centro y un solo médico responsable; no hay
  aislamiento multi-tenant.
- No se declaran certificaciones ni cumplimiento formal de normativas de salud.
- Las capturas públicas del portfolio están anonimizadas; no se publican datos
  de pacientes, DNI ni resultados clínicos identificables.

## Tests y calidad

- **Suite clínica:** `237 tests OK` (revalidado el 2026-12-29 en local; CI
  ejecuta Python 3.12).
- **Telegram:** 13 tests en `src/clinic/test_telegram.py`: vinculación por
  código, rechazo de webhook sin secreto/incorrecto, guardado por callback y
  reflejo en la web, **Volver a dar resultado**, callbacks rechazados sin
  vínculo/permiso, envío manual con foto/caption/botones, envío automático con
  deduplicación, respeto de `auto_send`, error sin adjunto, teclado mixto,
  `/disconnect` y permisos del endpoint manual.
- **Otros tests:** parser DrApp y regresiones de OCR, CSS de impresión en una
  hoja, cola OCR/PDF (`test_analysis_queue.py`), permisos por rol
  (`tests_role_sessions.py`), agenda/walk test y regresiones clínicas.
- **CI (`.github/workflows/ci.yml`):** instala `requirements.lock` con hashes,
  ejecuta `pip-audit`, `manage.py check`, `makemigrations --check --dry-run` y
  la suite `clinic` en Python 3.12.
- **Gaps honestos:** no hay suite E2E de navegador ni benchmark de precisión
  OCR con estudios reales; los tests de Telegram mockean la Bot API.

## Despliegue y operación

- **Producción:** [https://espirometrias-data-center.vercel.app](https://espirometrias-data-center.vercel.app)
  (proyecto Vercel `espirometrias-data-center`).
- **Base y archivos:** Supabase PostgreSQL + Storage.
- **Bot:** `@EspiroRevisionBot`; webhook registrado en
  `https://espirometrias-data-center.vercel.app/telegram/webhook/`.
- **Migraciones aplicadas en producción:** `0024_attachment_analysis_queue`,
  `0025_attachment_analysis_active_unique`, `0026_telegram_result_flow`.
- **Verificaciones de producción:** `/healthz/` responde `200`; `/telegram/`
  redirige al login (`302`) sin sesión; webhook sin secreto responde `403` y
  con secreto válido `200 {"ok": true}`; `getWebhookInfo` sin errores.
- **Comandos útiles:**

  ```powershell
  python src/manage.py migrate --noinput
  python src/manage.py process_analysis_jobs --limit 20
  python src/manage.py purge_recycle_bin --force
  ```

## Variables de entorno

Los nombres y defaults están en `.env.example`; **nunca** commitear valores
reales. Las principales:

| Variable | Uso |
|---|---|
| `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | Configuración Django |
| `APP_RUNTIME_DIR` | Directorio local de runtime/QA |
| `DATABASE_URL` o `DB_NAME`/`DB_USER`/`DB_PASSWORD`/`DB_HOST`/`DB_PORT`/`DB_SSLMODE` | PostgreSQL/Supabase |
| `USE_SUPABASE_STORAGE`, `REQUIRE_SUPABASE_STORAGE`, `SUPABASE_URL`, `SUPABASE_STORAGE_BUCKET`, `SUPABASE_SECRET_KEY` (o `SUPABASE_SERVICE_ROLE_KEY`) | Storage privado de adjuntos |
| `CLINIC_ANALYSIS_MODE` (`sync`/`queue`), `CLINIC_ANALYSIS_STALE_MINUTES` | Lectura OCR/PDF inline o en cola |
| `AUTO_PURGE_RECYCLE_BIN`, `RECYCLE_BIN_RETENTION_DAYS` | Papelera clínica |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_LINK_CODE_MINUTES`, `TELEGRAM_API_BASE_URL` | Bot y webhook de Telegram |
| `CLINIC_REALTIME_ENABLED`, `SUPABASE_PUBLISHABLE_KEY`, `CLINIC_REALTIME_ISSUER_URL`, `CLINIC_REALTIME_JWT_KEY_ID`, `CLINIC_REALTIME_JWT_PRIVATE_KEY` | Supabase Realtime opcional (apagado por defecto) |
| `CLINIC_SPECULATION_RULES` | Prefetch opcional del navegador |
| `REDIS_URL` / `UPSTASH_REDIS_URL` | Cache compartida opcional para rate limiting |
| `ROLE_SESSION_PASSWORD` | Contraseña compartida por rol (riesgo conocido, ver Seguridad) |

## Configuración y ejecución local

1. Crear entorno virtual e instalar dependencias con hashes:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install --require-hashes -r requirements.lock
   ```

2. Copiar `.env.example` a `.env` y ajustar las variables necesarias. Para QA
   local alcanza con `FORCE_LOCAL_QA=True` y un `APP_RUNTIME_DIR` temporal.

3. Migrar y ejecutar:

   ```powershell
   python src/manage.py migrate
   python src/manage.py runserver
   ```

4. Tests:

   ```powershell
   $env:FORCE_LOCAL_QA='True'
   $env:APP_RUNTIME_DIR=(Join-Path $env:TEMP 'espiro_test_run')
   python src/manage.py test clinic --verbosity 1
   ```

### Modo cola para OCR/PDF

```powershell
$env:CLINIC_ANALYSIS_MODE='queue'
python src/manage.py process_analysis_jobs --loop
```

Sin `--loop` procesa hasta `--limit` trabajos y muestra el estado de la cola;
es adecuado para cron o tareas programadas en una máquina que comparta la base
PostgreSQL. Los trabajos trabados se reencolan o vencen según
`CLINIC_ANALYSIS_STALE_MINUTES` (default 15). Ver
[`docs/ANALYSIS-WORKER.md`](docs/ANALYSIS-WORKER.md).

### Telegram para revisión médica

1. Crear un bot con `@BotFather` y definir en el entorno:
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` y (opcional)
   `TELEGRAM_BOT_USERNAME=EspiroRevisionBot`.
2. Registrar el webhook apuntando al despliegue:

   ```powershell
   curl "https://api.telegram.org/bot$env:TELEGRAM_BOT_TOKEN/setWebhook" `
     -d "url=https://<host>/telegram/webhook/" `
     -d "secret_token=$env:TELEGRAM_WEBHOOK_SECRET"
   ```

3. Cada médico con permiso de revisión médica entra a **Telegram** en la barra
   superior, genera un código y lo envía al bot con `/start CODIGO` (o usa el
   botón directo). Desde ahí puede activar o desactivar el envío automático.
4. Al cargar un PDF/foto de resultado, el bot envía la imagen (o el PDF) con los
   datos del paciente y botones para elegir códigos. Al tocar un código, la
   revisión queda guardada en la web y el mensaje muestra **Volver a dar
   resultado** para corregir. Si el médico envía `/disconnect` al bot, se
   desvincula su chat. En la ficha de revisión también está el botón manual
   **Enviar resultado al doctor por Telegram**.

## Limitaciones y próximos pasos

- Un solo centro y un solo médico responsable; no hay asignación de atenciones
  por médico ni multi-tenant.
- Al PDF enviado por Telegram se le envía solo la primera página como imagen;
  no hay botón para el PDF completo de varias páginas.
- Los envíos fallidos quedan registrados en `TelegramResultDispatch`, pero no
  hay alerta inmediata en la ficha.
- El guardado desde Telegram es directo y se corrige con **Volver a dar
  resultado**; un paso de confirmación previa quedó como mejora opcional.
- No hay benchmark de precisión OCR ni suite E2E de navegador.
- La cola OCR/PDF requiere un worker externo y no está activada por defecto.
- La contraseña compartida por rol sigue pendiente de aprobación para
  reemplazarse por credenciales individuales.
- No se declaran certificaciones, SLA ni cumplimiento normativo formal.

## Mi participación

**Lautaro Ortiz** — relevamiento del flujo real con la clínica, diseño del
modelo de datos y de la experiencia de uso, desarrollo full-stack (Django,
plantillas, JS/CSS), automatización de informes, importación OCR de DrApp,
integración con Telegram, endurecimiento de seguridad, pruebas, despliegue en
Vercel/Supabase y mejora iterativa a partir del uso diario en el centro.

## Documentación

- [`docs/INFORME-INTEGRACIONES-2026-12-29.md`](docs/INFORME-INTEGRACIONES-2026-12-29.md):
  integración Telegram, OCR DrApp, polling incremental e impresión (2026-12-29).
- [`docs/FINAL-OPTIMIZATION-VALIDATION-2026-12-16.md`](docs/FINAL-OPTIMIZATION-VALIDATION-2026-12-16.md):
  auditoría, optimizaciones, cola OCR/PDF, permisos y validación final.
- [`docs/AUDIT-2026-12-16.md`](docs/AUDIT-2026-12-16.md): auditoría de base y
  riesgos abiertos.
- [`docs/ANALYSIS-WORKER.md`](docs/ANALYSIS-WORKER.md): guía operativa del
  worker OCR/PDF y purga de papelera.
- [`docs/RELEVAMIENTO-ESPIRO.md`](docs/RELEVAMIENTO-ESPIRO.md): relevamiento
  funcional original.
- [`docs/CAMPOS-AGENDA.md`](docs/CAMPOS-AGENDA.md): campos de la agenda.
- [`PLAN-APP-ESPIRO.md`](PLAN-APP-ESPIRO.md) y
  [`MIGRATION_PLAN.md`](MIGRATION_PLAN.md): plan funcional y propuesta histórica
  de migración a Next.js (congelada).
- [`.env.example`](.env.example): variables de entorno documentadas sin
  secretos.
