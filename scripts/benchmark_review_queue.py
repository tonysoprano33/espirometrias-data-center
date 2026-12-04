"""Compare Django's authenticated queue endpoints with synthetic SQLite records.

Run this script with --project pointing at each checkout to compare. Results
report local Python process CPU and elapsed time, not Vercel-billed CPU.
"""

import argparse
from datetime import date, time, timedelta
import json
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
import tracemalloc


def measure(client, url, repetitions):
    from django.db import connection

    def fetch():
        response = client.get(url)
        if response.status_code != 200:
            raise RuntimeError(f"{url}: HTTP {response.status_code}")
        return response

    fetch()
    elapsed = []
    cpu = []
    for _ in range(repetitions):
        started = perf_counter()
        cpu_started = process_time()
        fetch()
        cpu.append((process_time() - cpu_started) * 1000)
        elapsed.append((perf_counter() - started) * 1000)

    queries = 0

    def count_query(execute, sql, params, many, context):
        nonlocal queries
        queries += 1
        return execute(sql, params, many, context)

    with connection.execute_wrapper(count_query):
        response = fetch()
    tracemalloc.start()
    try:
        fetch()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return {
        "requests": repetitions,
        "elapsed_p50_ms": round(median(elapsed), 3),
        "elapsed_p95_ms": round(sorted(elapsed)[(95 * len(elapsed) + 99) // 100 - 1], 3),
        "cpu_p50_ms": round(median(cpu), 3),
        "cpu_total_ms": round(sum(cpu), 3),
        "sql_queries": queries,
        "response_bytes": len(response.content),
        "peak_python_kib": round(peak / 1024, 1),
    }


def run(project, repetitions, daily_encounters, history_days, report_versions, scenario):
    sys.path.insert(0, str(project / "src"))
    os.environ["FORCE_LOCAL_QA"] = "True"
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    # Override the actual database before Django opens any connection, including
    # when a checkout has its own .env files.
    from django.conf import settings

    settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.db"
    settings.AUTO_PURGE_RECYCLE_BIN = False
    settings.DEBUG = False

    import django

    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.core.management import call_command
    from django.test import Client
    from django.urls import reverse
    from django.utils import timezone

    call_command("migrate", verbosity=0)
    from clinic.models import Attachment, AttachmentKind, Encounter, EncounterStatus, GeneratedReport, Patient, ReportType

    user = get_user_model().objects.create_user(username="synthetic-review-benchmark")
    user.user_permissions.add(Permission.objects.get(content_type__app_label="clinic", codename="review_medically"))
    client = Client()
    client.force_login(user)
    today = timezone.localdate()
    for day_index in range(history_days + 1):
        patients = Patient.objects.bulk_create([
            Patient(
                full_name=f"SYNTHETIC {day_index:03d} {index:03d}",
                dni=str(90000000 + day_index * daily_encounters + index),
            )
            for index in range(daily_encounters)
        ])
        encounters = Encounter.objects.bulk_create([
            Encounter(
                patient=patient,
                encounter_date=today - timedelta(days=day_index),
                encounter_time=time(9 + index // 60 % 8, index % 60),
                attended=index % 5 != 4,
                status=EncounterStatus.CARGADA if index % 5 < 2 else EncounterStatus.REVISADA,
            )
            for index, patient in enumerate(patients)
        ])
        Attachment.objects.bulk_create([
            Attachment(encounter=encounter, file_kind=kind, original_name="synthetic", file="synthetic")
            for encounter in encounters
            for kind in (AttachmentKind.PDF_RESULTADO, AttachmentKind.INFORME_DOCX, AttachmentKind.INFORME_PDF)
        ])
        if day_index == 0:
            current_id = encounters[0].pk
            report_files = Attachment.objects.bulk_create([
                Attachment(encounter=encounter, file_kind=AttachmentKind.INFORME_DOCX,
                           original_name=f"synthetic-{report_type}.docx", file="synthetic")
                for encounter in encounters if encounter.status == EncounterStatus.REVISADA
                for report_type in (ReportType.COMPLETO, ReportType.MUTUAL)
                for _ in range(report_versions)
            ])
            GeneratedReport.objects.bulk_create([
                GeneratedReport(
                    encounter_id=report_file.encounter_id,
                    report_type=ReportType.COMPLETO if "Completo" in report_file.original_name else ReportType.MUTUAL,
                    attachment=report_file,
                )
                for report_file in report_files
            ])

    review_list = reverse("clinic:doctor_review_list")
    urls = {
        "queue_state": reverse("clinic:doctor_review_queue_state", args=[current_id]),
        "review_search": f"{review_list}?q=SYNTHETIC+000+000",
        "agenda_state": reverse("clinic:dashboard_rows_state"),
    }
    result = {
        "daily_encounters": daily_encounters,
        "history_days": history_days,
        "attachments_per_encounter": 3,
        "report_versions_per_type_today": report_versions,
    }
    for name, url in urls.items():
        if scenario in ("all", name):
            result[name] = measure(client, url, repetitions)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--repetitions", type=int, default=50)
    parser.add_argument("--daily-encounters", type=int, default=60)
    parser.add_argument("--history-days", type=int, default=20)
    parser.add_argument("--report-versions", type=int, default=0)
    parser.add_argument("--scenario", choices=["all", "queue_state", "review_search", "agenda_state"], default="all")
    args = parser.parse_args()
    if min(args.repetitions, args.daily_encounters) < 1 or min(args.history_days, args.report_versions) < 0:
        parser.error("Use positive repetitions and daily encounters, with non-negative history days.")
    with TemporaryDirectory(prefix="espiro-queue-bench-") as runtime:
        os.environ["APP_RUNTIME_DIR"] = runtime
        result = run(
            args.project.resolve(), args.repetitions, args.daily_encounters, args.history_days,
            args.report_versions, args.scenario,
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
