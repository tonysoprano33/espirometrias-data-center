import time

from django.core.management.base import BaseCommand

from clinic.analysis_queue import get_analysis_queue_stats, process_pending_analysis_jobs


class Command(BaseCommand):
    help = (
        "Procesa trabajos pendientes de lectura automatica de PDF/fotos (OCR/PDF). "
        "Usar --loop como worker de larga duracion o sin --loop desde cron."
    )

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=20, help="Cantidad maxima de trabajos por ciclo.")
        parser.add_argument("--loop", action="store_true", help="Quedarse corriendo y procesar continuamente.")
        parser.add_argument("--sleep", type=float, default=5.0, help="Segundos entre ciclos en modo --loop.")
        parser.add_argument("--worker-id", default="", help="Identificador del worker para trazabilidad.")

    def _run_once(self, limit, worker_id):
        result = process_pending_analysis_jobs(limit=limit, worker_id=worker_id)
        if result["processed"] or result["requeued"] or result["expired"]:
            self.stdout.write(
                self.style.SUCCESS(
                    "Lecturas procesadas: {processed} (ok={succeeded}, fallidas={failed}); "
                    "reenviadas={requeued}; vencidas={expired}".format(**result)
                )
            )
        return result

    def handle(self, *args, **options):
        limit = max(1, int(options["limit"]))
        worker_id = options["worker_id"]
        if options["loop"]:
            self.stdout.write("Worker de lectura automatica iniciado (Ctrl+C para detener).")
            try:
                while True:
                    self._run_once(limit, worker_id)
                    time.sleep(max(0.5, float(options["sleep"])))
            except KeyboardInterrupt:
                self.stdout.write("Worker de lectura automatica detenido.")
            return

        result = self._run_once(limit, worker_id)
        stats = get_analysis_queue_stats()
        self.stdout.write(
            "Cola: pendientes={pending}, corriendo={running}, completados={done}, fallidos={failed}".format(
                **stats
            )
        )
        if not result["processed"] and not result["requeued"] and not result["expired"]:
            self.stdout.write("No habia lecturas pendientes.")
