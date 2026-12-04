-- Apply only after registering the Django issuer as an external JWT/OIDC provider
-- in the Supabase project and reviewing the issuer URL and signing key.
-- These private broadcast channels contain invalidation-only events.

create policy "clinic agenda authorized subscribers"
on realtime.messages
for select
to authenticated
using (
  extension = 'broadcast'
  and realtime.topic() = 'clinic:agenda'
  and coalesce((auth.jwt() ->> 'clinic_agenda')::boolean, false)
);

create policy "clinic review authorized subscribers"
on realtime.messages
for select
to authenticated
using (
  extension = 'broadcast'
  and realtime.topic() = 'clinic:review-queue'
  and coalesce((auth.jwt() ->> 'clinic_review')::boolean, false)
);
