# Clinica Automatizador Espiro

Aplicacion clinica para agenda, pacientes, revision medica, informes y
estadisticas de una clinica de neumonologia. El stack activo es **Django 6.0
(patch 6.0.11) + Python 3.12** en `src/`; la app se despliega como funcion Python
de Vercel (`api/index.py`) o como servicio web en Render.

## Funcionalidades principales

- Agenda diaria con edicion inline, signos vitales, asistencia, control medico e
  importacion DrApp (OCR/texto).
- Fichas de pacientes con historial longitudinal, adjuntos e informes DOCX/PDF.
- Revision medica con cola de pendientes, lectura automatica de PDF/fotos,
  sugerencia de resultado y validacion final del medico.
- Calendario, estadisticas y papelera clinica con retencion configurable.
- Roles de puesto (`espirometrista`, `secretaria`, `medico`) y trazabilidad de
  eventos por atencion.

## Arquitectura y decisiones vigentes

- **Frontend oficial:** plantillas Django + assets propios en `static/clinic/`.
  `frontend-next/` esta **congelado** como maqueta historica y no se despliega
  (ver `frontend-next/README.md` y `docs/AUDIT-2026-12-16.md`).
- **Capa de vistas:** paquete `src/clinic/views/` dividido por dominio
  (`agenda.py`, `review.py`, `patients.py`, `statistics.py`, `drapp.py`,
  `encounters.py`, `common.py`), con reexportaciones en `__init__.py`.
- **OCR/PDF fuera del request (opcional):** `CLINIC_ANALYSIS_MODE=sync` mantiene
  la lectura inline; `CLINIC_ANALYSIS_MODE=queue` persiste un
  `AttachmentAnalysisJob` y un worker procesa con
  `python src/manage.py process_analysis_jobs --loop` (o `--limit 20` desde cron).
  Los estados de UI incluyen `queued` y `processing`, con refresco automatico en
  la ficha de revision.
- **Vendors self-hosted:** pdf.js, Supabase JS y Tesseract.js/worker/core/tessdata
  se sirven desde `static/vendor/`; no hay CDNs en tiempo de ejecucion.
- **Seguridad:** CSP por nonce sin `unsafe-inline`, `Cache-Control: private,
  no-store` en HTML/JSON autenticados, rate limiting de login, `SameSite=Lax`,
  validacion de uploads (magic bytes, Pillow, ZIP bomb) y fail-fast de
  base/storage en produccion.
- **Dependencias:** `requirements.txt` fija versiones exactas; `requirements.lock`
  incluye hashes para instalacion reproducible (`pip install --require-hashes -r
  requirements.lock`). CI ejecuta `pip-audit` y la suite de tests.
- **Papelera clinica:** por defecto `AUTO_PURGE_RECYCLE_BIN=False` y retencion de
  30 dias (`RECYCLE_BIN_RETENTION_DAYS`). La purga manual/programada se ejecuta con
  `python src/manage.py purge_recycle_bin --force`.

> **Contrasenas:** por pedido expreso del cliente no se modificaron. El codigo
> compartido `ROLE_SESSION_PASSWORD=123` sigue activo y documentado como riesgo
> pendiente de aprobacion en `docs/AUDIT-2026-12-16.md`.

## Configuracion y ejecucion local

1. Crear entorno virtual e instalar dependencias:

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
es adecuado para cron o tareas programadas. Los trabajos trabados se reencolan
o vencen segun `CLINIC_ANALYSIS_STALE_MINUTES` (default 15).

### Telegram para revision medica

1. Crear un bot con `@BotFather` y definir en el entorno:
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` y (opcional)
   `TELEGRAM_BOT_USERNAME`.
2. Registrar el webhook apuntando al despliegue:

   ```powershell
   curl "https://api.telegram.org/bot$env:TELEGRAM_BOT_TOKEN/setWebhook" `
     -d "url=https://<host>/telegram/webhook/" `
     -d "secret_token=$env:TELEGRAM_WEBHOOK_SECRET"
   ```

3. Cada medico con permiso de revision medica entra a **Telegram** en la barra
   superior, genera un codigo y lo envia al bot con `/start CODIGO` (o usa el
   boton directo). Desde ahi puede activar o desactivar el envio automatico.
4. Al cargar un PDF/foto de resultado, el bot envia la imagen (o el PDF) con los
   datos del paciente y botones para elegir N, OL, OM, OMS, OS, RL, RM, RMS, RS
   o codigos mixtos. Al tocar un codigo, la revision queda guardada en la web y
   el mensaje muestra el boton **Volver a dar resultado** para corregir la
   seleccion. Si el medico envia `/disconnect` al bot, se desvincula su chat.
   En la ficha de revision tambien esta el boton manual **Enviar resultado al
   doctor por Telegram**.

## Documentacion

- `docs/AUDIT-2026-12-16.md`: auditoria integral, decisiones y verificacion.
- `docs/ANALYSIS-WORKER.md`: guia operativa del worker OCR/PDF y purga cron.
- `PLAN-APP-ESPIRO.md`: plan funcional original.
- `MIGRATION_PLAN.md`: propuesta historica de migracion a Next.js (congelada).
- `.env.example`: variables de entorno documentadas.
