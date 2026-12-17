# Informe integral único — Auditoría, optimización, cola OCR/PDF, permisos y validación final

**Proyecto:** Clínica Espiro — Data Center (Django)
**Fecha:** 2026-12-16
**Worktree:** `E:\espiro\.codex-espiro-epoc-bronco`
**Rama:** `codex/espiro-event-driven-realtime` (base `c106345`)
**Estado:** cambios consolidados en commit local (rama `codex/espiro-event-driven-realtime`), sin push ni deploy; pendientes de aprobación del usuario para publicar.
**Alcance de este documento:** consolidación en un único informe de la auditoría integral, las optimizaciones de rendimiento/frontend, la sincronización clínica entre puestos, el endurecimiento de la cola OCR/PDF, la compatibilidad con Windows 7, la verificación de permisos por rol, la validación final en Python 3.12/PostgreSQL y la recomendación de despliegue. Los documentos `docs/AUDIT-2026-12-16.md` y `docs/ANALYSIS-WORKER.md` quedan como antecedentes operativos de apoyo; este archivo es el informe canónico completo.

**Restricciones respetadas durante todo el trabajo:**
- No se modificaron contraseñas: `ROLE_SESSION_PASSWORD` sigue siendo `123`.
- No se tocaron datos clínicos reales ni configuración de producción; la auditoría a producción fue pasiva (GET/HEAD).
- No se desplegó nada ni se hizo push; solo commit local.
- Se mantuvo Django como arquitectura principal; no se migró a Rust ni Next.js.
- Windows 7 físico no estaba disponible; se validó en Chromium 109.0.5414.46 (Playwright build v1041) y la aceptación en el PC real del médico queda documentada como pendiente y bloqueante.

---

