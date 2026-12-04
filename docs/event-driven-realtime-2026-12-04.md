# Actualizaciones por eventos y consumo en reposo

4 de diciembre de 2026 · Rama `codex/espiro-event-driven-realtime` · Producción observada: `13e4926`

## Estado

El cambio está preparado localmente y `CLINIC_REALTIME_ENABLED` queda apagado por defecto. No se cambió la base de datos, no se alteraron datos clínicos y no se habilitó ni desplegó Realtime. Supabase Realtime Broadcast es la opción con mejor encaje, pero todavía requiere configurar y comprobar un emisor OIDC externo en el proyecto, las políticas privadas y el flujo completo en una preview aislada. Hasta entonces, la agenda y la revisión usan el polling de respaldo: la cola se pausa tras cinco minutos sin actividad por defecto; **Mantener cola en vivo** la consulta cada minuto mientras la pestaña permanece visible. Las pestañas ocultas siempre se suspenden.

## Arquitectura observada

- Django WSGI atiende la aplicación en una función Python de Vercel, en `cle1`. Una ruta catch-all envía páginas y APIs a esa función.
- La agenda obtiene filas mediante `/agenda/estado/` cada 15 segundos. Revisión médica consulta su cola cada 60 segundos. El estado de Revisión médica ya pausa tras cinco minutos sin actividad en producción desde `13e4926`; la agenda todavía no tenía esa pausa.
- Supabase `Mediapp` existe en `sa-east-1`, pero no contiene las tablas de Django revisadas. La app usa su URL/clave para Storage; no se migró la base de datos ni se propuso Postgres Changes sobre ese proyecto.
- Las dos consultas devuelven estado autorizado por Django. El broadcast propuesto lleva solo `{version: 1}` y nunca nombres, DNI, diagnósticos ni resultados.

## Métricas de producción observadas

En el panel de Vercel, con ventana de 12 horas observada el 4 de diciembre:

| Métrica | Lectura | Alcance |
|---|---:|---|
| Invocaciones | 809 | Todas las funciones del proyecto |
| CPU activa P75 | 135 ms | Percentil por invocación; no es CPU total ni promedio |
| Errores | 0% | Ventana del panel |
| Memoria media | 195 MB / 2,05 GB | Ventana del panel |
| Cold starts | 88,5% | Incide en latencia inicial, no significa CPU de pestañas inactivas |

El panel marca las cifras de duración media/P95 como datos de demostración y no entrega una suma fiable de CPU en el plan actual. No se puede multiplicar el P75 por 20 horas y llamarlo consumo medido. Las reglas de Vercel facturan CPU activa mientras se ejecuta código, no el tiempo de red ni el intervalo entre XHR. En una consulta posterior al Ctrl+F5, los logs retenidos cubrían cerca de 50 minutos: no mostraron GET a la cola de revisión en ese intervalo, sí una carga del informe y su POST de vista previa. La agenda todavía tenía GET a `/agenda/estado/` durante la muestra. Los logs de Hobby solo conservan una ventana corta y no identifican una estación por usuario; esto verifica rutas y cadencias observadas, no la identidad de una computadora ni todo el día anterior.

## Transportes evaluados

| Opción | Eficiencia | Latencia | Seguridad para este caso | Complejidad | Costo/cuota | Decisión |
|---|---:|---:|---:|---:|---:|---|
| Supabase Broadcast privado | 9 | 9 | 8 | 6 | 9 | Preferida, condicionada a validar OIDC y RLS en preview |
| Supabase Postgres Changes | 9 | 9 | 7 | 7 | 8 | No encaja: las tablas clínicas no están en el Postgres de ese proyecto |
| Django SSE/WebSocket en Vercel | 6 | 8 | 7 | 5 | 6 | Mantiene conexiones asociadas a funciones y límites de plataforma; no da una ventaja clara frente a Realtime administrado |
| Firebase RTDB / otro broker gratuito | 9 | 9 | 6 | 4 | 7 | Añade un proveedor, reglas y autenticación; no se incorpora otra cuota ni sistema de identidad sin validar límites y costo total |
| Polling adaptativo actual | 6 | 5 | 9 | 9 | 8 | Respaldo compatible, no la opción de reposo a largo plazo |

