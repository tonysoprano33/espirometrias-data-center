# Worker de analisis OCR/PDF y purga de papelera

Guia operativa para el modo cola (`CLINIC_ANALYSIS_MODE=queue`) y la purga
programada de la papelera clinica. El comportamiento por defecto sigue siendo
`sync` (analisis dentro del request) para no cambiar el despliegue actual sin
decision explicita.

## 1. Modo cola para OCR/PDF

Variables:

- `CLINIC_ANALYSIS_MODE=sync|queue` (default `sync`). Un valor invalido cae a
  `sync` con aviso en logs.
- `CLINIC_ANALYSIS_STALE_MINUTES=15` (default `15`): minutos tras los cuales un
  trabajo en estado `running` se considera caido. Al reencolarse o procesarse,
  se reencola si no supero los 3 intentos; si los supero, vence y marca el
  adjunto como fallido para que el medico pueda reintentar.

### Esquema y migracion

El modelo `AttachmentAnalysisJob` se crea en `0024_attachment_analysis_queue`.
La migracion `0025_attachment_analysis_active_unique` agrega la restriccion
unica parcial `clinic_attj_active_uniq` sobre `(attachment)` limitada a los
estados `pending` y `running`:

- Un adjunto no puede tener mas de un trabajo activo a la vez.
- Los trabajos terminados (`done`/`failed`) no bloquean nuevos reintentos.
- Antes de desplegar en produccion, ejecutar `python src/manage.py migrate
  --noinput` (en Render ya corre como `preDeployCommand`). Si una base existente
  tuviera trabajos activos duplicados del mismo adjunto, hay que resolverlos
  antes de aplicar la migracion.

### Encolado, concurrencia e idempotencia

- `enqueue_attachment_analysis` reutiliza un trabajo `pending`/`running`
  existente para el mismo adjunto; si esta `pending` y llega un payload nuevo,
  actualiza `analysis_payload_json`. Si dos requests compiten por crear el
  trabajo, el `IntegrityError` de la restriccion unica se captura y se
  devuelve el trabajo ganador en lugar de duplicar OCR.
- El worker reclama trabajos con `select_for_update(skip_locked=True)` (en
  PostgreSQL permite varios workers sin pisarse; en SQLite serializa por
  transaccion), marca `running`, incrementa `attempts` y registra `worker_id`,
  `started_at` y `available_at`.
- La extraccion OCR/PDF ocurre **fuera** de la transaccion de base. Al aplicar
  el resultado, el worker vuelve a bloquear el job y verifica que siga
  `running` con el mismo `worker_id` y `attempts` (`_job_is_current` /
  `_finish_job`). Un worker viejo que fue reencolado o vencido no puede
  sobrescribir el estado de un intento mas nuevo ni emitir eventos duplicados.
- Los trabajos `running` vencidos se reencolan de forma atomica con
  `select_for_update(skip_locked=True)` sobre job y adjunto. Tras 3 intentos se
  marcan `failed` con error visible para el medico.
- Backoff de reintentos: base 30 s, duplicado por intento y tope 300 s
  (`30 s -> 60 s -> 120 s -> 240 s -> 300 s`), almacenado en `available_at`.
- Las pruebas de cola cubren: subida en cola, reutilizacion en preview API,
  worker exito/fallo, reencolado y vencimiento de trabajos viejos, restriccion
  de trabajo activo unico, comando `process_analysis_jobs` y purga de papelera
  (`src/clinic/test_analysis_queue.py`).

### Procesamiento

En modo `queue` los endpoints de carga/vista previa/reintento guardan el
archivo, crean un `AttachmentAnalysisJob` pendiente y responden de inmediato con
estado `queued`. La UI de la ficha de revision refresca automaticamente
(`queued` -> `processing` -> `done`/`failed`) y pausa el polling cuando la
pestana queda oculta.

```bash
# Drenar una vez hasta N trabajos (apto para cron cada minuto)
python src/manage.py process_analysis_jobs --limit 20

# Loop continuo (apto para Render Background Worker / systemd / contenedor aparte)
python src/manage.py process_analysis_jobs --loop --sleep 5 --worker-id worker-1
```

- Usar el mismo `DATABASE_URL`, `APP_RUNTIME_DIR`/`SUPABASE_*` y
  `CLINIC_ANALYSIS_MODE=queue` que el servicio web.
- El worker necesita las mismas dependencias que el web
  (`pip install --require-hashes -r requirements.lock`), porque ejecuta
  `rapidocr_onnxruntime` y `pypdfium2`.
- `--worker-id` es solo trazabilidad; si se omite se usa hostname/PID.
- El comando imprime el estado de la cola al terminar
  (`pendientes`, `corriendo`, `completados`, `fallidos`).
- Verificar manualmente: `python src/manage.py process_analysis_jobs --limit 5`.

### Economia y capacidad (medicion sintetica local, Python 3.12, SQLite)