## Índice

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Contexto y arquitectura](#2-contexto-y-arquitectura)
3. [Metodología y reproducibilidad](#3-metodología-y-reproducibilidad)
4. [Diagnóstico inicial](#4-diagnóstico-inicial)
5. [Soluciones implementadas](#5-soluciones-implementadas)
6. [Resultados de rendimiento comparativos](#6-resultados-de-rendimiento-comparativos)
7. [Cola OCR/PDF: diseño, concurrencia y economía](#7-cola-ocrpdf-diseño-concurrencia-y-economía)
8. [Permisos por rol y no regresión clínica](#8-permisos-por-rol-y-no-regresión-clínica)
9. [Seguridad: hallazgos corregidos y riesgos abiertos](#9-seguridad-hallazgos-corregidos-y-riesgos-abiertos)
10. [Evaluación de migración tecnológica (Django vs Next.js vs Rust)](#10-evaluación-de-migración-tecnológica-django-vs-nextjs-vs-rust)
11. [Deuda técnica remanente](#11-deuda-técnica-remanente)
12. [Validación final ejecutada](#12-validación-final-ejecutada)
13. [Inventario de archivos modificados y nuevos](#13-inventario-de-archivos-modificados-y-nuevos)
14. [Bloqueadores, riesgos y recomendación de despliegue](#14-bloqueadores-riesgos-y-recomendación-de-despliegue)
15. [Anexos operativos](#15-anexos-operativos)

---

## 1. Resumen ejecutivo

La aplicación no era lenta por el lenguaje ni por el ORM: era lenta por **CSS y
JavaScript inline repetidos en cada respuesta HTML**, un **layout de agenda que
se convertía en tarjetas gigantes en notebooks**, **fricción de DOM** (160 forms,
739 inputs y 788 listeners por fila en una agenda de 12 pacientes) y trabajo
**OCR/PDF pesado dentro del request**. El backend ya tenía optimizaciones
previas (consultas acotadas, polling pausable, `select_related`/`only`,
respuestas `private, no-store`).

En esta pasada se completó el plan de auditoría y se validó todo de forma
reproducible en Python 3.12:

| Área | Antes | Después | Variación |
|---|---:|---:|---:|
| Agenda Django (p50 caliente Python 3.12) | 35,30 ms | **22,96 ms** | **−35,0%** |
| Agenda p95 (Python 3.12) | 49,53 ms | **24,04 ms** | **−51,5%** |
| Respuesta HTML de agenda (sin comprimir) | 464.201 B | **188.054 B** | **−59,5%** |
| HTML de agenda transferido con gzip (navegador) | 465.745 B | **9.607 B** | **−97,9%** |
| Pico de memoria Python por request de agenda | 2.469,1 KiB | **1.113,0 KiB** | **−55,0%** |
| Consultas SQL de agenda en caliente | 9 | **9** | igual |
| Nodos DOM en agenda | 1.825 | **1.289** | −29,4% |
| Nodos con listeners / listeners totales | 347 / 788 | **6 / 42** | **−94,7%** listeners |
| Formularios / inputs en agenda | 160 / 739 | **160 / 211** | contrato de forms conservado |
| Prefetch al pasar por la agenda | 9 prefetches / 37,4 KB / 63 SQL | **5 prefetches / 17,0 KB / 40 SQL** | −44% prefetches; ya no prefetchea `/` ni acciones de fila |
| Subida web de escaneo (OCR) | `sync` 1.031 ms | **`queue` 36,7 ms** | **~28× menor** |
| Suite `clinic` en Python 3.12.13 | 213 tests | **216 tests OK en 146,946 s** | exit 0 |
| Sync clínico 3 sesiones (Chromium actual) | — | **OK completo, 0 errores, sin recargas** | propagación 1577 ms / 36697 ms OCR / 10,9–12,0 s resultado médico |
| Migraciones 0024/0025 en PostgreSQL 17 aislado | — | **OK + rollback/re-aplicación OK** | índice parcial verificado |
| Smoke Windows 7 runtime (Chromium 109.0.5414.46) | — | **OK, 0 errores de consola/red** | login/agenda/informe DOCX/PDF/upload/preview |
| Producción observada (auditoría pasiva) | — | `13e4926`, `/login/` público con `123`, sin CSP | **bloqueante de seguridad** |
| Bundle serverless estimado | — | vendors 36,93 MiB + site-packages 364,4 MiB | build Vercel real no ejecutado |
| Dependencias (`pip-audit`) | Django 6.0.5 con 29 avisos | **0 vulnerabilidades conocidas** (Django 6.0.11) | corregido |

**Recomendación:** **NO desplegar todavía a producción.** El change-set está
apto en código, el sync clínico de 3 puestos pasó completo, PostgreSQL 17 aislado
validó migraciones y rollback, y el runtime Chromium 109 pasó el smoke sin
errores. Quedan bloqueantes de despliegue: (1) aceptación física en Windows 7
del médico, entorno no disponible aquí; (2) login público de producción con
contraseña compartida `123` y sin CSP en el deploy observado `13e4926` (la
contraseña no se modificó por instrucción); (3) build real de Vercel/tamaño de
función no verificado (footprint estimado ~364 MiB de site-packages + ~37 MiB de
vendors); (4) comprobar en la base real que no existan trabajos activos
duplicados antes de aplicar `0025`. Defaults que deben mantenerse:
`CLINIC_ANALYSIS_MODE=sync`, `CLINIC_SPECULATION_RULES=false`,
`CLINIC_REALTIME_ENABLED=false`. No hay evidencia para migrar a Rust/Next.js.

---

## 2. Contexto y arquitectura

- **Stack activo:** Django 6.0.11 + Python 3.12 (CI/Render usan 3.12.11; la validación final se corrió en Python 3.12.13). El entorno local de QA original usó Python 3.14.3; toda la validación de compatibilidad de producción se repitió en 3.12.
- **Código:** `src/` con apps `clinic` y `config`; vistas en el paquete `src/clinic/views/` (dividido por dominio); plantillas en `templates/`; estáticos propios en `static/clinic/`; vendors self-hosted en `static/vendor/`.
- **Despliegue soportado:** función Python de Vercel vía `api/index.py` (con Supabase PostgreSQL/Storage) y web service en Render (`render.yaml`, `build-render.sh`, `predeploy migrate --noinput`, Gunicorn + WhiteNoise).
- **Frontend oficial:** plantillas Django + CSS/JS propios. `frontend-next/` queda **congelado** como maqueta histórica sin despliegue (decisión documentada en `frontend-next/README.md` y `MIGRATION_PLAN.md`).
- **OCR/PDF:** RapidOCR (`rapidocr-onnxruntime`) + pypdfium2 en servidor; OCR de cliente con Tesseract.js self-hosted en revisión médica; PDF.js y Supabase JS self-hosted.
- **Roles de puesto:** `secretaria` (`manage_agenda`), `medico` (`review_medically`), `espirometro` (usuario de puesto fijo con modo `espirometrista` y todos los permisos clínicos); `admin_qa` es superusuario/staff de QA.
- **Cola de análisis:** opcional (`CLINIC_ANALYSIS_MODE=sync|queue`), default `sync` para no cambiar el despliegue actual sin decisión explícita.

---

## 3. Metodología y reproducibilidad

### 3.1 Entornos y baseline

- **Baseline antiguo:** copia del árbol previo a los cambios en `$env:TEMP\espiro_old_baseline`, servida en el puerto 8110 (`DEBUG=True`, `--noreload`).
- **Árbol nuevo:** mismo worktree servido en 8111 con `CLINIC_SPECULATION_RULES=true` y en 8112 con `CLINIC_SPECULATION_RULES=false` para medir la capacidad opcional; el default final quedó en `false`.
- **Base sintética:** copia temporal con 6 días × 12 atenciones/día (75 pacientes, 75 encuentros, 3 informes generados). Usuario `benchmark`/`benchmark-pass` con `manage_agenda`, `review_medically`, `manage_clinic_recycle_bin`. No son datos reales ni forman parte del repositorio.
- **Base QA para permisos:** copia aislada de `$env:TEMP\espiro_preview` por cada usuario, con cuentas `secretaria`, `medico`, `espirometro`, `admin_qa` (todas con contraseña `123`, sin cambios).
- **Python de validación:** venv temporal con Python 3.12.13, Django 6.0.11, pypdfium2 5.8.0, rapidocr-onnxruntime 1.2.3, onnxruntime 1.32.0, Pillow 13.0.0, numpy y opencv.

### 3.2 Pruebas y artefactos

| Prueba | Herramienta / archivo | Artefacto |
|---|---|---|
| Benchmark Python por endpoint | `django.test.Client`, 5 requests calientes, `tracemalloc` | `$env:TEMP\espiro_bench_old.json`, `espiro_bench_new.json` |
| Benchmark navegador (frío/caliente/páginas) | Chromium/CDP, medianas de 3 frías/5 calientes, `PerformanceNavigationTiming`, LCP, DOM | `$env:TEMP\espiro_measure_{old,new,off}.json` |
| Listeners/DOM | CDP `getEventListeners` + inspección DOM | `$env:TEMP\espiro_interactions.json`, `$env:TEMP\opencode\metrics_summary.txt` |
| Prefetch / Speculation Rules | hover secuencial sobre 22 links, click directo vs hover+click | `$env:TEMP\espiro_prefetch_{old,new,new_nav,off}.json` |
| Interacciones funcionales agenda/secretaría/polling | scripts CDP (`espiro_extra_interactions.py`, etc.) | `$env:TEMP\espiro_interactions.json`, `espiro_extra_interactions.json` |
| Cola OCR/PDF | copia temporal de base preview + PDFs sintéticos (texto 894 B / escaneo 1000×700 px 34 KB) | `$env:TEMP\espiro_analysis_bench.json` |
| Permisos por rol | 43 recursos × 5 identidades sobre copias aisladas | `$env:TEMP\espiro_role_{anonymous,secretaria,medico,espirometro,admin_qa}.json` |
| Suite Django | `manage.py test clinic` en Python 3.12.13 | `$env:TEMP\espiro_final_suite_312.log` |
| Migración 0024/0025 + rollback SQLite | copia de base preview con `manage.py migrate --noinput` / `migrate clinic 0023` | `$env:TEMP\espiro_migrate_0025.log` |
| Migración 0024/0025 + rollback PostgreSQL 17 aislado | contenedor `espiro-migrate-pg-20261216` (`public.ecr.aws/supabase/postgres:17.11.0.004`, puerto 55432, SSL disable), `migrate`, `clinic 0023`, re-migración, `check`, `makemigrations --check`, 15 tests | `$env:TEMP\espiro_pg_*.log` |
| Sync clínico 3 sesiones (secretaría/espirometrista/médico) | script reproducible `scripts/verify_multisession_sync.cjs` sobre preview local con Chromium actual | `$env:TEMP\espiro_multisession_sync.json` |
| Benchmark de polling | `scripts/benchmark_polling.mjs` (Lifecycle, Stable queue, Continuous mode, Visible idle, Agenda live, Offline recovery) | `$env:TEMP\espiro_bench_polling_final.log` |
| Smoke Windows 7 (runtime) | Playwright 1.29.2 + Chromium 109.0.5414.46 contra preview 8010: login, agenda, informe DOCX, diálogo, PDF preview, upload con payload OCR | `$env:TEMP\espiro_win7_chromium109_smoke.json`, script `$env:TEMP\opencode\espiro_win7_smoke.cjs` |
| Auditoría pasiva de producción | GET/HEAD a `https://espirometrias-data-center.vercel.app` (sin credenciales ni mutaciones) | `$env:TEMP\espiro_prod_audit.json` |
| Bundle / tamaño | cómputo local de `static/vendor`, `static/clinic`, `src` y `site-packages` del venv 3.12 | medición local (sección 6.6) |

### 3.3 Limitaciones de las mediciones

- Todas las cifras son locales: SQLite, `runserver`, sin latencia de red ni Postgres/Supabase reales (salvo la validación aislada de migraciones en PostgreSQL 17, que no usó datos reales). Sirven para comparar antes/después y detectar regresiones, no como promesa de valores absolutos en producción.
- Los PDFs sintéticos son de 1 página; un escaneo real de mayor resolución puede costar más por página.
- El contador de CPU de Windows tiene granularidad de 15,6 ms: diferencias sub-milisegundo en endpoints chicos son ruido.
- En la primera carga fría del navegador, el nuevo esquema descarga además CSS/JS propios (~311 KB) que quedan cacheados; en producción WhiteNoise los sirve comprimidos.
- **Windows 7:** no hubo acceso a un equipo físico con Windows 7 ni constancia histórica de la versión exacta del navegador del médico. La prueba se hizo con Chromium 109.0.5414.46 (Playwright build v1041) en el host de desarrollo; un snapshot `Win_x64/1095492` descargado resultó ser Chromium 111.0.5555.0 y se descartó como referencia 109. La aceptación final en el PC del médico sigue pendiente y es bloqueante.
- **Vercel:** no hay Vercel CLI ni token en el entorno; el build real no se ejecutó. El tamaño del bundle es una estimación local que debe confirmarse en un preview real.
- **Producción:** la auditoría fue pasiva y sin sesión; no valida flujos autenticados ni el código nuevo (el deploy observado `13e4926` es anterior a este change-set).

---

## 4. Diagnóstico inicial

Hallazgos que motivaron el cambio:

1. **HTML repetido:** ~39 KB de CSS inline en `base.html`, ~79 KB de CSS inline en `dashboard.html` y ~110 KB de JS inline del dashboard en **cada respuesta** de agenda (~452–465 KB de HTML por request).
2. **Layout de agenda:** las filas se convertían en tarjetas apiladas gigantes ya desde 1600 px, con mal aprovechamiento horizontal en notebooks.
3. **Fricción de DOM:** 160 `<form>`, ~739 inputs y **788 listeners** en 347 nodos para 12 filas; CSRF/acción/IDs ocultos repetidos por campo.
4. **Red sin aprovechamiento:** navegación entre secciones con recarga completa sin prefetch/transición.
5. **Prefetch demasiado amplio (detectado en la pasada final):** las Speculation Rules y el fallback inicial prefetcheaban todos los links same-origin, incluidas acciones de fila y la propia página actual: hasta 9 prefetches / 37 KB / 63 SQL por un hover amplio.
6. **Seguridad:** `style` inline y handlers inline, sin CSP estricta por nonce, sin rate limiting de login, sin `private, no-store` en HTML/JSON, vendors cargados desde CDNs, riesgo de caída silenciosa a SQLite/`/tmp` en producción, ZIP bombs en DOCX/ODT, APIs de lectura sin permiso clínico.
7. **OCR/PDF en el request:** en modo `sync` una subida con escaneo podía costar ~1 s o más de CPU/OCR dentro del request web, con riesgo de timeout en serverless; no existía cola durable.
8. **Deuda de mantenimiento:** `src/clinic/views.py` era un monolito de ~6.691 líneas; dependencias sin lockfile con hashes ni CI; Django 6.0.5 con 29 avisos de `pip-audit`.
9. **Riesgo de seguridad conocido no tocado por instrucción:** contraseña compartida `123` para los 3 puestos, sin MFA.

---

## 5. Soluciones implementadas

### 5.1 Entrega de assets, CSP y cache-busting

- CSS y JS inline extraídos a `static/clinic/` (15 hojas CSS y 11 archivos JS en `static/clinic/js/`, más `clinic-polling.js` y `clinic-realtime.js`) con cache-busting `?v={{ clinic_client_version }}`. En producción `CLINIC_CLIENT_VERSION` toma `VERCEL_GIT_COMMIT_SHA`.
- La configuración del dashboard pasó de un `<script>` inline a atributos `data-*` en `#dashboard-config`.
- Único bloque inline restante: `<script type="speculationrules" nonce="{{ request.csp_nonce }}">`, condicional y acotado; con el default `CLINIC_SPECULATION_RULES=false` **no se emite** y queda `data-speculation-rules="off"` (ver 5.4).
- **GZipMiddleware** agregado antes de WhiteNoise.
- **Todos los vendors self-hosted:** pdf.js + worker (`static/vendor/pdfjs/`), Supabase JS (`static/vendor/supabase/`), Tesseract.js 5.1.1 + worker + core WASM LSTM/SIMD + tessdata `spa`/`eng` (`static/vendor/tesseract/`). CSP ya no permite CDNs (`cdn.jsdelivr.net`, `tessdata.projectnaptha.com`).
- Verificación local de OCR en Chromium: Tesseract local reconoció `HOLA 123` en ~241 ms (medición previa ~495 ms) sin requests externos ni errores de consola.
- View Transitions CSS (`@view-transition { navigation: auto; }`, 180 ms) con desactivación por `prefers-reduced-motion`.

### 5.2 Layout y UX

- **Agenda escritorio (≥901 px):** grilla de tarjetas por fila (`tr[data-encounter-row]`), dos líneas (identidad/agenda arriba, datos clínicos abajo), acciones y hora abarcando ambas filas, encabezado de tabla oculto con etiquetas por celda (`data-label`), plantillas de columnas por rol (espirometrista sin estado, secretaria en una línea, médico); `.is-collapsed` se ignora en escritorio.
- **Agenda móvil (≤900 px):** tarjetas con resumen plegable, celdas no resumen ocultas al colapsar (excepto secretaría), grillas dedicadas por rol, etiquetas y controles legibles sin desbordes.
- **Resto de vistas:** login en dos columnas; paciente, historia, calendario, estadística, papelera, revisión médica y listados con espaciado/tipografía consistentes; tarjetas móviles compactas; selector de archivo sin cortes; panel de revisión médica con PDF y sidebar balanceados y apilado en móvil; fechas vacías del calendario simplificadas ("Libre" / "Sin pacientes"); navegación superior que envuelve en móvil.
- **Barra superior:** de 106 px a 48 px en escritorio.
- **Accesibilidad/UX:** `:focus-visible`, `prefers-reduced-motion`, `font-variant-numeric: tabular-nums`, tipografía del sistema, formularios con `color-scheme: light`, controles táctiles cómodos.
- **Migración de estilos inline:** 111 atributos `style="..."` reemplazados por clases utilitarias en `base.css`; barras de estadística usan `data-width` y CSSOM (`espiroApplyDataWidths`); toggles con atributo `hidden` y `[hidden] { display: none !important; }`; cero handlers inline (`onclick`/`onchange`/`onsubmit`/`onload`).
- Alturas móviles medidas en la ronda previa (390 px): pacientes 8.413 → 4.131 px; calendario 10.785 → 5.587 px.

### 5.3 DOM CSP-safe y delegación de eventos

- Los inputs ocultos `action`/`encounter_id`/`field_name`/`vitals_group` y el `{% csrf_token %}` repetido por fila se movieron a atributos `data-inline-*` y a un `meta[name="csrf-token"]` compartido con header `X-CSRFToken`; helpers en `base.js` (`espiroGetCsrfToken`, `espiroBuildInlineFormData`) arman el FormData.
- Post-campos y avisos usan `hidden`; confirmaciones, auto-submit, impresión y `data-confirm` se delegan en `base.js`.
- **Resultado en agenda (12 filas):** forms 160 → 160 (contrato conservado), inputs 739 → **211**, nodos 1.825 → **1.289**, listeners **788 → 42**, nodos con listeners **347 → 6** (31 en `document`, 5 en `window`, 2 zona DrApp, 2 en `#id_screenshot`, 1 en `#id_study_type`, 1 en un `form`).
- Los listeners delegados cubren: cambios inline (select, texto, hora, nombre, médico), blur/Enter, autosugerencia de médico, signos vitales por lote, colapso de fila, asistencia, generación de informes, borrado con confirmación, inicio de broncodilatador y polling.
- **Regresión detectada y corregida:** durante la validación CDP con delegación, el resumen plegable móvil no reflejaba el valor tipeado; se corrigió `getFieldValue()` en `dashboard-2.js` y se revalidó (cobertura, hora, nombre y signos vitales actualizan el resumen; DNI formateado con puntos).

**Interacciones CDP verificadas en el servidor nuevo (8111), con 0 errores de consola:**

| Flujo | Verificación |
|---|---|
| Resultado en mayúsculas + blur y DNI + Enter | Submit inline y actualización correcta |
| Sugerencia de médico + click | Sugerencia aplicada; valor oculto correcto |
| Selector de estudio con confirmación | POST y post-hidden correctos |
| Signos vitales por lote (`so2=97&fc=70&action=save_vitals_group`) | 1 solo POST, botón `Guardado` → `Guardar`, asistencia `No llego` → `Atendido`, resumen actualizado |
| Alta rápida (`PRUEBA QA TERCERA`, DNI `41112233`) | Fila 75 creada; sugerencia `Dra. Benchmark` (`hiddenValue=2`) |
| Cobertura inline (`coverage_type=...`) | 1 POST `action=inline_update&field_name=coverage_type`; resumen actualizado |
| Hora inline `16:45` | 1 POST; resumen actualizado a `16:45` |
| Nombre inline `prueba qa editada` | 1 POST; UI normalizada `PRUEBA QA EDITADA`; resumen y chip DNI `41.112.233` actualizados |
| Broncodilatador | 1 POST `action=start_bronchodilator_timer`; form `is-active`; etiqueta `0 min` |
| Borrado delegado | 1 POST `action=delete_encounter`; confirmación `"¿Eliminar este paciente agendado?"`; filas 13 → 12 |
| Colapso de fila / generación de informe | Verificados sin errores |
| Modo secretaría | `workMode="secretaria"`, `hasMedicalButton=true`, `hasVitals=false`; control médico 1 POST por toggle y texto `+ Marcar control hoy` ↔ `Control hoy marcado` |
| Polling de agenda | `GET /agenda/estado/` 200, `clientVersion="bench-new"` |

### 5.4 Navegación rápida: Speculation Rules y prefetch acotado

- **Decisión final:** prefetch especulativo **apagado por defecto** (`CLINIC_SPECULATION_RULES=false` en `src/config/settings.py`, `.env.example` y `context_processors.py`). Evita solicitudes anticipadas clínicamente innecesarias y reduce ruido de red en puestos compartidos; se conserva la capacidad de activarlo por variable si se mide beneficio real.
- **`templates/base.html`:** Speculation Rules (`prefetch`, `eagerness: "moderate"`) solo para usuarios autenticados y con `selector_matches: ".topbar .nav a"`, excluyendo en el `where` `.current`, `[data-no-prefetch]`, `[download]`, `[target=_blank]`, `/logout*`, `/login*`, `/admin*` y `/healthz*`. El bloque se emite solo si `CLINIC_SPECULATION_RULES` está activo (default `false`); con el default no se emite y `<html data-speculation-rules="off">` lo refleja.
- **`static/clinic/js/base.js`:** fallback por `pointerover`/`focusin` (cancelación, deduplicación, respeto a `saveData`/2G) restringido al mismo alcance: links visibles de `.topbar .nav`; excluye URL actual, `.current`, orígenes externos, auth/admin/healthz, descargas, `[data-no-prefetch]` y se apaga si el flag está en `false`. Con default `false` el fallback tampoco registra prefetches.
- **`.env.example`:** `CLINIC_SPECULATION_RULES=false` documentado; poner `true` activa reglas y fallback sin desplegar código.
- **Medición (hover secuencial sobre 22 links de la agenda), conservada como referencia de la capacidad opcional:**

| Escenario | Prefetches | Costo total aproximado | Click hover+click vs directo |
|---|---:|---|---|
| Viejo (8110) | 0 | — | 61,4 ms vs 73,0 ms |
| Nuevo amplio (antes de acotar) | 9 (incluía `/` y acciones de fila) | ~155 ms; ~109 ms CPU; **63 SQL; 37.446 B** | 59,9 ms vs 65,4 ms |
| Nuevo acotado (final) | **5** | ~103,6 ms; ~125 ms CPU (granularidad); **40 SQL; 17.028 B** | **53,2–57,8 ms vs 56,4–64,7 ms** |
| Nuevo OFF (flag=false) | 0 | — | 67,0 ms vs 63,4 ms |

Detalle de los 5 prefetches útiles del escenario acotado: `/calendario/`
(23,6 ms / 5 SQL / 4.964 B), `/estadistica/` (40,5 ms / 11 SQL / 4.038 B),
`/pacientes/` (14,8 ms / 7 SQL / 3.806 B), `/papelera/` (8,5 ms / 11 SQL /
2.002 B), `/revision-medica/` (16,1 ms / 6 SQL / 2.218 B). Los 8 enlaces
excluidos (`target=_blank` de impresión y `/archivos/*/abrir/`) se verificaron
como no prefetcheados. Con el default actual `false` no se emite Speculation
Rules ni fallback y el costo es cero; la tabla queda como medición de la
capacidad opcional.

### 5.5 Polling, inactividad, visibilidad y estado

Revisión de `static/clinic-polling.js`, `static/clinic-realtime.js`,
`static/clinic/js/dashboard-3.js` y `static/clinic/js/doctor_review_detail-1.js` /
`doctor_review_detail-2.js`:

- **Agenda (`/` y vistas con agenda):** `EspiroPolling` consulta `/agenda/estado/` cada **15 s de forma continua mientras la pestaña está visible** (se eliminó `idleAfter` de agenda: no se pausa por inactividad). Envía `clientVersion`, no solapa requests, aplica backoff ante fallos, pausa con `visibilitychange` cuando la pestaña queda oculta y al volver a visible hace un **GET inmediato** y reanuda la cadencia. `EspiroRealtime` sigue apagado por defecto (`CLINIC_REALTIME_ENABLED=false`). Ante `version-mismatch` se detiene el polling y se muestra aviso de actualización (`#clinic-version-update` en `base.js`).
- **Revisión médica (`/revision-medica/<pk>/`):**
  - La cola viva del día se muestra en el detalle (`data-review-queue`, endpoint `/revision-medica/<pk>/cola/`, `doctor_review_queue_state`), con botón «Actualizar cola» y checkbox **«Mantener cola en vivo»** (`[data-review-queue-continuous]`), **desmarcado por defecto**.
  - Con el checkbox marcado: GET inmediato al marcarlo y luego refresco cada **60 s** mientras la pestaña esté visible.
  - Sin marcar: se conserva `idleAfter: 300000` ms (5 min) y el refresco programado de 60 s heredado; se pausa tras inactividad y siempre con pestaña oculta.
  - La lista `/revision-medica/` es server-rendered y no hace polling; la cola en vivo está solo en el detalle.
  - El polling de estado del trabajo de análisis (`queued`/`processing`) se mantiene cada 4 s, máximo 45 intentos, pausado con pestaña oculta y detenido si el trabajo terminó.
- **Actualizaci?n solo si cambia el estado:** `applyAgendaRows` compara el payload de cada fila con el ?ltimo aplicado (`row._lastPayload`) y solo llama a `updateRow` en filas cuyo payload cambi?; las filas sin cambios no se reescriben en el DOM. Verificaci?n en Chromium actual con preview local: en un poll sin cambios hubo **0 mutaciones** en filas (`[data-encounter-row]`); al inyectar un cambio de estado en la respuesta, la fila se actualiz? (4 mutaciones y `data-status-text="Cambio QA"`). El request de polling a `/agenda/estado/` sigue ocurriendo cada 15 s mientras est? visible; lo que se evita es el re-render innecesario.
- **Benchmark reproducible de polling** (`scripts/benchmark_polling.mjs`, log `$env:TEMP\espiro_bench_polling_final.log`): `Lifecycle OK`, `Stable queue OK`, `Continuous mode OK`, `Visible idle OK`, `Agenda live OK`, `Offline recovery OK`.
- **Prueba funcional de 3 sesiones simultáneas** (`scripts/verify_multisession_sync.cjs`, JSON `$env:TEMP\espiro_multisession_sync.json`): **PASÓ COMPLETO** (`ok: true`, `pageErrors: []`), con Chromium actual contra preview local y datos sintéticos. Resultados:
  - Cola médico: checkbox desmarcado por defecto; al marcarlo hace GET inmediato y refresca sin reload; endpoint `/revision-medica/11/cola/`.
  - Asistencia secretaría→espirometrista: round-trip secretaría 317 ms, propagación espirometrista 1577 ms, actualización in-place sin reload.
  - Cobertura espirometrista→secretaría: 7 ms en origen, propagación 14.366 ms (polling 15 s), sin reload.
  - Alta rápida: encounter 73 creada; secretaría ve la fila en 695 ms, propagación 102 ms; espirometrista recarga automáticamente al cambiar IDs de filas (comportamiento esperado) y la fila aparece.
  - PDF espirometrista→cola médico: payload `browser-pdf-text` de 598 B, upload 6614 ms, detectado en cola sin reload a los 36.697 ms (polling 60 s), estado `Datos detectados`.
  - Resultado médico (`N`)→agendas: estado `Cargada` → `Revisada por medico` en espirometrista 10.955 ms y secretaría 11.997 ms, sin reload.
  - Pestaña oculta 17 s: **0 requests**; al volver a visible: GET inmediato en 2 ms.
  - Cadencia observada: secretaría 8 GET `/agenda/estado/` con gaps ~15 s (mínimo 3,2 s por recarga de alta); espirometrista 6 gaps ~15 s (mínimo 3,4 s); médico 2 GET de cola con gap 60.014 ms.
- **Consultas de estado:** las respuestas de estado mantienen `private, no-store`; sin cambios de seguridad regresivos.

### 5.6 Seguridad implementada

1. **Rate limiting de login:** `RoleLoginView` cuenta fallos por IP+usuario en caché (ventana 300 s, límite 8); al superarlo responde `429` con `Retry-After` sin autenticar; login exitoso limpia contador. Soporte de caché compartida Redis/Upstash (`REDIS_URL`/`UPSTASH_REDIS_URL`, backend `RedisCache`), con `LocMemCache` como fallback local.
2. **Permisos clínicos en vistas/APIs de lectura:** `require_any_clinic_permission` agregado a `dashboard_rows_state`, `calendar_month_api`, `agenda_today_api`, `patient_list`, `patient_search_api`, `patient_detail_api`, `patient_detail`, `encounter_detail`, `encounter_print_view` y `daily_print_view`. Los puestos siguen funcionando: secretaría `manage_agenda`, médico `review_medically`, espirometrista todos los permisos clínicos.
3. **Cabeceras de seguridad (`src/clinic/middleware.py`):**
   - `Content-Security-Policy` con nonce aleatorio por request: `default-src 'self'`, `script-src 'self' 'nonce-...' 'wasm-unsafe-eval'`, `style-src 'self'` (sin `'unsafe-inline'`), `img-src 'self' data: blob:`, `font-src 'self' data:`, `worker-src 'self' blob:`, `frame-src 'self' blob:`, `connect-src 'self' data:` (+ host Supabase configurado), `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'none'`. Sin CDNs.
   - `Permissions-Policy` (cámara/micrófono/geolocalización/pago/USB deshabilitados).
   - `Cross-Origin-Opener-Policy: same-origin` y `Cross-Origin-Resource-Policy: same-origin`. No se activa COEP (evita romper recursos embebidos del storage Supabase/blob; el riesgo queda acotado con vendors self-hosted y CORP).
   - `Cache-Control: private, no-store` en respuestas `text/html` y `application/json` autenticadas (páginas clínicas y APIs), manteniendo `private, no-store` en endpoints de estado. El prefetch y las view transitions siguen funcionando (verificado en Chromium).
   - Ya existían `XFrameOptionsMiddleware DENY`, `nosniff`, `Referrer-Policy same-origin`, HSTS en producción.
4. **Cookies:** `SESSION_COOKIE_SAMESITE="Lax"`, `CSRF_COOKIE_SAMESITE="Lax"`, `SESSION_COOKIE_HTTPONLY=True`; `SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE` siguen `IS_PRODUCTION`.
5. **Output escaping:** revisado sin `|safe`, `mark_safe`, `autoescape off` ni `csrf_exempt` en vistas/plantillas clínicas; CSRF por `{% csrf_token %}` y `meta[name="csrf-token"]`.
6. **Uploads clínicos (`forms.validate_clinical_upload`):** límite 15 MB, magic bytes PDF, verificación real de imagen con Pillow y límite de píxeles (anti decompression bomb), validación de estructura DOCX/ODT y firma DOC. **Protección ZIP bomb** en DOCX/ODT: rechaza entradas cifradas, >2.000 entradas, descompresión total >50 MB, ratio >200:1 y rutas absolutas o `..`.
7. **Guardas fail-fast en producción:** `REQUIRE_DATABASE` activo por defecto en producción lanza `ImproperlyConfigured` si falta configuración PostgreSQL/Supabase completa (no cae en silencio a SQLite). Si se pide Supabase Storage (`USE_SUPABASE_STORAGE` o `REQUIRE_SUPABASE_STORAGE`, activo por defecto en Vercel) y faltan URL/clave/bucket o el storage está deshabilitado, falla al arrancar en vez de escribir en `/tmp`.
8. **Cadena de suministro:** `requirements.txt` con pins exactos (`django==6.0.11`, `PyJWT[crypto]==2.15.1`, `redis==6.4.0`, `gunicorn==23.0.0`), `requirements.lock` universal con hashes SHA-256 (Python 3.12, markers por plataforma; verificado con `pip install --dry-run --ignore-installed --require-hashes` para CPython 3.12/Linux x86_64: 30 paquetes), `build-render.sh` con `--require-hashes` y CI `.github/workflows/ci.yml` con instalación verificada, `pip-audit`, checks de Django, drift de migraciones y suite completa. `pip-audit` sin vulnerabilidades conocidas tras actualizar Django 6.0.5 → 6.0.11.
9. **Papelera clínica:** retención configurable `RECYCLE_BIN_RETENTION_DAYS` (default 30) usada por API, vista y purga; `AUTO_PURGE_RECYCLE_BIN=False` por defecto; UI refleja política real; comando `purge_recycle_bin [--force]`; solo quien tenga `purge_clinical_data` (espirometrista/superuser) puede purgar definitivamente desde la API; secretaria puede restaurar pero no purgar.
10. **Contraseñas (no modificadas intencionalmente):** `ROLE_SESSION_PASSWORD = "123"` fijo en settings; `RoleLoginView` solo provisiona cuentas de puesto si no existen y no resincroniza ni pisa claves existentes. Queda documentado como riesgo abierto prioritario.

### 5.7 Backend, vistas y orden determinista

- `src/clinic/views.py` (6.691 líneas) dividido en el paquete `src/clinic/views/`: `common.py`, `drapp.py`, `statistics.py`, `agenda.py`, `patients.py`, `review.py`, `encounters.py` e `__init__.py` con reexportaciones; URLs, nombres de vistas y patch targets de tests conservados.
- Corrección de orden determinista del último informe por encuentro (`views/agenda.py`, `views/common.py`) verificada por la suite completa.
- `views/common.py`: separación de `extract_attachment_analysis` y `apply_detected_attachment_analysis` para reutilizar extracción dentro del request (`sync`) o en worker (`queue`).
- `context_processors.py`: expone `clinic_speculation_rules_enabled`.

### 5.8 Cola OCR/PDF (resumen; detalle completo en la sección 7)

- Modelo `AttachmentAnalysisJob` + migraciones `0024_attachment_analysis_queue` y `0025_attachment_analysis_active_unique`; estados de adjunto `queued`/`processing`.
- `analysis_queue.py`: encolado idempotente con captura de `IntegrityError`, reclamo con `select_for_update(skip_locked=True)`, backoff de reintentos 30→300 s, vencimiento atómico de trabajos colgados, guardas de propiedad/idempotencia (`worker_id`+`attempts`), extracción fuera de transacción y aplicación verificada; emite `EncounterEvent` de trazabilidad.
- Vistas de revisión: en modo `queue` subida/preview/reintento encolan y devuelven `analysis_queued`; `get_result_file_status` entiende `queued`/`processing`; en `sync` el comportamiento previo no cambia.
- Comando `process_analysis_jobs` (`--limit`, `--loop`, `--sleep`, `--worker-id`); 10 tests en `src/clinic/test_analysis_queue.py`.
- UI de revisión médica: `doctor_review_detail-2.js` muestra estado encolado y hace polling cada 4 s (máx. 45 intentos, pausa con pestaña oculta).

### 5.9 Permisos de calendario y regresiones

- `calendar_view` y `calendar_month_api` exigen `clinic.manage_agenda`: secretaría y espirometrista acceden (200), **médico recibe 403**, anónimo redirige a login.
- El ítem «Calendario» de la barra superior se oculta según el modo/permiso; en modo médico no queda visible.
- Tests de regresión agregados en `src/clinic/tests.py` (vista y API de calendario por rol; ocultamiento de ítem), ejecutados dentro de la suite completa (216 tests OK).
- El resto de la matriz de permisos (papelera, acciones clínicas, revisión médica) se mantiene según la sección 8.

### 5.10 Compatibilidad con Windows 7 y navegadores legacy

Objetivo: que el puesto del médico en Windows 7 (Chromium/Chrome 109, último soporte oficial para Windows 7) pueda iniciar sesión, operar agenda/revisión, leer PDFs y descargar informes. No había constancia histórica de la versión exacta del navegador del médico ni acceso a un Windows 7 físico.

**Endurecimiento aplicado:**
- **PDF.js 4.4.168 y Tesseract.js 5:** polyfill de `Promise.withResolvers` en `static/vendor/pdfjs/pdf.min.mjs`, `static/vendor/pdfjs/pdf.worker.min.mjs` y `static/clinic/js/base.js` (el runtime moderno de PDF.js/Tesseract lo requiere y Chrome 109 no lo trae).
- **CSP:** `worker-src 'self' blob:` y `'wasm-unsafe-eval'` para permitir worker de PDF.js/OCR y WASM de Tesseract self-hosted sin CDNs.
- **`static/clinic/js/login-1.js`:** reescrito en ES5 para el formulario de ingreso.
- **`static/clinic/js/base.js`:** shims defensivos y fallback de diálogo (`<dialog>` sin `showModal()` usa apertura/cierre por atributo).
- **`static/clinic/js/doctor_review_detail-1.js` / `-2.js`:** fallback de vista previa por XHR sin PDF.js cuando el navegador no puede ejecutar el visor ESM/worker.
- **Bug real corregido:** el reenvío de submit con `requestSubmit()` dentro del mismo evento `submit` era no-op en Chromium cuando el payload ya estaba cacheado; el segundo submit se difiere con `setTimeout(..., 0)`. Esto afectaba «Guardar resultado» en revisión médica.
- **Auditoría estática:** sin `?.`, `??`, `Object.hasOwn`, `findLast`, `structuredClone`, `:has()` ni `@container` en CSS/JS propios; `async`, arrow functions, `let`/`const`, spread, `gap` flex, `inset`, `clamp()`, `backdrop-filter` y propiedades lógicas están soportados por Chrome 109; `@view-transition` es mejora progresiva ignorada; `replaceChildren` (86+), `requestSubmit` (76+) y `dialog.showModal` (37+) con fallback están cubiertos.
- **Nota de versión:** un snapshot marcado como `Win_x64/1095492` resultó ser Chromium `111.0.5555.0` (no 109) y se descartó; la prueba válida se hizo con Playwright 1.29.2, que descarga **Chromium 109.0.5414.46 (build v1041)**.

**Smoke funcional en Chromium 109.0.5414.46** (preview local 8010, datos sintéticos; JSON `$env:TEMP\espiro_win7_chromium109_smoke.json`): **OK**, 0 `pageerror`, 0 errores de consola, 0 respuestas HTTP ≥400.
- Login: página con CSS aplicado (1 hoja), botón de rol y preset `secretaria`, ingreso correcto.
- Agenda secretaría: 13 filas, `EspiroPolling` presente, `Promise.withResolvers` disponible, `data-speculation-rules="off"` y sin `<script type="speculationrules">`, «Calendario» oculto en modo secretaría, polling `GET /agenda/estado/` 200 con 13 filas, aviso de versión nueva con botón «Actualizar», diálogo de sesión abre/cierra.
- Agenda espirometrista: resumen y signos vitales presentes; generación de informe por POST 200 (`Se generaron 2 informe(s) correctamente.`), enlace «Abrir completo» `/archivos/2/abrir/` descargado 200, DOCX de 38.530 B con `Content-Disposition` correcto; navegación a `/pacientes/` con 20 filas.
- Revisión médica: `/revision-medica/73/` cargó vista previa 200 y página PNG de `/media/previews/.../page-1.png`; `/revision-medica/11/` procesó el PDF con Tesseract/OCR local (payload `browser-pdf-text` de 598 B, estado «Analisis automatico listo para guardar.»), guardó y mostró «Resultado médico guardado» con enlace de archivo y vista previa.
- **Limitación:** esta prueba valida el runtime Chromium 109 en Windows moderno, no Windows 7 físico ni el navegador exacto del médico. La aceptación en el PC real (login, agenda, revisión, PDF, descarga, actualización automática) queda **pendiente y bloqueante** hasta que el médico/cliente la ejecute.

### 5.11 Migraciones en PostgreSQL y rollback

- Se levantó un PostgreSQL aislado (`public.ecr.aws/supabase/postgres:17.11.0.004`, contenedor `espiro-migrate-pg-20261216`, `127.0.0.1:55432`, base `espirotest`, `DB_SSLMODE=disable`, sin datos reales) y se ejecutó:
  - `manage.py migrate --noinput` completo: OK (incluye `0024_attachment_analysis_queue` y `0025_attachment_analysis_active_unique`).
  - `manage.py migrate clinic 0023`: desaplicó `0025` y `0024` y eliminó la tabla de trabajos.
  - Re-aplicación de `0024`/`0025`: OK; índice único parcial `clinic_attj_active_uniq` verificado.
  - `manage.py check` y `makemigrations --check --dry-run`: OK/sin cambios; 15 tests contra PostgreSQL: OK.
- **Bug PostgreSQL corregido:** `Attachment.objects.select_for_update(of=("self",))` en `src/clinic/analysis_queue.py` evita `NotSupportedError` con outer join nullable al bloquear el adjunto.
- Persisten las capturas de la sección 7.2: antes de aplicar `0025` en la base real hay que comprobar que no existan trabajos activos duplicados del mismo adjunto.

---

## 6. Resultados de rendimiento comparativos

### 6.1 Benchmark Python 3.12.13 (5 requests calientes por endpoint)

| Endpoint | Métrica | Viejo | Nuevo | Variación |
|---|---|---:|---:|---:|
| `/` (agenda) | p50 | 35,30 ms | **22,96 ms** | **−35,0%** |
| | p95 | 49,53 ms | **24,04 ms** | **−51,5%** |
| | CPU p50 | 31,25 ms | **15,63 ms** | −50,0% |
| | SQL | 9 | 9 | igual |
| | bytes respuesta | 464.201 | **188.054** | **−59,5%** |
| | pico Python | 2.469,1 KiB | **1.113,0 KiB** | **−55,0%** |
| `/pacientes/` | p50 | 8,80 ms | 9,43 ms | +7,1% (ruido de ms) |
| | p95 | 9,10 ms | 9,67 ms | +0,57 ms |
| | CPU p50 | 15,63 ms | 15,63 ms | igual |
| | SQL | 7 | 7 | igual |
| | bytes | 111.410 | **60.951** | −45,3% |
| | pico Python | 406,9 KiB | **260,2 KiB** | −36,1% |
| Detalle de atención | p50 | 5,17 ms | 5,90 ms | +0,73 ms (CPU p50 0 ms) |
| | p95 | 5,38 ms | 7,34 ms | +1,96 ms |
| | SQL | 8 | 8 | igual |
| | bytes | 48.666 | **7.834** | **−83,9%** |
| | pico Python | 177,6 KiB | **60,8 KiB** | −65,8% |
| Búsqueda pacientes | p50 | 4,85 ms | 5,26 ms | +0,41 ms |
| | p95 / SQL / bytes | 6,03 ms / 6 / 377 | 5,41 ms / 6 / 377 | sin cambio material |
| Búsqueda estudios | p50 | 6,21 ms | 6,92 ms | +0,72 ms |
| | p95 / SQL / bytes | 6,27 ms / 6 / 5.251 | 7,30 ms / 6 / 5.251 | sin cambio material |
| Generación de informe | p50 | 37,24 ms | 36,45 ms | −2,1% |
| | p95 / SQL / bytes | 49,38 ms / 12 / 80 | 40,25 ms / 12 / 80 | p95 −18,5% |
| PDF texto espirometría | p50 | 11,83 ms | 10,92 ms | −7,7% |
| | p95 / SQL | 18,21 ms / 19 | 13,43 ms / 19 | p95 −26,3% |

**Interpretación:** la mejora principal está en agenda y páginas con mucho HTML/JS inline; los endpoints chicos no empeoran de forma significativa (diferencias sub-milisegundo dentro del ruido). Las consultas SQL no aumentaron. El pico de memoria de agenda baja a menos de la mitad gracias a no renderizar cientos de inputs/CSRF repetidos.

### 6.2 Benchmark navegador (Chromium/CDP, medianas)

#### Agenda (`/`)

| Corrida | Métrica | Viejo (8110) | Nuevo ON (8111) | Nuevo OFF (8112) |
|---|---|---:|---:|---:|
| Fría (3) | TTFB | 34,4 ms | 35,0 ms | 41,3 ms |
| | DCL | 82,2 ms | **73,4 ms** | 100,8 ms |
| | load | 95,7 ms | 106,1 ms | 116,1 ms |
| | LCP | 100 ms | 144 ms | 124 ms |
| | HTML transferido | 465.745 B | **9.607 B** | 9.444 B |
| | recursos / requests | 2 / 4 | 8 / 10 | 8 / 10 |
| | transferencia total | 482.912 B | 320.634 B | 320.492 B |
| | servidor (ms / SQL) | 32,9 / 9 | 36,5 / 11 | 42,7 / 11 |
| | nodos DOM / forms / inputs | 1.825 / 160 / 739 | **1.287 / 160 / 211** | 1.286 / 160 / 211 |
| Caliente (5) | TTFB | 37,5 ms | 33,6 ms | 31,6 ms |
| | DCL | 89,4 ms | **85,8 ms** | 78,0 ms |
| | load | 108,7 ms | **102,6 ms** | 95,4 ms |
| | LCP | 120 ms | **108 ms** | 100 ms |
| | HTML transferido | 465.745 B | **9.591 B** | 9.389 B |
| | recursos / requests | 1 / 3 | 7 / 9 | 7 / 9 |
| | transferencia total | 465.950 B | **10.332 B** | 10.134 B |
| | servidor (ms / SQL) | 34,9 / 9 | **30,8 / 9** | 29,2 / 9 |

Notas:
- Transferencia ~97,9% menor en frío y caliente. La primera carga fría nueva descarga además ~311 KB de CSS/JS propios (cacheados por versión); por eso el total frío es ~320 KB y el LCP frío es mayor que el esquema inline viejo; en carga caliente el nuevo queda por delante en TTFB, DCL, load y LCP.
- El servidor nuevo caliente mantiene **9 SQL** igual que antes; en frío registra 11 SQL (metadatos iniciales), sin impacto relevante.
- En producción WhiteNoise sirve los estáticos comprimidos, reduciendo el costo de la primera carga.

#### Otras páginas (medianas, 3 corridas)

| Página | Métrica | Viejo | Nuevo ON | Nuevo OFF |
|---|---|---:|---:|---:|
| `/pacientes/` | TTFB | 16,9 ms | 15,6 ms | 21,5 ms |
| | DCL / load / LCP | 48 / 50,2 / 84 ms | 43,9 / 46,2 / 72 ms | 50,3 / 52,5 / 72 ms |
| | transferido | 111.997 B | **4.038 B** | 3.858 B |
| | servidor (ms / SQL) | 14,13 / 7 | 13,43 / 7 | 18,60 / 7 |
| `/calendario/` | TTFB | 22,6 ms | 30,8 ms | 21,9 ms |
| | DCL / load / LCP | 56 / 58,3 / 92 ms | 55,6 / 65,8 / 92 ms | 49,4 / 51,6 / 84 ms |
| | transferido | 173.207 B | **5.227 B** | 5.000 B |
| | servidor (ms / SQL) | 20,09 / 5 | 28,09 / 5 | 19,61 / 5 |
| `/estadistica/` | TTFB | 7,6 ms | 9,2 ms | 8,0 ms |
| | DCL / load / LCP | 15,4 / 15,6 / 76 ms | 17,9 / 18,2 / 88 ms | 15,6 / 15,8 / 68 ms |
| | transferido | 435 B | 435 B | 435 B |
| | servidor (ms / SQL) | 5,05 / 4 | 6,11 / 4 | 5,40 / 4 |

### 6.3 DOM y listeners

| Métrica | Viejo | Nuevo |
|---|---:|---:|
| Filas / formularios | 12 / 160 | 12 / 160 |
| Inputs en agenda | 739 | **211** |
| Nodos DOM | 1.825 | **1.287–1.289** |
| Listeners totales | 788 | **42** |
| Nodos con listeners | 347 | **6** |
| Top targets viejos | inputs/selects y forms por fila (hasta 120 por selector) | `document` 31, `window` 5, zona DrApp 2, `#id_screenshot` 2, `#id_study_type` 1, `form` 1 |
| Tipos viejos | change 223, input 140, submit 136, keydown 115, blur 109, click 40, focus 14 | click 8, change 7, submit 6, input 3, keydown 2, blur 2, version-mismatch 1, beforeunload 1 |

### 6.4 Prefetch y navegación

Ver 5.4 para la tabla comparativa completa y el detalle por path. Resumen:
- Antes de acotar: 9 prefetches / 37.446 B / 63 SQL / ~155 ms por hover amplio, incluida la página actual y acciones de fila.
- Después de acotar: 5 prefetches / 17.028 B / 40 SQL / ~103,6 ms, solo barra superior.
- Hover+click final: 53,2–57,8 ms vs 56,4–64,7 ms directo; OFF: 67,0 vs 63,4 ms (sin costo extra).
- Enlaces excluidos verificados como no prefetcheados.

### 6.5 Tamaños de respuesta medidos en la ronda previa (preview local, referencia)

Agenda 190.273 / 9.774 B (sin comprimir/gzip), calendario 109.504 / 4.871 B, estadística 31.949 / 4.232 B, pacientes 39.797 / 3.296 B, historia de paciente 22.087 / 3.699 B, revisión médica 19.879 / 2.340 B, revisión detalle 19.386 / 4.060 B, papelera 5.627 / 1.646 B. Assets propios ~283 KB CSS y ~174 KB JS (cacheados por versión); vendors pesados cargados bajo demanda (pdf.js 327 KB + worker 1,36 MB; Supabase JS 210 KB; Tesseract worker 124 KB + core WASM + tessdata). Los números finales del benchmark (6.1/6.2) son los canónicos para comparar antes/después.

### 6.6 Footprint de despliegue (estimación local)

- `static/vendor`: **36,93 MiB** (Tesseract 35,12 MiB; pdf.js 1,61 MiB; Supabase 0,2 MiB).
- `static/clinic`: 0,44 MiB; `src`: 3,02 MiB.
- `site-packages` del venv 3.12: **364,4 MiB** (cv2 126,2; onnxruntime 52,2; django 31,5; numpy+numpy.libs 51,3; Pillow 15,4; rapidocr 13,2; cryptography 10,8; lxml 9,0; psycopg 13,3; pypdfium2 7,1; resto).
- Entrada Vercel `api/index.py` probada localmente con Python 3.12: `WSGIHandler`, `/healthz/` 200 JSON, `/login/` 200, `/` 302 a login.
- **Vercel CLI no está instalada y no hay token:** el build real no se ejecutó. El footprint de función puede superar el límite típico (~250 MB comprimido/descomprimido según plan); hay que verificarlo en un preview de Vercel o separar el worker OCR (ya soportado por `queue`) para dejar la función web liviana.

---

## 7. Cola OCR/PDF: diseño, concurrencia y economía

### 7.1 Modos y variables

- `CLINIC_ANALYSIS_MODE=sync|queue` (default `sync`); valor inválido cae a `sync` con aviso en logs.
- `CLINIC_ANALYSIS_STALE_MINUTES=15` (default 15; mínimo 1): minutos tras los cuales un trabajo `running` se considera caído.
- En modo `sync` el análisis ocurre dentro del request como antes.
- En modo `queue`, subida/preview/reintento guardan el archivo, crean/reutilizan un `AttachmentAnalysisJob` pendiente y responden de inmediato con `analysis_queued`/estado `queued`; el worker externo procesa.

### 7.2 Esquema y migraciones

- `AttachmentAnalysisJob` (`0024_attachment_analysis_queue`): estado, intentos, `available_at`, `started_at`, `finished_at`, `worker_id`, `last_error`, payload de análisis; estados de adjunto `queued`/`processing`; registrado en admin.
- `0025_attachment_analysis_active_unique`: restricción única parcial `clinic_attj_active_uniq` sobre `(attachment)` limitada a estados `pending` y `running`:
  - un adjunto no puede tener más de un trabajo activo a la vez;
  - trabajos `done`/`failed` no bloquean nuevos reintentos;
  - **validado en PostgreSQL 17 aislado y en SQLite:** `migrate`, rollback `clinic 0023`, re-aplicación `0024`/`0025`, índice parcial y 15 tests OK (sección 5.11);
  - antes de desplegar en la base real, ejecutar `python src/manage.py migrate --noinput` (Render ya lo hace en `preDeployCommand`); si una base existente tuviera trabajos activos duplicados del mismo adjunto, resolverlos antes de aplicar la migración (en la copia de preview y en PostgreSQL aislado no había duplicados; la migración aplicó sin pendientes).

### 7.3 Encolado, concurrencia, idempotencia y recuperación

- **Encolado idempotente:** `enqueue_attachment_analysis` reutiliza un trabajo `pending`/`running` existente para el mismo adjunto; si está `pending` y llega payload nuevo, actualiza `analysis_payload_json`. Si dos requests compiten por crear el trabajo, el `IntegrityError` de la restricción única se captura y se devuelve el trabajo ganador en lugar de duplicar OCR.
- **Reclamo seguro:** el worker reclama con `select_for_update(skip_locked=True)` (PostgreSQL permite varios workers sin pisarse; SQLite serializa por transacción), marca `running`, incrementa `attempts` y registra `worker_id`, `started_at` y `available_at`.
- **Extracción fuera de transacción:** el OCR/PDF se ejecuta fuera de la transacción de base (`extract_attachment_analysis`).
- **Aplicación con propiedad/idempotencia:** al aplicar (`apply_detected_attachment_analysis`), el worker vuelve a bloquear el job y verifica que siga `running` con el mismo `worker_id` y `attempts` (`_job_is_current`/`_finish_job`). Un worker viejo reencolado o vencido no puede sobrescribir el estado de un intento más nuevo ni emitir eventos duplicados.
- **Recuperación de colgados:** los trabajos `running` vencidos se reencolan de forma atómica con `select_for_update(skip_locked=True)` sobre job y adjunto. **Backoff exponencial:** base 30 s duplicado por intento con tope 300 s (`30 → 60 → 120 → 240 → 300 s`), almacenado en `available_at`. Tras 3 intentos se marcan `failed` con error visible para el médico, que puede reintentar desde la UI.
- **Trazabilidad:** emite `EncounterEvent`.
- **Pruebas:** `src/clinic/test_analysis_queue.py` con 10 tests: subida en cola, reutilización en preview API, worker éxito/fallo, reencolado/vencimiento de trabajos viejos, restricción de trabajo activo único, comando `process_analysis_jobs` y purga de papelera.

### 7.4 Operación del worker

```bash
# Drenar una vez hasta N trabajos (apto para cron cada minuto)
python src/manage.py process_analysis_jobs --limit 20

# Loop continuo (Render Background Worker / systemd / contenedor aparte)
python src/manage.py process_analysis_jobs --loop --sleep 5 --worker-id worker-1

# Verificación manual rápida
python src/manage.py process_analysis_jobs --limit 5
```

- El worker debe usar el **mismo** `DATABASE_URL`, `APP_RUNTIME_DIR`/`SUPABASE_*`, `CLINIC_ANALYSIS_MODE=queue` y dependencias que el web (`pip install --require-hashes -r requirements.lock`, porque ejecuta `rapidocr_onnxruntime` y `pypdfium2`).
- `--worker-id` es trazabilidad; si se omite usa hostname/PID.
- El comando imprime estado de cola al terminar (`pendientes`, `corriendo`, `completados`, `fallidos`).
- Ejemplo de Render Background Worker documentado en `docs/ANALYSIS-WORKER.md` (no incluido en `render.yaml` por defecto para no duplicar costo sin aprobación).
- **Restricción actual:** no existe endpoint HTTP de cron para análisis en `src/clinic/urls.py` ni crons en `vercel.json`; sin worker externo persistente, activar `queue` dejaría trabajos sin procesar. Mantener `sync` (default) mientras no se apruebe y provisione el worker.

### 7.5 Economía y capacidad (PDFs sintéticos, Python 3.12, SQLite local)

Medición con PDFs sintéticos de 1 página: texto vectorial 894 B (datos tipo tabla de espirometría) y escaneo de imagen 1000×700 px, 34 KB. No sustituye una medición con PostgreSQL/Supabase y red reales.

| Medición | Resultado |
|---|---:|
| Extracción PDF con texto (sin OCR, mediana caliente) | **5,26 ms** (runs 4,58–5,65 ms tras 14,25 ms inicial) |
| Carga inicial del motor RapidOCR en proceso | **~526 ms** |
| Análisis OCR de escaneo con carga inicial del motor (frío) | **989,7 ms** |
| OCR de escaneo con motor caliente y preview cacheada | **399,1 ms** |
| OCR de escaneo con motor caliente y preview nueva | **403,1 ms** |
| OCR sintético: ítems reconocidos | 6 líneas de texto |
| Encolado de 20 PDFs de texto | 184,7 ms total (**9,24 ms/trabajo**) |
| Procesamiento en lote de 20 PDFs de texto (claim+extracción+aplicar+evento) | 553,4 ms total (**27,7 ms/trabajo**; 20/20 OK, 0 fallos) |
| Chequeo de cola vacía en proceso | **1,05 ms** |
| Subida HTTP modo `sync`, PDF texto | 110,9 ms |
| Subida HTTP modo `sync`, escaneo (OCR frío) | **1.031,0 ms** |
| Subida HTTP modo `queue`, PDF texto | **34,5 ms** |
| Subida HTTP modo `queue`, escaneo | **36,7 ms** (~28× menor que sync) |
| Invocación CLI vacía `process_analysis_jobs --limit 20` (incluye arranque Django) | **661,7 ms** (exit 0) |
| Worker CLI procesando 2 escaneos en un mismo proceso (OCR frío + caliente) | **2.351,8 ms** (exit 0) |

Notas e implicancias:
- En la prueba de subida con PDF sintético de DNI `30111222` sobre un encuentro de otro paciente, el mensaje fue `El archivo se guardo, pero sus datos no se aplicaron porque parecen corresponder a otro paciente.` — confirma que la guarda de identidad del paciente sigue activa y evita aplicar datos a un paciente equivocado.
- El modo `queue` saca hasta ~1 s (o más) del request web y evita timeouts serverless en picos/escaneos pesados; un worker persistente amortiza arranque de Django y carga del modelo (~0,5 s).
- Capacidad aproximada: un worker de larga duración procesa escaneos de 1 página a ~2,5 páginas/segundo por núcleo en el entorno sintético (orden de ~150/minuto en teoría); validar con escaneos reales de mayor resolución y Postgres. Para decenas de estudios/día un único worker pequeño sobra.
- Un cron cada minuto que invoque `manage.py` paga ~0,66 s de arranque aunque la cola esté vacía; conviene `--loop --sleep 5` en un worker persistente si se adopta la cola en producción.
- Worker de Render es un servicio pago adicional (verificar precio vigente antes de aprobar; no se agregó).
- Cualquier worker debe compartir PostgreSQL y almacenamiento (Supabase Storage o disco persistente en Render), no un SQLite local efímero.

---

## 8. Permisos por rol y no regresión clínica

### 8.1 Modelo de permisos

`ROLE_PERMISSION_CODENAMES` en `src/clinic/roles.py`:
- `secretaria`: `manage_agenda` únicamente.
- `medico`: `review_medically` únicamente.
- `espirometrista` (usuario de puesto fijo `espirometro`): todos los permisos clínicos (`manage_agenda`, `review_medically`, `view_clinical_statistics`, `purge_clinical_data`).
- `admin_qa`: superusuario/staff de QA con acceso completo.

`ROLE_SESSION_USERS` fija el modo de trabajo de las cuentas de puesto (`secretaria→secretaria`, `medico→medico`, `espirometro→espirometrista`), de modo que `set_work_mode` no puede cambiar su modo; el resto de usuarios puede elegir modo de sesión (`espirometrista` por defecto).

### 8.2 Matriz completa ejecutada (43 recursos × 5 identidades)

Estados: `200` permitido; `403` denegado; `302` redirección de login o modo fijo; `404/400` gate superado con recurso inválido/datos vacíos. Todas las identidades autenticadas iniciaron sesión con contraseña `123` correctamente (`password_123_ok: true`); no se requirió fallback.

#### Vistas GET

| Recurso | Anónimo | Secretaria | Médico | Espirometrista | Admin |
|---|---|---|---|---|---|
| Dashboard `/` | 302 login | 200 | **302 `/revision-medica/`** | 200 | 200 |
| Calendario | 302 login | 200 | **403** (requiere `manage_agenda`) | 200 | 200 |
| Estadística | 302 login | **403** | **403** | 200 | 200 |
| Lista pacientes | 302 login | 200 | 200 | 200 | 200 |
| Detalle paciente | 302 login | 200 | 200 | 200 | 200 |
| Crear paciente | 302 login | 200 | **403** | 200 | 200 |
| Editar paciente | 302 login | 200 | **403** | 200 | 200 |
| Eliminar paciente (confirmar) | 302 login | 200 | **403** | 200 | 200 |
| Papelera | 302 login | 200 | **403** | 200 | 200 |
| Crear atención | 302 login | 200 | **403** | 200 | 200 |
| Detalle atención | 302 login | 200 | 200 | 200 | 200 |
| Editar atención | 302 login | 200 | **403** | 200 | 200 |
| Imprimir atención | 302 login | 200 | 200 | 200 | 200 |
| Impresión diaria | 302 login | 200 | 200 | 200 | 200 |
| Revisión médica (lista) | 302 login | **403** | 200 | 200 | 200 |
| Revisión médica (detalle) | 302 login | **403** | 200 | 200 | 200 |
| Revisión médica (estado de cola) | 302 login | **403** | 200 | 200 | 200 |
| Abrir adjunto | 302 login | 302 media | 302 media | 302 media | 302 media |

#### APIs GET

| Recurso | Anónimo | Secretaria | Médico | Espirometrista | Admin |
|---|---|---|---|---|---|
| `dashboard_rows_state` | 302 login | 200 | 200 | 200 | 200 |
| `agenda_today_api` | 302 login | 200 | 200 | 200 | 200 |
| `calendar_month_api` | 302 login | 200 | **403** (requiere `manage_agenda`) | 200 | 200 |
| `month_statistics_api` | 302 login | **403** | **403** | 200 | 200 |
| `patient_search_api` | 302 login | 200 | 200 | 200 | 200 |
| `patient_detail_api` | 302 login | 200 | 200 | 200 | 200 |
| `recycle_bin_api` | 302 login | 200 | **403** | 200 | 200 |
| `doctor_review_queue_api` | 302 login | **403** | 200 | 200 | 200 |
| `doctor_review_detail_api` | 302 login | **403** | 200 | 200 | 200 |

#### POST (IDs inexistentes / payload vacío salvo verificación de no mutación)

| Acción | Anónimo | Secretaria | Médico | Espirometrista | Admin |
|---|---|---|---|---|---|
| `dashboard_delete_missing` | 302 login | 404 | **302 revisión** | 404 | 404 |
| `agenda_quick_add_api_empty` | 302 login | 400 JSON | **403** | 400 JSON | 400 JSON |
| `agenda_attendance_api_missing` | 302 login | 404 | **403** | 404 | 404 |
| `agenda_vitals_api_missing` | 302 login | 400 JSON | **403** | 400 JSON | 400 JSON |
| `agenda_inline_field_api_missing` | 302 login | 404 | **403** | 404 | 404 |
| `agenda_medical_control_api_missing` | 302 login | 404 | **403** | 404 | 404 |
| `patient_report_generate_api_missing` | 302 login | 404 | **403** | 404 | 404 |
| `recycle_bin_restore_missing` | 302 login | 404 | **403** | 404 | 404 |
| `recycle_bin_purge_missing` | 302 login | **403 JSON** | **403** | 404 | 404 |
| `doctor_review_preview_api_missing` | 302 login | **403** | 404 | 404 | 404 |
| `doctor_review_result_api_missing` | 302 login | **403** | 404 | 404 | 404 |
| `doctor_review_upload_api_missing` | 302 login | **403 JSON** | **403** | 404 | 404 |
| `encounter_technician_notes_missing` | 302 login | 404 | **403** | 404 | 404 |
| `encounter_generate_report_missing` | 302 login | 404 | 404 | 404 | 404 |
| `patient_create_empty` | 302 login | 200 (form inválido) | **403** | 200 (form inválido) | 200 (form inválido) |
| `encounter_create_empty` | 302 login | 200 (form inválido) | **403** | 200 (form inválido) | 200 (form inválido) |

Mensajes JSON relevantes de denegación:
- `recycle_bin_purge_missing` para secretaria: `No tenes permiso para eliminar datos definitivamente.` (403).
- `doctor_review_upload_api_missing` para secretaria: `Solo la sesion Espirometro puede reemplazar el PDF o la foto.` (403; además de `manage_agenda`, exige modo `espirometrista`).
- El médico también recibe 403 en `doctor_review_upload_api` (no tiene `manage_agenda`).

### 8.3 Verificaciones específicas de no mutación y rol

- **Médico:** POST `delete_encounter` sobre encuentro real desde `/` → 302 a `/revision-medica/`; el encuentro sigue existiendo (`before_exists=true`, `after_exists=true`). Asistencia remota → 403. `set_work_mode` no lo saca de modo fijo; dashboard final sigue redirigiendo a revisión.
- **Secretaria:** dashboard 200 con `data-work-mode="secretaria"`, botón de control médico presente (`data-medical-control-button`), sin inputs de signos vitales (`so2-input` ausente); `set_work_mode` no cambia su modo fijo; sin acceso a estadística, revisión médica, papelera ni purga.
- **Espirometrista:** dashboard 200 con `data-work-mode="espirometrista"` y UI clínica completa (`so2-input` presente); todos los permisos clínicos; `set_work_mode` no cambia su modo fijo.
- **Admin (`admin_qa`):** acceso completo; dashboard 200 con modo por defecto `espirometrista`; `set_work_mode` a `medico` funciona y redirige a `/revision-medica/`.
- **Anónimo:** todas las vistas/APIs clínicas redirigen a login (`/login/?next=...`); las de revisión redirigen a `/login/?next=/revision-medica/...`; `attachment_open` también exige login.
- **Calendario:** `calendar_view` y `calendar_month_api` exigen `clinic.manage_agenda`; médico 403 en ambos; el ítem «Calendario» se oculta según modo/permiso (verificado también en el smoke Chromium 109 con secretaría). Tests de regresión en la suite.
- **Logging esperado:** los tracebacks de `PermissionDenied` impresos en stderr durante la matriz corresponden al logging normal de Django con `DEBUG=True`; las respuestas HTTP fueron las esperadas.
- **No regresiones clínicas:** los flujos CDP de la sección 5.3 y la prueba de 3 sesiones (sección 5.5) mantuvieron datos, estados, eventos y POST únicos esperados; no se modificaron contraseñas ni datos reales.

---

## 9. Seguridad: hallazgos corregidos y riesgos abiertos

### 9.1 Corregido / implementado en esta pasada

Ver lista completa en 5.6. Resumen de hallazgos corregidos: CSP estricta por nonce sin inline/CDN, headers, cookies SameSite/HttpOnly, rate limiting de login con caché compartida opcional, permiso clínico en APIs/vistas de lectura, validación antibomba ZIP, guardas fail-fast de producción, vendors self-hosted, papelera con retención configurable y purga auditada, tokens/fixtures fuera de plantillas inline, cadena de suministro con lockfile hashes + CI + `pip-audit` limpio, unicidad de trabajo activo de cola.

### 9.2 Riesgos abiertos (decisiones del cliente / despliegue)

| Prioridad | Riesgo | Estado / recomendación |
|---|---|---|
| **Bloqueante** | **Windows 7 del médico sin validación física** | Se endureció el frontend y el smoke en Chromium 109.0.5414.46 pasó sin errores, pero no hubo acceso a un Windows 7 físico ni constancia de la versión exacta del navegador del médico. **Aceptación pendiente en el PC real** (login, agenda, revisión, PDF, descarga, actualización automática) antes de desplegar. |
| **Bloqueante** | **Producción observada (`13e4926`) con `/login/` público y contraseña compartida `123`, sin CSP** | Auditoría pasiva confirmó `/login/` 200 público, headers HSTS `max-age=3600`, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin`, `COOP same-origin`, pero **sin `Content-Security-Policy`** y con assets nuevos aún no desplegados (`/static/clinic/css/base.css` 404). La contraseña no se tocó por instrucción. **No desplegar sin decisión del cliente**; cuando lo autorice: cuentas nominales, contraseñas fuertes, rotación/MFA y restringir el login a red clínica/allowlist. |
| **Bloqueante** | **Build real de Vercel y tamaño de función no verificados** | Sin Vercel CLI/token no se ejecutó build real. Footprint local estimado: site-packages 364,4 MiB (cv2, onnxruntime, numpy, Django, etc.) + vendors 36,93 MiB, probablemente por encima del límite de función. Verificar en preview Vercel o separar el worker OCR (`queue`) / recortar dependencias antes de producción. `api/index.py` sí respondió localmente con Python 3.12. |
| Alta | **Migración 0025 con trabajos activos duplicados preexistentes** | Validada en PostgreSQL 17 aislado y SQLite (migrar/rollback/re-migrar), pero la restricción única parcial fallará si la base real tiene duplicados activos del mismo adjunto. Consultar duplicados, respaldar y planificar ventana antes de aplicar. |
| Alta | **Producción puede caer a SQLite si faltan variables de base** | **Mitigado en código:** `REQUIRE_DATABASE` activo por defecto en producción y falla al iniciar si falta configuración PostgreSQL completa o hay variables parciales. Verificar conexión PostgreSQL/Supabase con Session Pooler en deploy real. |
| Media | **Archivos en `/tmp` si Supabase Storage no está configurado** | **Mitigado en código:** `REQUIRE_SUPABASE_STORAGE` (default activo en Vercel) y `USE_SUPABASE_STORAGE` fallan al iniciar si faltan credenciales o el storage está deshabilitado. Confirmar bucket privado y TTL de URLs firmadas (3600 s). |
| Media | **Rate limiting con caché local por proceso si no se configura Redis** | Soporte de caché compartida (`REDIS_URL`/`UPSTASH_REDIS_URL`) implementado y documentado; configurarlo en producción multi-instancia y evaluar throttle general de APIs si se exponen fuera de la red. |
| Media | **OCR/PDF en el request si se deja `sync`** | Modo `queue` + worker implementados y probados; activar `queue` junto con `process_analysis_jobs --loop`/cron y aprobar costo del worker. Mientras haya una sola instancia local o volumen bajo, `sync` es aceptable. |
| Media | **Cola activa sin worker** | **Bloqueo operativo:** no hay cron endpoint ni worker en `render.yaml`; no activar `CLINIC_ANALYSIS_MODE=queue` en producción sin worker externo. Default `sync` evita el problema. |
| Baja | **Papelera clínica con purga automática apagada** | Retención configurable (default 30 días) reflejada en UI/API y comando `purge_recycle_bin`. Confirmar política de retención/borrado y respaldos antes de programar `--force`/`AUTO_PURGE_RECYCLE_BIN`. |
| Baja | **Medición con datos y red reales** | Las cifras son locales con SQLite sintético; medir Core Web Vitals/Lighthouse y tiempos OCR con Postgres/Supabase y muestra de estudios reales. |

---

## 10. Evaluación de migración tecnológica (Django vs Next.js vs Rust)

Pregunta evaluada: *¿conviene migrar la página a otra tecnología, por ejemplo Rust, sin romper el proyecto?*

### Diagnóstico
- En el entorno no hay toolchain Rust (`cargo`/`rustc` ausentes); sí Node v25.8.2 y Python. CI/Render usan Python 3.12.
- El cuello de botella real era el render de HTML grande con muchos controles por fila, CSS/JS inline y OCR/PDF pesado en el request. Ninguno se resuelve “por ser Rust”: `rapidocr_onnxruntime` y `pypdfium2` ya ejecutan código nativo C++/ONNX debajo.
- Django (ORM, admin, auth/permisos, CSRF, plantillas y **216 tests** en Python 3.12) ya resuelve el dominio clínico y la auditoría. Reescribir todo en Rust (Axum/Actix + SQLx + plantillas + auth + migraciones + OCR) sería un proyecto de meses con alto riesgo de regresión clínica y de seguridad.

### Opciones evaluadas

| Opción | Esfuerzo / riesgo | Veredicto |
|---|---|---|
| **A. Mantener Django y modularizar** (`views` en módulos, servicios, JS existente) | Bajo/medio | **Recomendada y ejecutada**. Menor riesgo, mantiene los 216 tests y permisos. |
| **B. Migración incremental del frontend a Next.js** ya presente, consumiendo APIs JSON de Django | Medio | **Congelada**: Django es el frontend oficial; `frontend-next/` queda como maqueta histórica sin despliegue. Reactivar requiere decisión explícita y plan de corte. |
| **C. Backend Rust (Axum/Actix + SQLx) o FastAPI** | Muy alto | **No recomendada**. Sin toolchain Rust, sin equipo/experiencia demostrada, sin profiling que lo justifique. Riesgo alto de romper el proyecto. |
| **D. Rust como módulo puntual (PyO3 o sidecar HTTP/gRPC)** | Medio | **Sólo si el profiling real lo pide**: por ejemplo normalización/parsing de texto de informes o post-procesamiento OCR. No reemplaza Django. |
| **E. Cola/worker para OCR/PDF** (Python actual) | Medio | **Implementada**: modo `queue` + `AttachmentAnalysisJob` + worker `process_analysis_jobs`, con default `sync`. |

### Fases del plan: estado final
1. **Fase 0 (completa):** performance de entrega (CSS/JS externos, gzip, layout responsive), navegación instantánea (prefetch acotado + view transitions), seguridad base (CSP por nonce sin `unsafe-inline` ni CDN, headers, permisos, no-store, rate limiting de login) y límites de permisos.
2. **Fase 1 (completa):** `REQUIRE_DATABASE`/storage fail-fast en producción, vendors self-hosted completos, caché compartida opcional para rate limiting, reducción de DOM/CSP-safe, `views.py` dividido en paquete de módulos, lockfile con hashes + CI con `pip-audit`. Política de contraseñas queda pendiente de aprobación del cliente (no se tocó).
3. **Fase 2 (completa en lo acordado):** cola/worker de OCR/PDF implementado y probado (incluye endurecimiento 0025); `frontend-next` congelado y documentado. Queda como mejora futura opcional el form único por fila en la agenda y medir Core Web Vitals en producción.
4. **Fase 3 (evaluada, sin acción):** Rust/PyO3 sólo si el profiling real muestra un hotspot que lo justifique; hoy no hay evidencia que lo respalde.

---

## 11. Deuda técnica remanente

1. **DOM de la agenda:** quedan 160 `<form>` (uno por campo editable inline) con 211 inputs en 12 filas, pero los listeners ya están delegados (42 en 6 nodos). Optimización futura posible: una sola `<form>` por fila con campos `name` + delegación JS, o renderizar filas bajo demanda con `/agenda/estado/`. Requiere fase separada con pruebas E2E por el riesgo sobre edición inline; el costo actual medido es bajo (p50 server ~23 ms, DOM 1.289 nodos).
2. **`src/clinic/tests.py`** sigue siendo un archivo grande (~4.400 líneas); los tests nuevos de cola/purga están en `src/clinic/test_analysis_queue.py`. Se puede seguir dividiendo por dominio sin cambiar cobertura.
3. **Bundle de Vercel:** estimación local de 364,4 MiB de site-packages + 36,93 MiB de vendors (Tesseract 35,12 MiB), probablemente cerca o por encima del límite de función. Medir en el build real; si molesta, usar el worker de cola ya implementado y dejar el handler web liviano.
4. **Verificación en producción:** auditoría pasiva observó deploy `13e4926` con `/login/` público, sin CSP y assets nuevos 404 (lógico por no desplegar). Medir Core Web Vitals/Lighthouse con Postgres/Supabase reales, confirmar política de contraseñas/retención y validar el CSP nuevo en el deploy real.
5. **Worker persistente:** falta decidir/provisionar el servicio pago si se adopta `queue` en producción; hoy solo está documentado el ejemplo en Render.
6. **Aceptación Windows 7 física:** el runtime Chromium 109 pasó el smoke, pero falta la prueba en el PC real del médico y registrar versión exacta del navegador; sin eso no se puede cerrar el bloqueante de despliegue.

---

## 12. Validación final ejecutada

| Chequeo | Resultado |
|---|---|
| `node --check` sobre 13 JS propios de `static/` (11 en `static/clinic/js` + `clinic-polling.js` + `clinic-realtime.js`, sin vendors) | **13 OK, 0 fallos** |
| `python src/manage.py check` (Python 3.12.13, Django 6.0.11) | `System check identified no issues (0 silenced).` (exit 0) |
| `python src/manage.py makemigrations --check --dry-run` | `No changes detected` (exit 0) |
| `python src/manage.py migrate --noinput` en copia de base preview (SQLite) | Sin pendientes; `0024_attachment_analysis_queue` y `0025_attachment_analysis_active_unique` aplicadas (exit 0) |
| Migraciones 0024/0025 en PostgreSQL 17.11 aislado (contenedor `espiro-migrate-pg-20261216`, puerto 55432) | `migrate` completo OK; rollback `clinic 0023` desaplica 0025/0024 y borra tabla; re-aplicación OK; índice `clinic_attj_active_uniq` verificado; `check`/`makemigrations --check` OK; **15 tests PostgreSQL OK** (logs `$env:TEMP\espiro_pg_*.log`) |
| Suite `clinic` Python 3.12.13 (`FORCE_LOCAL_QA=True`, `APP_RUNTIME_DIR` temporal) | **216 tests OK en 146,946 s** (exit 0; log `$env:TEMP\espiro_final_suite_312.log`) |
| `test_analysis_queue.py` | 10 tests OK en 9,174 s |
| Matriz de permisos 43 recursos × 5 identidades | Gates 200/302/403/400/404 esperados; sin mutaciones no autorizadas; calendario médico 403 en vista y API |
| Sync clínico 3 sesiones simultáneas (`scripts/verify_multisession_sync.cjs`) | **PASÓ COMPLETO** (`EXIT=0`, `ok: true`, `pageErrors: []`); ver métricas en 5.5 |
| Benchmark de polling (`scripts/benchmark_polling.mjs`) | `Lifecycle OK`, `Stable queue OK`, `Continuous mode OK`, `Visible idle OK`, `Agenda live OK`, `Offline recovery OK` |
| Smoke Windows 7 runtime (Chromium 109.0.5414.46) | **OK**, 0 errores de consola/red; login/agenda/informe DOCX/PDF preview/upload OCR/local dialog |
| CDP interacciones agenda/secretaría | 0 errores de consola; POST únicos esperados; resumen/polling OK |
| CDP benchmark frío/caliente/páginas/prefetch | Completado; sin requests externos ni violaciones CSP |
| Preview local `/healthz/` | `200 {"ok": true, "service": "clinica-espiro-api"}` |
| Cabeceras `/login/` local | CSP por nonce sin CDNs, CORP same-origin, Cache-Control no-store |
| Entrada Vercel `api/index.py` con Python 3.12 local | `WSGIHandler`; `/healthz/` 200 JSON; `/login/` 200; `/` 302 login |
| Auditoría pasiva producción (`13e4926`) | `/healthz/` 200; `/login/` 200 público; `/`, `/revision-medica/`, `/agenda/estado/`, `/api/v1/pacientes/` 302 a login; headers HSTS 3600, X-Frame-Options DENY, nosniff, Referrer-Policy same-origin, COOP same-origin; **sin CSP**; assets nuevos 404 |
| `pip-audit -r requirements.txt` y `requirements.lock` | **No known vulnerabilities found** |
| Lockfile instalación dry-run CPython 3.12/Linux | 30 paquetes con hashes válidos (exit 0) |
| Tamaño bundle estimado | vendors 36,93 MiB; static/clinic 0,44 MiB; src 3,02 MiB; site-packages 364,4 MiB; **build Vercel real no ejecutado** (sin CLI/token) |

La suite incluye tests previos de seguridad, uploads, cabeceras, inline
updates, retención/purga, permisos de calendario y los 10 de cola/worker. El
change-set queda en commit local sin push/deploy, a la espera de aprobación.

---

## 13. Inventario de archivos modificados y nuevos

- `src/config/settings.py`: GZip, `SecurityHeadersMiddleware`, cookies `SameSite`/`HttpOnly`, guardas fail-fast `REQUIRE_DATABASE`/Supabase Storage, `RECYCLE_BIN_RETENTION_DAYS`, `AUTO_PURGE_RECYCLE_BIN`, `CLINIC_ANALYSIS_MODE`/`CLINIC_ANALYSIS_STALE_MINUTES`, `CLINIC_SPECULATION_RULES` (**default `false`**), `CLINIC_REALTIME_ENABLED=false`, caché opcional Redis/Upstash; `ROLE_SESSION_PASSWORD = "123"` **sin cambios** por pedido expreso.
- `src/clinic/middleware.py` (nuevo): CSP por nonce sin CDNs ni `unsafe-inline` (`wasm-unsafe-eval` solo para Tesseract, `worker-src 'self' blob:`), `Permissions-Policy`, COOP, CORP y `Cache-Control: private, no-store` para HTML/JSON autenticados.
- `src/clinic/models.py`, `src/clinic/migrations/0024_attachment_analysis_queue.py`, `src/clinic/migrations/0025_attachment_analysis_active_unique.py`, `src/clinic/analysis_queue.py` (nuevos): estados `queued`/`processing`, modelo `AttachmentAnalysisJob`, restricción única parcial de trabajo activo, cola durable, reintentos con backoff, reclamo atómico, vencimiento de trabajos colgados y `select_for_update(of=("self",))` compatible PostgreSQL.
- `src/clinic/management/commands/process_analysis_jobs.py` y `purge_recycle_bin.py` (nuevos): worker de análisis y purga manual/cron de papelera.
- `src/clinic/views/` (nuevo paquete): `common.py`, `drapp.py`, `statistics.py`, `agenda.py`, `patients.py`, `review.py`, `encounters.py`, `__init__.py`; reemplaza al monolito `src/clinic/views.py` (eliminado). Permisos clínicos en vistas/APIs de lectura (incluido calendario con `manage_agenda`), orden determinista del último informe, separación extracción/aplicación de análisis, retención configurable de papelera, integración de cola en revisión y endpoint `doctor_review_queue_state` (`/revision-medica/<pk>/cola/`).
- `src/clinic/context_processors.py`: expone `clinic_speculation_rules_enabled` (default `false`).
- `src/clinic/auth_views.py`: rate limiting de login (429 + `Retry-After`); sin cambios de sincronización de contraseñas.
- `src/clinic/forms.py`: límites antibomba ZIP en DOCX/ODT.
- `src/clinic/admin.py`: registro de `AttachmentAnalysisJob`.
- `static/clinic/css/*.css` (15 archivos), `static/clinic/js/*.js` (11 archivos), `static/clinic-realtime.js` y `static/clinic-polling.js`: assets extraídos, layout responsive, pulido global/móvil, view transitions, fallback de prefetch acotado, helpers CSRF/FormData, clases utilitarias, toggles por `hidden`, delegación de eventos, resumen plegable y polling continuo/visible.
- `static/clinic/js/dashboard-1.js`, `dashboard-2.js`, `dashboard-3.js`: delegación de eventos (42 listeners en 6 nodos), `getFieldValue()` corregido, agenda con polling continuo cada 15 s (sin `idleAfter`), pausa al ocultar y GET inmediato al volver.
- `static/clinic/js/doctor_review_detail-1.js` / `doctor_review_detail-2.js`: vendors locales (pdf.js/Tesseract), cola viva con checkbox «Mantener cola en vivo» (60 s si está marcado, `idleAfter` 5 min sin marcar, pausa al ocultar), polling de estado encolado/procesando, fallback XHR sin PDF.js y fix de reenvío de submit con `setTimeout(..., 0)`.
- `static/clinic/js/login-1.js`: ES5 para Chrome 109/Win7.
- `static/clinic/js/base.js`: shims `Promise.withResolvers`, fallback de diálogo, prefetch off por default, aviso de versión.
- `static/vendor/pdfjs/*`, `static/vendor/supabase/*`, `static/vendor/tesseract/*` (nuevos): vendors 100 % self-hosted; polyfill `Promise.withResolvers` en `pdf.min.mjs` y `pdf.worker.min.mjs` (PDF.js 4.4.168/Tesseract 5).
- `templates/base.html`: Speculation Rules acotadas a `.topbar .nav a` con nonce solo si `CLINIC_SPECULATION_RULES` está activo (default off, `data-speculation-rules="off"`), `meta[name="csrf-token"]`; sin cambios de contraseña.
- `templates/registration/login.html`, `templates/admin/*`, `templates/clinic/*`: enlaces a estáticos, configuración del dashboard por `data-*`, calendario simplificado, sin `style`/handlers inline, utilidades CSP-safe, papelera dinámica y banner de cola viva en detalle de revisión.
- `src/clinic/tests.py`: aserciones actualizadas a assets externos/data-attrs, permisos (calendario vista/API y ocultamiento de ítem), tests nuevos de upload ZIP, cabeceras CSP/no-store y retención/purga de papelera.
- `src/clinic/test_analysis_queue.py` (nuevo): 10 tests de cola/worker/purga/restricción activa.
- `scripts/verify_multisession_sync.cjs` (nuevo) y `scripts/benchmark_polling.mjs` (actualizado): prueba funcional reproducible de 3 sesiones simultáneas y benchmark de polling.
- `requirements.txt` (pins exactos, Django 6.0.11, PyJWT 2.15.1, redis 6.4.0, gunicorn 23.0.0), `requirements.lock` (nuevo, universal con hashes) y `build-render.sh` (`pip install --require-hashes -r requirements.lock`).
- `.github/workflows/ci.yml` (nuevo): instalación con hashes, `pip-audit`, checks de Django, drift de migraciones y suite completa en Python 3.12.
- `frontend-next/README.md`, `MIGRATION_PLAN.md`, `README.md`, `.env.example`, `docs/ANALYSIS-WORKER.md`, `docs/AUDIT-2026-12-16.md`, `docs/FINAL-OPTIMIZATION-VALIDATION-2026-12-16.md` (este informe).

---

## 14. Bloqueadores, riesgos y recomendación de despliegue

### 14.1 Bloqueantes de despliegue

No hay bloqueantes de código conocidos: la suite completa (216 tests), `check`,
drift de migraciones, PostgreSQL 17 aislado con rollback, sync de 3 sesiones y
smoke Chromium 109 pasan. **Sí hay bloqueantes de despliegue:**

1. **Windows 7 físico del médico sin validar (bloqueante explícito).** El smoke
   en Chromium 109.0.5414.46 pasó sin errores, pero no sustituye la prueba en el
   PC real con el navegador/versión que usa el médico. Ejecutar la aceptación
   (login, agenda, revisión, PDF, descarga, actualización automática) y registrar
   versión del navegador antes de habilitar producción.
2. **Seguridad de producción observada:** `https://espirometrias-data-center.vercel.app/login/`
   está público y acepta la contraseña compartida `123`; el deploy `13e4926`
   además no envía CSP y devuelve 404 para los assets nuevos aún no desplegados.
   La contraseña no se tocó por instrucción expresa: se requiere decisión del
   cliente (cuentas nominales/contraseñas fuertes/MFA) y restringir el acceso a
   red clínica/allowlist antes de exponer el change-set.
3. **Build real y tamaño de función en Vercel no verificados:** footprint local
   estimado 364,4 MiB de site-packages + 36,93 MiB de vendors, probablemente
   cerca o por encima del límite. Sin CLI/token no se ejecutó build; validar en
   preview o separar el worker OCR (`queue`) / recortar dependencias.
4. **Migración 0025 en base real:** validada en PostgreSQL aislado, pero antes
   de aplicarla en producción hay que comprobar que no existan trabajos activos
   duplicados del mismo adjunto y respaldar la base.

### 14.2 Checklist previo al despliegue
- [ ] Aprobar el change-set local (sin push/deploy todavía) y revisar el preview local (`http://127.0.0.1:8010`, `DEBUG=True`, `FORCE_LOCAL_QA=True`, base SQLite sintética). Si el preview quedó con datos del test 3 sesiones, restaurar el seed limpio (`$env:TEMP\espiro_preview_seed.sqlite3`) y borrar `media`.
- [ ] **Bloqueante Win7:** ejecutar la prueba de aceptación en el PC Windows 7 real del médico, registrar navegador/versión y adjuntar resultado (login, agenda, revisión, PDF, descarga, actualización automática); si no pasa, corregir y repetir.
- [ ] **Bloqueante seguridad:** definir con el cliente el reemplazo de la contraseña pública `123` (cuentas nominales, contraseñas fuertes, MFA) y/o restringir el login a red clínica/allowlist; confirmar CSP activo tras desplegar.
- [ ] **Bloqueante Vercel:** ejecutar build real en preview, verificar tamaño de la función y assets estáticos; si excede el límite, mover OCR a worker (`queue`) o recortar dependencias.
- [ ] Consultar duplicados activos por adjunto antes de `0025`, respaldar y aplicar `python src/manage.py migrate --noinput` (en Render corre en `preDeployCommand`).
- [ ] Definir/verificar en el entorno real: `DATABASE_URL` PostgreSQL/Supabase (Session Pooler si no hay IPv6), Supabase Storage (bucket privado, `USE_SUPABASE_STORAGE`/`REQUIRE_SUPABASE_STORAGE`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `SUPABASE_STORAGE_BUCKET`), `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SECRET_KEY`, flags `SECURE_SSL_REDIRECT`/cookies seguras.
- [ ] Configurar `REDIS_URL`/`UPSTASH_REDIS_URL` si habrá múltiples instancias (rate limiting compartido).
- [ ] Mantener defaults: `CLINIC_ANALYSIS_MODE=sync`, `CLINIC_SPECULATION_RULES=false`, `CLINIC_REALTIME_ENABLED=false`.
- [ ] Decidir si se activa `queue`: si sí, aprobar y provisionar worker persistente con mismo PostgreSQL/storage y `CLINIC_ANALYSIS_MODE=queue`; si no, mantener `sync`.
- [ ] Confirmar política de retención de papelera y respaldos antes de programar `purge_recycle_bin --force` o `AUTO_PURGE_RECYCLE_BIN`.
- [ ] Medir Core Web Vitals reales y latencia de sync entre puestos en producción.

### 14.3 Secuencia recomendada
1. **No publicar aún.** Mantener el change-set en commit local; resolver primero los 4 bloqueantes de 14.1 (Win7 físico, seguridad del login, build/tamaño Vercel, duplicados/0025).
2. Cuando estén resueltos, desplegar primero a un preview/staging con los defaults: `CLINIC_ANALYSIS_MODE=sync`, `CLINIC_SPECULATION_RULES=false`, `CLINIC_REALTIME_ENABLED=false`.
3. Ejecutar migraciones, verificar `/healthz/`, CSP por nonce, assets estáticos 200 y login de los 3 roles.
4. Smoke test en el PC Windows 7 del médico y en un segundo puesto: login, agenda, sync de 3 sesiones, revisión médica, PDF/OCR, descarga de informe, actualización automática y comportamiento con pestaña oculta/visible.
5. Si el volumen/picos de OCR lo justifican, provisionar worker persistente y cambiar a `CLINIC_ANALYSIS_MODE=queue`; verificar que los trabajos pasen de `pending` a `done` y que la UI los refresque.
6. Monitorear logs, tasa de errores 429/403, tiempos de agenda y trabajos `failed`. Si se decide medir prefetch, activar `CLINIC_SPECULATION_RULES=true` solo tras evaluar solicitudes extra.

### 14.4 Recomendación final
**No desplegar todavía a producción.** El change-set está **apto en código y
validado** (216 tests, sync de 3 puestos completo, PostgreSQL 17 con rollback,
smoke Chromium 109), pero la aceptación física en Windows 7 del médico, el login
público con contraseña `123` en producción, la verificación del build/tamaño de
Vercel y el chequeo de duplicados previos a `0025` son bloqueantes de
despliegue. Mantener `CLINIC_ANALYSIS_MODE=sync`,
`CLINIC_SPECULATION_RULES=false` y `CLINIC_REALTIME_ENABLED=false`. El modo
`queue` queda listo para activarse solo con worker aprobado y provisionado.
**No justificar una migración a Rust/Next.js:** las métricas muestran que
Django con assets externos, delegación de eventos y cola opcional resuelve los
cuellos de botella con menor riesgo y costo. Todos los cambios quedan en commit
local, sin push ni deploy, hasta aprobación del usuario.

---

## 15. Anexos operativos

### A. Comandos útiles

```bash
# Chequeos Django (Python 3.12)
python src/manage.py check
python src/manage.py makemigrations --check --dry-run
python src/manage.py migrate --noinput

# Suite completa (ejemplo con APP_RUNTIME_DIR temporal y QA local)
FORCE_LOCAL_QA=True APP_RUNTIME_DIR=/tmp/espiro-test python src/manage.py test clinic --verbosity 1

# Alternativa de validación en Windows PowerShell usada en esta pasada
# $env:PYTHONUTF8='1'; $env:FORCE_LOCAL_QA='True'; $env:APP_RUNTIME_DIR=...
# & <venv312>\Scripts\python.exe src\manage.py test clinic --verbosity 1

# Worker de análisis (solo si CLINIC_ANALYSIS_MODE=queue)
python src/manage.py process_analysis_jobs --limit 20
python src/manage.py process_analysis_jobs --loop --sleep 5 --worker-id worker-1

# Purga de papelera
python src/manage.py purge_recycle_bin            # respeta AUTO_PURGE_RECYCLE_BIN
python src/manage.py purge_recycle_bin --force    # fuerza con retención configurada

# Sintaxis JS propia (13 archivos, 0 fallos)
Get-ChildItem static\clinic\js\*.js | ForEach-Object { node --check $_.FullName }
node --check static\clinic-polling.js
node --check static\clinic-realtime.js

# Sync clínico de 3 sesiones (preview local 8010 con datos sintéticos)
# NODE_PATH=<playwright-bridge>/node_modules; BASE_URL=http://127.0.0.1:8010
# CHROMIUM_PATH=<chromium>/chrome.exe; QA_PDF_PATH=<pdf>; QA_SYNC_OUT=<json>
node scripts\verify_multisession_sync.cjs

# Benchmark de polling
node scripts\benchmark_polling.mjs

# Smoke Windows 7 (Chromium 109.0.5414.46 vía Playwright 1.29.2)
# PLAYWRIGHT_BROWSERS_PATH=<espiro-pw129-browsers> node <smoke.cjs>
```

### B. Variables de entorno relevantes

| Variable | Default / valor | Uso |
|---|---|---|
| `CLINIC_ANALYSIS_MODE` | `sync` | `sync` analiza en el request; `queue` encola para worker |
| `CLINIC_ANALYSIS_STALE_MINUTES` | `15` | Minutos para considerar caído un trabajo `running`; requiere migración 0025 |
| `CLINIC_SPECULATION_RULES` | `false` | Default apagado: no emite Speculation Rules ni fallback de prefetch; `true` activa ambos |
| `CLINIC_REALTIME_ENABLED` / `CLINIC_REALTIME_*` | `false` / vacías | Realtime opcional; apagado por defecto |
| `ROLE_SESSION_PASSWORD` | `123` (sin cambios) | Contraseña compartida de puestos; no modificar sin pedido |
| `CLINIC_CLIENT_VERSION` | `VERCEL_GIT_COMMIT_SHA` o `local-dev` | Cache-busting de estáticos |
| `REDIS_URL` / `UPSTASH_REDIS_URL` | vacías | Caché compartida para rate limiting multi-instancia |
| `RECYCLE_BIN_RETENTION_DAYS` | `30` | Días de retención de papelera |
| `AUTO_PURGE_RECYCLE_BIN` | `False` | Purga automática apagada por defecto |
| `REQUIRE_DATABASE` | activo en producción | Falla al iniciar si falta PostgreSQL/Supabase completo |
| `USE_SUPABASE_STORAGE` / `REQUIRE_SUPABASE_STORAGE` | según entorno | Storage de adjuntos; evitar `/tmp` efímero |
| `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS` | según despliegue | Seguridad de hosts/CSRF |
| `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` | según producción | Cookies/HTTPS |

### C. Evidencia y artefactos locales (temporales, no en repo)

- Benchmarks: `$env:TEMP\espiro_bench_{old,new}.json`, `$env:TEMP\espiro_measure_{old,new,off}.json`, `$env:TEMP\espiro_prefetch_{old,new,new_nav,off}.json`, `$env:TEMP\opencode\metrics_summary.txt`.
- Interacciones: `$env:TEMP\espiro_interactions.json`, `$env:TEMP\espiro_extra_interactions.json`.
- Cola/OCR: `$env:TEMP\espiro_analysis_bench.json`, `$env:TEMP\espiro_analysis_bench.log`.
- Permisos: `$env:TEMP\espiro_role_{anonymous,secretaria,medico,espirometro,admin_qa}.json`.
- Validación: `$env:TEMP\espiro_final_suite_312.log`, `$env:TEMP\espiro_migrate_0025.log`, `$env:TEMP\espiro_pg_*.log`.
- Sync clínico y polling: `$env:TEMP\espiro_multisession_sync.json`, `$env:TEMP\espiro_bench_polling_final.log`.
- Windows 7 runtime Chromium 109: `$env:TEMP\espiro_win7_chromium109_smoke.json`, `$env:TEMP\opencode\espiro_win7_smoke.cjs`; Playwright 1.29.2 en `$env:TEMP\espiro-pw129`, browsers en `$env:TEMP\espiro-pw129-browsers` (Chromium 109.0.5414.46, build v1041).
- Producción: `$env:TEMP\espiro_prod_audit.json`; tamaños de bundle: medición local (sección 6.6).
- Preview local: `http://127.0.0.1:8010` (PID `$env:TEMP\espiro_preview_final.pid`), DB runtime `$env:TEMP\espiro_preview\dev.sqlite3`, seed limpio `$env:TEMP\espiro_preview_seed.sqlite3`; PostgreSQL aislado contenedor `espiro-migrate-pg-20261216` en `127.0.0.1:55432`.
- Scripts de benchmark/QA: `$env:TEMP\opencode\analysis_bench.py`, `role_matrix_one.py`, `espiro_extra_interactions.py`, `aggregate_metrics.py`, `espiro_browser_bench.py`, `espiro_cdp.py`, `espiro_win7_smoke.cjs`.

### D. Glosario breve

- **p50/p95:** percentil 50 (mediana) y 95 de tiempos de respuesta.
- **DCL / load / LCP:** `DOMContentLoaded`, evento `load` y Largest Contentful Paint.
- **TTFB:** tiempo hasta el primer byte.
- **CSP nonce:** token aleatorio por request que autoriza solo scripts inline concretos.
- **Delegación de eventos:** un único listener en un ancestro común atiende eventos de muchos hijos.
- **Prefetch / Speculation Rules:** precarga especulativa de navegación del navegador.
- **Backoff exponencial:** espera creciente entre reintentos (30, 60, 120, 240, 300 s).
- **Idempotencia:** propiedad de que reintentar la misma operación no duplica efectos.