La documentación vigente de Supabase indica en Free 2 millones de mensajes mensuales, 200 conexiones simultáneas y límites de 100 mensajes/s y 100 uniones/s. Un Broadcast cuenta un mensaje de envío más uno por cada cliente que lo recibe. Con 10 pantallas conectadas, un cambio en una agenda consume aproximadamente 11 mensajes; no hay mensajes por inactividad, pero sí conexiones abiertas. El cálculo es orientativo: depende del número real de destinatarios y cambios. La cuota de transferencia de la función no se puede inferir de estas cifras.

## Flujo propuesto

```mermaid
sequenceDiagram
    participant D as Django / Vercel
    participant DB as Base actual
    participant S as Supabase Realtime
    participant C as Navegadores autorizados
    D->>DB: Guarda el cambio clínico
    DB-->>D: Commit confirmado
    D->>S: Broadcast privado {version: 1}
    S-->>C: state_changed sin PHI
    C->>D: GET del estado autorizado
    D-->>C: Agenda o cola según permisos Django
```

Cada petición agrupa los temas que dispararon señales Django y publica una invalidación al terminar la vista, cuando la transacción ya confirmó. Los clientes agrupan ráfagas durante 200 ms y hacen una sola lectura del estado actual; eso deduplica mensajes y cubre eventos duplicados o fuera de orden. Al reconectar o volver a una pestaña hacen una sincronización completa del endpoint autorizado. Realtime saludable no mantiene un temporizador de polling. El respaldo se activa al fallar la conexión y se apaga cuando el canal vuelve a estar suscrito.

La agenda conserva filas, filtros, formularios y scroll: el evento actualiza mediante el endpoint ya existente, que compara IDs y solo recarga si la composición de turnos cambió y no hay una edición pendiente. Revisión médica conserva su navegación y formulario.

## Seguridad y límites pendientes

- La página recibe una clave publicable y un JWT RS256 de 15 minutos; la clave privada RSA y la clave secreta de Supabase quedan solo en Django/Vercel. El JWT usa un `sub` opaco y permisos booleanos acotados a agenda y revisión.
- Realtime usa canales privados. Las políticas de `realtime.messages` limitan lectura por tópico y permiso del JWT. No se da política de escritura a clientes; Django publica con una clave solo de servidor.
- El endpoint que expone el token requiere sesión Django y genera únicamente los tópicos permitidos por los permisos actuales. Si la sesión vence, se detiene el poller y se cierra el canal.
- Las señales cubren `save` y `delete` de modelos. Un `QuerySet.update()` o SQL directo no dispara señales; el único `QuerySet.update()` de modelos clínicos que se encontró modifica el médico predeterminado y no cambia los campos visibles en los dos endpoints observados. Hay que mantener esta auditoría al añadir escrituras nuevas.
- La suscripción global por rol puede notificar a todos los profesionales autorizados del mismo consultorio. El evento no contiene información clínica, y la lectura se vuelve a autorizar por Django. Si en el futuro se separan consultorios o permisos por médico, habrá que particionar tópicos antes de habilitarlo.
- La revocación de permisos de una sesión conectada puede tardar hasta que se renueve el JWT (15 minutos) o se cierre la página. Los payloads son solo invalidaciones; el endpoint de datos sigue validando Django en cada lectura. Validar en preview que Supabase reevalúa el canal al renovar el JWT.
- Una página cargada antes de un despliegue conserva su JavaScript. Ctrl+F5 vuelve a pedir el HTML y los scripts, pero el servidor no puede reemplazar código ya cargado en una pestaña. La versión nueva compara cabeceras y ofrece un botón para actualizar; una versión muy antigua puede no conocer ese mecanismo. Las métricas actuales no atribuyen una petición a una computadora.

## Pruebas y benchmark

La suite Django completa pasó con 194 tests; los seis tests de Realtime también pasan. No hubo cambios de esquema y `makemigrations --check --dry-run` no encontró migraciones pendientes.

Los harnesses Chromium locales pasan el ciclo de vida de polling y el transporte Realtime simulado: suspensión tras cinco minutos visibles sin interacción con el modo por defecto, actualizaciones cada minuto sin interacción con “Mantener cola en vivo”, cero tráfico cuando la pestaña está oculta, una sincronización al volver, cancelación de una lectura pendiente al ocultar, agrupación de cuatro notificaciones en una lectura, fallback/reconexión, sesión vencida, 403 y versión incompatible. El fanout sintético estima 2/3/6/11 mensajes por evento para 1/2/5/10 clientes. Esas cifras aplican la fórmula de facturación documentada; no son lecturas de facturación reales ni una entrega de Realtime en Supabase.

