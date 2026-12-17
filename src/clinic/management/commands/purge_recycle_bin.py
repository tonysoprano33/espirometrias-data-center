from django.core.management.base import BaseCommand

from clinic.views.common import purge_expired_recycle_bin


class Command(BaseCommand):
    help = (
        "Purga elementos de papelera con mayor antiguedad que RECYCLE_BIN_RETENTION_DAYS. "
        "Respeta AUTO_PURGE_RECYCLE_BIN salvo que se pase --force."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Ejecutar la purga aunque AUTO_PURGE_RECYCLE_BIN este desactivado.",
        )

    def handle(self, *args, **options):
        if not options["force"]:
            from django.conf import settings

            if not getattr(settings, "AUTO_PURGE_RECYCLE_BIN", False):
                self.stdout.write(
                    "Purga automatica desactivada (AUTO_PURGE_RECYCLE_BIN=False). "
                    "Use --force para ejecutarla manualmente."
                )
                return
        counts = purge_expired_recycle_bin(force=options["force"])
        self.stdout.write(
            self.style.SUCCESS(
                f"Papelera purgada: atenciones={counts['encounters']}, pacientes={counts['patients']}"
            )
        )
