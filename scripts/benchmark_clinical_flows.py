"""Measure authenticated Django requests with disposable synthetic records and storage.

Run the same script with --project pointing at each checkout. CPU is local Python
process time, SQL includes authentication, and response bytes exclude compression.
The first request per route is measured separately from subsequent requests.
"""

import argparse
from datetime import time, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import platform
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
import tracemalloc


def measure(request_for, repetitions, verify):
    from django.db import connection

    def timed(request):
        start = perf_counter()
        start_cpu = process_time()
        response = request()
        elapsed_ms = (perf_counter() - start) * 1000
        cpu_ms = (process_time() - start_cpu) * 1000
        verify(response)
        return elapsed_ms, cpu_ms

    first_ms, first_cpu_ms = timed(request_for(0))
    samples = [timed(request_for(index)) for index in range(1, repetitions + 1)]
    elapsed, cpu = zip(*samples)
    queries = 0

    def count_query(execute, sql, params, many, context):
        nonlocal queries
        queries += 1
        return execute(sql, params, many, context)

    request = request_for(repetitions + 1)
    with connection.execute_wrapper(count_query):
        response = request()
    verify(response)

    request = request_for(repetitions + 2)
    tracemalloc.start()
    try:
        traced_response = request()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    verify(traced_response)
    p95_index = (95 * len(elapsed) + 99) // 100 - 1
    return {
        "warm_requests": repetitions,
        "first_ms": round(first_ms, 3),
        "first_cpu_ms": round(first_cpu_ms, 3),
        "warm_p50_ms": round(median(elapsed), 3),
        "warm_p95_ms": round(sorted(elapsed)[p95_index], 3),
        "warm_cpu_p50_ms": round(median(cpu), 3),
        "warm_cpu_total_ms": round(sum(cpu), 3),
        "sql_queries": queries,
        "response_bytes": len(response.content),
        "peak_python_kib": round(peak / 1024, 1),
    }


def spirometry_text(patient_no):
    return [
        f"Cod. paciente {patient_no}",
        "Apellido PRUEBA",
        "Nom. SINTETICA",
        "Edad 40",
        "Genero Femenino",
        "FVC 2.50 3.20 1.80 56",
        "FEV1 1.80 2.60 1.00 38",
        "FEV1/FVC 70 81 55",
    ]


def text_pdf(lines):
    # Use one PDF text object per synthetic line so the production extractor
    # handles this fixture without an OCR dependency for the vector PDF scenario.
    body = "\n".join(f"BT /F1 18 Tf 45 {740-index*32} Td ({line}) Tj ET" for index, line in enumerate(lines)).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(body)).encode("ascii") + b" >>\nstream\n" + body + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        output.extend(f"{offset:010} 00000 n \n".encode("ascii"))
    output.extend(f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(output)


def scanned_pdf(lines):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 650), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=29)
    for index, line in enumerate(lines):
        draw.text((50, 45 + index * 61), line, fill="black", font=font)
    pdf = BytesIO()
    image.save(pdf, format="PDF", resolution=130)
    return pdf.getvalue()