Medido con PDFs sinteticos de 1 pagina (texto vectorial de 894 B y escaneo de
imagen 1000x700 px, 34 KB) en una copia temporal de la base de preview; no
sustituye una medicion con Postgres/Supabase y red reales:

| Medicion | Resultado |
|---|---:|
| Extraccion PDF con texto (sin OCR, mediana caliente) | **5,3 ms** |
| Render pagina + inferencia OCR (caliente, preview cacheada) | **399 ms** |
| Analisis OCR de escaneo con carga inicial del motor en el proceso | **990 ms** (inicializacion RapidOCR ~526 ms + OCR) |
| Subida HTTP en modo `sync`, PDF con texto | **111 ms** |
| Subida HTTP en modo `sync`, escaneo (OCR frio) | **1.031 ms** |
| Subida HTTP en modo `queue` (texto o escaneo) | **34-37 ms** (~28x menor que OCR sincrono) |
| Encolado de un trabajo | **~9 ms** |
| Procesamiento worker de un PDF con texto (claim + extraccion + aplicar + evento) | **~28 ms** |
| Reintento/chequeo de cola vacia en proceso | **~1 ms** |
| Invocacion CLI vacia (`process_analysis_jobs --limit 20`, incluye arranque Django) | **~660 ms** |
| Worker CLI procesando 2 escaneos en un mismo proceso (OCR frio + caliente) | **~2,35 s** |

Implicancias economicas:

- Un worker de larga duracion amortiza la carga del modelo (~0,5 s) y procesa
  escaneos a ~2,5 paginas/segundo en un nucleo (orden de ~150/minuto en teoria;
  validar con escaneos reales de mayor resolucion y Postgres). Para una clinica
  con decenas de estudios por dia, un unico worker pequeno sobra; el beneficio
  principal es sacar hasta ~1 s de espera del request web y evitar timeouts
  serverless en picos o escaneos pesados.
- Un cron que lanza `manage.py` cada minuto paga ~0,66 s de arranque de Django
  aunque no haya trabajos; conviene `--loop` en un worker persistente si se
  adopta la cola en produccion.
- **Bloqueo de despliegue actual**: el repositorio no trae un endpoint HTTP de
  cron para analisis (no existe ruta tipo `/cron/...`) ni un servicio `worker`
  en `render.yaml`, y `vercel.json` no declara crons. Activar
  `CLINIC_ANALYSIS_MODE=queue` sin agregar un worker externo (Render Background
  Worker u otra maquina que comparta PostgreSQL) dejaria los trabajos en cola
  sin procesar. El worker de Render es un servicio pago adicional (verificar
  precio vigente antes de aprobar; no se agrego para no duplicar costo sin
  autorizacion). Mientras tanto, mantener `sync` (default) es aceptable para
  una sola instancia y volumen bajo.

### Render (ejemplo de Background Worker, no activado por defecto)

Se puede agregar un segundo servicio en `render.yaml` (no incluido por defecto
para no duplicar costo sin aprobacion):

```yaml
  - type: worker
    name: clinica-espiro-analysis-worker
    runtime: python
    plan: starter
    buildCommand: bash build-render.sh
    startCommand: python src/manage.py process_analysis_jobs --loop --sleep 5
    envVars:
      - key: PYTHON_VERSION
        value: 3.12.11
      - key: APP_ENV
        value: production
      - key: CLINIC_ANALYSIS_MODE
        value: queue
      - key: DATABASE_URL
        # sync: false con el mismo valor que el web, o fromDatabase del proyecto
        sync: false
      - key: APP_RUNTIME_DIR
        value: /var/data
```

### Vercel (Cron)

Vercel Cron puede invocar un endpoint o, en un plan con worker externo, correr
`process_analysis_jobs --limit 20` en una maquina que comparta la base
PostgreSQL. Hoy no hay endpoint cron implementado en `src/clinic/urls.py` ni
crons en `vercel.json`; si no se agrega worker externo o endpoint, mantener
`CLINIC_ANALYSIS_MODE=sync`.

## 2. Purga de papelera clinica

- `AUTO_PURGE_RECYCLE_BIN=False` por defecto.
- `RECYCLE_BIN_RETENTION_DAYS=30` por defecto (minimo 1).
- La UI y la API muestran la politica vigente.
- Solo una cuenta con `clinic.purge_clinical_data` (espirometrista/superuser)
  puede purgar definitivamente desde la API; secretaria puede restaurar pero no
  purgar.

Purga manual / cron:

```bash
# Respeta AUTO_PURGE_RECYCLE_BIN; sin --force no borra nada si esta desactivado
python src/manage.py purge_recycle_bin

# Fuerza la purga con la retencion configurada (uso manual/cron autorizado)
python src/manage.py purge_recycle_bin --force
```

Programar `purge_recycle_bin --force` una vez al dia (por ejemplo cron
`0 3 * * *`) solo despues de confirmar con el cliente la politica de retencion y
tener respaldo verificado de la base y del storage de adjuntos.
