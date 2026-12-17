# Preview Next.js aislado — CONGELADO (2026-12-16)

> **Decision vigente:** la aplicacion Django de `src/` es el frontend y backend
> oficial de Clinica Espiro. Este directorio `frontend-next/` queda **congelado**
> como maqueta historica de la propuesta de migracion a Next.js + Supabase: no se
> despliega, no recibe funcionalidad nueva y no es la fuente de verdad clinica.
> No borrar sin aprobacion explicita del cliente; se conserva como referencia de
> la evaluacion tecnica (ver `docs/AUDIT-2026-12-16.md` y `MIGRATION_PLAN.md`).

## Estado

- Sin trafico de produccion ni conexion con la base clinica real.
- No se agregan reglas clinicas, pantallas ni endpoints nuevos aqui.
- Los endpoints JSON legacy de Django usados por esta maqueta se mantienen solo
  por compatibilidad y no definen el roadmap del producto.
- Cualquier reactivacion requiere una decision explicita, presupuesto, pruebas
  de contrato y plan de corte; no se hace de forma incremental silenciosa.

## Desarrollo local (solo si se autoriza reactivar la maqueta)

1. Copiar `.env.example` como `.env.local` y completar solo las variables
   publicas del proyecto Supabase de **staging**.
2. Aplicar `supabase/migrations/20260728_0001_foundation_auth.sql` en staging.
3. Crear una cuenta de prueba en Supabase Auth y activar/asignar su perfil.
4. Ejecutar `npm install` y `npm run dev` dentro de `frontend-next`.
5. Abrir `http://127.0.0.1:3000`.

No agregar claves secretas (`service_role`/`sb_secret`) a este frontend ni a
variables `NEXT_PUBLIC_*`.