def run(project, repetitions, daily_encounters, history_days, scan_repetitions, runtime):
    sys.path.insert(0, str(project / "src"))
    os.environ["FORCE_LOCAL_QA"] = "True"
    os.environ["APP_RUNTIME_DIR"] = runtime
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"

    from django.conf import settings

    settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
    settings.STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
    }
    settings.MEDIA_ROOT = Path(runtime) / "media"
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.SECURE_SSL_REDIRECT = False
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.db"
    settings.AUTO_PURGE_RECYCLE_BIN = False
    settings.DEBUG = False

    import django

    boot_start = perf_counter()
    django.setup()
    setup_ms = (perf_counter() - boot_start) * 1000

    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.core.management import call_command
    from django.test import Client
    from django.urls import reverse
    from django.utils import timezone

    from clinic.models import Encounter, EncounterStatus, Patient, RespiratoryPattern, SpirometryResult, StudyType, VitalSigns

    call_command("migrate", verbosity=0)
    user = get_user_model().objects.create_user(username="synthetic-flow-benchmark")
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label="clinic", codename__in=["manage_agenda", "review_medically"]))
    client = Client()
    client.force_login(user)
    today = timezone.localdate()
    for day_index in range(history_days + 1):
        patients = Patient.objects.bulk_create([
            Patient(full_name=f"SINTETICA {day_index:03d} {index:03d}", dni=str(90000000 + day_index * daily_encounters + index))
            for index in range(daily_encounters)
        ])
        encounters = Encounter.objects.bulk_create([
            Encounter(patient=patient, encounter_date=today - timedelta(days=day_index), encounter_time=time(9 + index // 60 % 8, index % 60), study_type=StudyType.ESPIROMETRIA, attended=True)
            for index, patient in enumerate(patients)
        ])
        SpirometryResult.objects.bulk_create([
            SpirometryResult(encounter=encounter, respiratory_pattern=RespiratoryPattern.NORMAL)
            for encounter in encounters
        ])
        VitalSigns.objects.bulk_create([VitalSigns(encounter=encounter, so2_rest=97, fc_rest=70) for encounter in encounters])
        if day_index == 0:
            navigation_id = encounters[0].pk

    def expect_ok(response):
        if response.status_code != 200:
            raise RuntimeError(f"Unexpected HTTP {response.status_code}")

    def get_request(url, params=None):
        return lambda _: lambda: client.get(url, params)

    results = {
        "python": platform.python_version(),
        "django": django.get_version(),
        "django_setup_ms": round(setup_ms, 3),
        "daily_encounters": daily_encounters,
        "history_days": history_days,
        "dashboard": measure(get_request(reverse("clinic:dashboard")), repetitions, expect_ok),
        "patient_list": measure(get_request(reverse("clinic:patient_list")), repetitions, expect_ok),
        "encounter_detail": measure(get_request(reverse("clinic:encounter_detail", args=[navigation_id])), repetitions, expect_ok),
    }

    def expect_search(response, expected_total):
        expect_ok(response)
        payload = response.json()
        if payload.get("total") != expected_total or not payload.get("rows"):
            raise RuntimeError("Search did not return expected synthetic records")

    search_url = reverse("clinic:patient_search_api")
    results["patient_search"] = measure(get_request(search_url, {"q": "90.000.000"}), repetitions, lambda response: expect_search(response, 1))
    results["study_search"] = measure(get_request(search_url, {"q": "Normal"}), repetitions, lambda response: expect_search(response, daily_encounters * (history_days + 1)))

    def report_request(index):
        patient = Patient.objects.create(full_name="INFORME SINTETICO", dni=str(99000000 + index))
        encounter = Encounter.objects.create(patient=patient, encounter_date=today, study_type=StudyType.ESPIROMETRIA, attended=True, status=EncounterStatus.REVISADA)
        SpirometryResult.objects.create(encounter=encounter, respiratory_pattern=RespiratoryPattern.NORMAL)
        VitalSigns.objects.create(encounter=encounter, so2_rest=97, fc_rest=70)
        url = reverse("clinic:patient_report_generate_api", args=[patient.pk, encounter.pk])
        return lambda: client.post(url, {"scope": "complete", "confirm_inconsistencies": True}, content_type="application/json")

    def expect_report(response):
        expect_ok(response)
        if response.json().get("generated_count") != 1:
            raise RuntimeError("Report endpoint did not generate the expected DOCX")

    results["report_generation"] = measure(report_request, repetitions, expect_report)

    def upload_request(build_pdf, start_no):
        def request_for(index):
            patient_no = str(start_no + index)
            patient = Patient.objects.create(full_name="PRUEBA, SINTETICA", dni=patient_no, patient_code=patient_no)
            encounter = Encounter.objects.create(patient=patient, encounter_date=today, study_type=StudyType.ESPIROMETRIA)
            url = reverse("clinic:doctor_review_upload_api", args=[encounter.pk])
            pdf = SimpleUploadedFile("synthetic.pdf", build_pdf(spirometry_text(patient_no)), content_type="application/pdf")
            return lambda: client.post(url, {"pdf_file": pdf})

        return request_for

    def expect_ocr(response):
        expect_ok(response)
        if response.json()["file_status"]["key"] != "detected":
            raise RuntimeError("Upload endpoint did not detect data in the synthetic spirometry")

    results["spirometry_text_pdf"] = measure(upload_request(text_pdf, 98000000), repetitions, expect_ocr)
    if scan_repetitions:
        results["spirometry_scanned_pdf"] = measure(upload_request(scanned_pdf, 97000000), scan_repetitions, expect_ocr)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--repetitions", type=int, default=20)
    parser.add_argument("--daily-encounters", type=int, default=60)
    parser.add_argument("--history-days", type=int, default=20)
    parser.add_argument("--scan-repetitions", type=int, default=0)
    args = parser.parse_args()
    if min(args.repetitions, args.daily_encounters) < 1 or min(args.history_days, args.scan_repetitions) < 0:
        parser.error("Use positive repetitions and daily encounters, with nonnegative days and scan repetitions.")
    with TemporaryDirectory(prefix="espiro-flow-bench-") as runtime:
        results = run(args.project.resolve(), args.repetitions, args.daily_encounters, args.history_days, args.scan_repetitions, runtime)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
