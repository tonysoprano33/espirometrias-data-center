import shutil
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_migrate
from django.dispatch import receiver

from django.db.models.signals import post_save

from .models import (
    Attachment,
    Encounter,
    EncounterEvent,
    GeneratedReport,
    Patient,
    ReferringPhysician,
    SpirometryResult,
    VitalSigns,
    WalkTest,
)
from .realtime import AGENDA_TOPIC, REVIEW_TOPIC, queue_invalidation
from .roles import provision_role_session_accounts


REALTIME_TOPICS_BY_MODEL = {
    Patient: (AGENDA_TOPIC, REVIEW_TOPIC),
    Encounter: (AGENDA_TOPIC, REVIEW_TOPIC),
    Attachment: (AGENDA_TOPIC, REVIEW_TOPIC),
    GeneratedReport: (AGENDA_TOPIC, REVIEW_TOPIC),
    SpirometryResult: (AGENDA_TOPIC, REVIEW_TOPIC),
    EncounterEvent: (REVIEW_TOPIC,),
    ReferringPhysician: (AGENDA_TOPIC,),
    VitalSigns: (AGENDA_TOPIC,),
    WalkTest: (AGENDA_TOPIC,),
}


def broadcast_clinic_model_change(sender, instance, raw=False, **kwargs):
    if raw:
        return
    for topic in REALTIME_TOPICS_BY_MODEL.get(sender, ()):
        queue_invalidation(topic)


for realtime_model in REALTIME_TOPICS_BY_MODEL:
    post_save.connect(
        broadcast_clinic_model_change,
        sender=realtime_model,
        weak=False,
        dispatch_uid=f"clinic.realtime.save.{realtime_model._meta.label_lower}",
    )
    post_delete.connect(
        broadcast_clinic_model_change,
        sender=realtime_model,
        weak=False,
        dispatch_uid=f"clinic.realtime.delete.{realtime_model._meta.label_lower}",
    )


@receiver(post_delete, sender=Attachment)
def delete_attachment_storage_object(sender, instance, **kwargs):
    file_field = getattr(instance, "file", None)
    file_name = str(getattr(file_field, "name", "") or "")
    storage = getattr(file_field, "storage", None)
    attachment_id = instance.pk

    def cleanup():
        if storage and file_name:
            try:
                storage.delete(file_name)
            except Exception:
                pass
        if attachment_id:
            preview_dir = Path(settings.MEDIA_ROOT) / "previews" / f"attachment_{attachment_id}"
            shutil.rmtree(preview_dir, ignore_errors=True)

    transaction.on_commit(cleanup)


@receiver(post_migrate)
def provision_role_sessions_after_migration(sender, **kwargs):
    if sender.label == "clinic":
        provision_role_session_accounts()