Con 60 turnos sintéticos, 120 GET de `/agenda/estado/` dieron p50/p95 de CPU local de 15.625/15.625 ms, 5 consultas SQL y 100.366 bytes por respuesta. Es una medición local del endpoint, no CPU facturada por Vercel. En el flujo clínico sintético de 21 días y 60 turnos diarios, el dashboard tuvo p50 de 70.661 ms y ~1,32 MB de respuesta; generación de informe, 23.141 ms de p50; la importación de PDF de texto, 10.657 ms de p50. Esos otros flujos se midieron para vigilar regresiones, no fueron modificados por este trabajo.

En una medición Chromium real de 15 minutos, una pestaña visible sin interacción consultó la agenda 61 veces con `97d55c1`, 60 veces con producción `13e4926` y 20 veces con esta rama. En la rama, las 20 consultas ocurrieron durante los primeros cinco minutos; no hubo más durante los siguientes diez. La cola de revisión por defecto hizo 15, 3 y 3 consultas respectivamente; en producción y en la rama se detuvo tras cinco minutos. En todas las versiones, las pestañas ocultas hicieron cero solicitudes y al mostrarlas volvieron con una actualización inmediata.

Proyección de requests de estado para una pestaña de agenda abierta y sin actividad. La proyección conserva la tasa observada de 15 minutos para los clientes que siguen consultando y el total de 20 para la rama, que se pausa tras cinco minutos. Suma aparte el posible request inicial de carga si quedó fuera de la ventana medida.

| Tiempo abierto | Anterior `97d55c1` | Producción `13e4926` | Rama actual |
|---|---:|---:|---:|
| 1 hora | 244 | 240 | 20 |
| 8 horas | 1.952 | 1.920 | 20 |
| 24 horas | 5.856 | 5.760 | 20 |
| 72 horas | 17.568 | 17.280 | 20 |
| 30 días | 175.680 | 172.800 | 20 |

Para revisión médica por defecto, la rama y producción sumaron 3 requests de cola en los primeros cinco minutos y cero después; el contador queda en 3 para las ventanas de 1/8/24/72 horas y 30 días, aparte de la sincronización inicial. Si se activa **Mantener cola en vivo**, el modo consulta cada minuto mientras la pestaña siga visible incluso sin actividad; al ocultarla se pausa y sincroniza al volver. Estos son conteos de solicitudes simulados en Chromium, no CPU facturada por Vercel ni tráfico de Supabase real.

## Activación futura y reversión

1. Crear una clave RSA de 2048 bits o mayor fuera del repositorio y publicar solo su clave pública mediante JWKS.
2. Configurar el issuer HTTPS como proveedor externo compatible en Supabase; comprobar que Supabase puede leer el documento OIDC y JWKS públicos en el dominio productivo.
3. En una preview, aplicar `docs/supabase-clinic-realtime-policies.sql`, apagar `Allow public access`, y añadir las variables de `.env.example` en Preview solamente.
4. Probar roles secretaria, médico y espirometrista, permisos revocados, sesión vencida y el fallback con Supabase inaccesible. Comparar Vercel y cuota Realtime antes de activar producción.
5. Activar `CLINIC_REALTIME_ENABLED=true` únicamente después de esas mediciones y autorización explícita. Para volver atrás, apagar ese flag; el siguiente render usa polling adaptativo y no requiere revertir datos ni esquema.

## Fuentes oficiales

- [Supabase Realtime Authorization](https://supabase.com/docs/guides/realtime/authorization)
- [Supabase Broadcast y REST API](https://supabase.com/docs/guides/realtime/broadcast)
- [Supabase Realtime limits](https://supabase.com/docs/guides/realtime/limits)
- [Supabase Realtime pricing](https://supabase.com/docs/guides/realtime/pricing)
- [Supabase usage: Realtime messages](https://supabase.com/docs/guides/platform/manage-your-usage/realtime-messages)
- [Supabase custom OIDC provider](https://supabase.com/docs/guides/auth/third-party/custom-oidc)
- [Vercel Functions usage and pricing](https://vercel.com/docs/functions/usage-and-pricing)
- [Vercel runtime logs](https://vercel.com/docs/logs/runtime)
