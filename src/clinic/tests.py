from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import zipfile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from docx import Document
from PIL import Image
import pypdfium2 as pdfium
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from .forms import DrappImportForm, parse_result_code, validate_clinical_upload
from .models import Attachment, AttachmentKind, CoverageType, Encounter, EncounterStatus, GeneratedReport, Patient, ReferringPhysician, ReportType, SpirometryResult, StudyType, VitalSigns, WalkTest, attachment_upload_to, safe_attachment_filename
from .pdf_intake import (
    build_analysis_from_text,
    build_spirometry_analysis,
    build_uploaded_pdf_analysis,
    snapshot_with_computed_age,
    extract_patient_snapshot_from_text,
    extract_spirometry_numbers_from_pdf,
    extract_spirometry_numbers_from_text,
)
from .services import build_reports_for_encounter, build_walk_measurement_rows, construir_informe_espirometria, normalizar_medico
from .views import (
    build_doctor_review_queue,
    build_drapp_import_preview,
    build_operational_time_summary,
    build_pdf_preview_images,
    extract_drapp_rows_from_browser_ocr,
    extract_drapp_rows_from_ocr_lines,
    extract_drapp_rows_from_text,
    find_possible_patient_duplicates,
    format_physician_display_name,
    infer_coverage_type,
    import_drapp_rows,
    get_patient_age_value,
    purge_expired_recycle_bin,
    get_result_code_from_encounter,
    get_result_file_status,
    save_generated_report_artifacts,
    sort_dashboard_encounters,
    unique_encounters_by_patient_day,
)
from .views.drapp import (
    detect_drapp_practice_raw,
    extract_phone_and_dni_from_drapp_text,
    infer_study_type,
)
from .roles import provision_role_session_accounts


def grant_clinic_permissions(user, *codenames):
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames, content_type__app_label="clinic"))


def static_asset_text(relative_path):
    static_root = Path(__file__).resolve().parents[2] / "static"
    return (static_root / relative_path).read_text(encoding="utf-8")


def make_png_upload(name="capture.png"):
    stream = BytesIO()
    Image.new("RGB", (8, 8), color=(245, 250, 252)).save(stream, format="PNG")
    return SimpleUploadedFile(name, stream.getvalue(), content_type="image/png")


class ClinicalUploadValidationTests(SimpleTestCase):
    def test_rejects_pdf_extension_with_non_pdf_content(self):
        uploaded = SimpleUploadedFile("resultado.pdf", b"not a pdf", content_type="application/pdf")

        with self.assertRaisesMessage(ValidationError, "no es un PDF valido"):
            validate_clinical_upload(uploaded)

    def test_rejects_clinical_file_over_fifteen_megabytes(self):
        uploaded = SimpleUploadedFile(
            "resultado.pdf",
            b"%PDF-1.4\n" + (b"0" * (15 * 1024 * 1024)),
            content_type="application/pdf",
        )

        with self.assertRaisesMessage(ValidationError, "supera el limite de 15 MB"):
            validate_clinical_upload(uploaded)

    def test_drapp_screenshot_is_verified_as_a_real_image(self):
        invalid_form = DrappImportForm(files={"screenshot": SimpleUploadedFile("drapp.png", b"fake")})
        valid_form = DrappImportForm(files={"screenshot": make_png_upload()})

        self.assertFalse(invalid_form.is_valid())
        self.assertIn("imagen esta danada", invalid_form.errors["screenshot"][0])
        self.assertTrue(valid_form.is_valid(), valid_form.errors)

    def test_rejects_image_with_excessive_pixel_dimensions(self):
        uploaded = SimpleUploadedFile("drapp.png", b"fake", content_type="image/png")
        with patch("clinic.forms.Image.open") as image_open:
            image_open.return_value.size = (50_000, 50_000)
            with self.assertRaisesMessage(ValidationError, "dimensiones demasiado grandes"):
                validate_clinical_upload(uploaded)

    def test_accepts_valid_docx_upload(self):
        stream = BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
            archive.writestr("word/document.xml", "<document />")
        uploaded = SimpleUploadedFile(
            "informe.docx",
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        self.assertIs(validate_clinical_upload(uploaded, allow_documents=True), uploaded)

    def test_rejects_docx_zip_bomb_by_uncompressed_size(self):
        stream = BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
            archive.writestr("word/document.xml", "A" * 4096)
        uploaded = SimpleUploadedFile(
            "bomba.docx",
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        with patch("clinic.forms.MAX_CLINICAL_DOCUMENT_UNCOMPRESSED_BYTES", 1024):
            with self.assertRaisesMessage(ValidationError, "descomprime a un tamano demasiado grande"):
                validate_clinical_upload(uploaded, allow_documents=True)

    def test_rejects_docx_with_suspicious_compression_ratio(self):
        stream = BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
            archive.writestr("word/document.xml", "A" * 50_000)
        uploaded = SimpleUploadedFile(
            "ratio.docx",
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        with patch("clinic.forms.MAX_CLINICAL_DOCUMENT_COMPRESSION_RATIO", 2):
            with self.assertRaisesMessage(ValidationError, "compresion sospechosa"):
                validate_clinical_upload(uploaded, allow_documents=True)

    def test_rejects_docx_with_too_many_entries(self):
        stream = BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
            archive.writestr("word/document.xml", "<document />")
            archive.writestr("word/extra.xml", "<extra />")
        uploaded = SimpleUploadedFile(
            "muchos.docx",
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        with patch("clinic.forms.MAX_CLINICAL_DOCUMENT_ENTRIES", 2):
            with self.assertRaisesMessage(ValidationError, "demasiados archivos internos"):
                validate_clinical_upload(uploaded, allow_documents=True)

    def test_rejects_docx_with_path_traversal_entries(self):
        stream = BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types />")
            archive.writestr("word/document.xml", "<document />")
            archive.writestr("../evil.txt", "x")
        uploaded = SimpleUploadedFile(
            "rutas.docx",
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        with self.assertRaisesMessage(ValidationError, "rutas internas no validas"):
            validate_clinical_upload(uploaded, allow_documents=True)


class AttachmentFilenameTests(SimpleTestCase):
    def test_attachment_storage_filename_removes_spaces_and_non_ascii_characters(self):
        self.assertEqual(
            safe_attachment_filename("Espirometría ñ paciente final.pdf"),
            "Espirometria_n_paciente_final.pdf",
        )

    def test_attachment_upload_path_uses_safe_filename_but_keeps_encounter_folder(self):
        dummy_attachment = Attachment(encounter_id=123)

        self.assertEqual(
            attachment_upload_to(dummy_attachment, "resultado con ñ y espacios.pdf"),
            "encounters/123/resultado_con_n_y_espacios.pdf",
        )


class PhysicianNameFormattingTests(SimpleTestCase):
    def test_keeps_female_doctor_prefix_when_formatting_for_storage(self):
        self.assertEqual(format_physician_display_name("Dra. Maria Perez"), "DRA. Maria Perez")
        self.assertEqual(format_physician_display_name("DR.A Maria Perez"), "DRA. Maria Perez")

    def test_keeps_female_doctor_prefix_when_printing_reports(self):
        self.assertEqual(normalizar_medico("Dra. Maria Perez"), "DRA. MARIA PEREZ")
        self.assertEqual(normalizar_medico("DR.A Maria Perez"), "DRA. MARIA PEREZ")
        self.assertEqual(normalizar_medico("Dr. Juan Perez"), "DR. JUAN PEREZ")


class PatientAgeSourceTests(SimpleTestCase):
    def test_birth_date_takes_priority_over_inconsistent_reported_age(self):
        patient = Patient(birth_date=date(1970, 11, 23), age_reported=23)

        with patch("clinic.views.timezone.localdate", return_value=date(2026, 7, 13)):
            self.assertEqual(get_patient_age_value(patient), 55)


class DashboardOrderingTests(SimpleTestCase):
    def test_attended_order_precedes_pending_schedule_order(self):
        attended_first = Encounter(
            attended=True,
            attended_at=timezone.make_aware(datetime(2026, 7, 13, 15, 5)),
            encounter_time=time(15, 20),
        )
        attended_second = Encounter(
            attended=True,
            attended_at=timezone.make_aware(datetime(2026, 7, 13, 15, 10)),
            encounter_time=time(15, 0),
        )
        pending_early = Encounter(attended=False, encounter_time=time(14, 30))
        pending_late = Encounter(attended=False, encounter_time=time(16, 0))

        ordered = sort_dashboard_encounters(
            [pending_late, attended_second, pending_early, attended_first]
        )

        self.assertEqual(
            ordered,
            [attended_first, attended_second, pending_early, pending_late],
        )


class SpirometryReportTextTests(SimpleTestCase):
    def test_obstructive_pattern_uses_small_airways_text(self):
        text = construir_informe_espirometria("Obstructivo", "leve", "")

        self.assertIn("obstrucción leve", text)
        self.assertIn("pequeñas vías respiratorias aéreas", text)

    def test_mixed_pattern_uses_split_wording(self):
        text = construir_informe_espirometria("Mixto", "severa", "moderadamente severa")

        self.assertIn("patrón mixto", text)
        self.assertIn(" Restricción Moderadamente severa.", text)
        self.assertIn(" Obstrucción Severa a las pequeñas vías respiratorias aéreas.", text)
        self.assertNotIn("\n\n", text)

    def test_restrictive_pattern_keeps_general_airways_text(self):
        text = construir_informe_espirometria("Restrictivo", "", "moderada")

        self.assertIn("respiratorias", text.lower())
        self.assertNotIn("peque", text.lower())


class BronchodilatorAnalysisTests(SimpleTestCase):
    def test_uses_ers_ats_change_over_ten_percent_of_predicted(self):
        analysis = build_spirometry_analysis(
            {
                "fvc": {"lln": 0.4, "predicted": 1.0, "best": 0.5, "percent": 50, "post": 0.61, "post_percent": 61},
                "fev1": {"lln": 0.4, "predicted": 1.0, "best": 0.5, "percent": 50, "post": 0.55, "post_percent": 55},
                "fev1_fvc": {"lln": 70.0, "predicted": 80.0, "best": 100.0, "percent": 125},
            }
        )

        self.assertTrue(analysis["bronchodilator_positive"])
        self.assertIn("criterio ERS/ATS 2022", analysis["bronchodilator_reason"])
        self.assertIn("valor predicho", analysis["bronchodilator_reason"])

    def test_detects_positive_bronchodilator_response_from_post_values(self):
        analysis = build_spirometry_analysis(
            {
                "fvc": {"lln": 2.0, "predicted": 3.0, "best": 2.1, "percent": 70, "post": 2.45, "post_percent": 82, "change_percent": 17},
                "fev1": {"lln": 1.8, "predicted": 2.5, "best": 1.9, "percent": 76, "post": 2.16, "post_percent": 86, "change_percent": 14},
                "fev1_fvc": {"lln": 70.0, "predicted": 80.0, "best": 90.0, "percent": 112, "post": 92.0, "post_percent": 115, "change_percent": 2},
            }
        )

        self.assertTrue(analysis["bronchodilator_positive"])
        self.assertIn("Broncodilatador positivo", analysis["bronchodilator_reason"])

    def test_does_not_mark_positive_without_required_change(self):
        analysis = build_spirometry_analysis(
            {
                "fvc": {"lln": 2.0, "predicted": 3.0, "best": 2.1, "percent": 70, "post": 2.2, "post_percent": 73, "change_percent": 5},
                "fev1": {"lln": 1.8, "predicted": 2.5, "best": 1.9, "percent": 76, "post": 2.02, "post_percent": 80, "change_percent": 6},
                "fev1_fvc": {"lln": 70.0, "predicted": 80.0, "best": 90.0, "percent": 112, "post": 91.0, "post_percent": 114, "change_percent": 1},
            }
        )

        self.assertFalse(analysis["bronchodilator_positive"])
        self.assertEqual(analysis["bronchodilator_reason"], "")

    def test_exactly_ten_percent_and_old_basal_cutoff_are_not_positive(self):
        for metric in (
            {"predicted": 3.0, "best": 1.5, "post": 1.8},
            {"predicted": 3.0, "best": 1.5, "post": 1.7, "change_percent": 19},
            {"best": 1.5, "post": 1.8, "change_percent": 20},
        ):
            with self.subTest(metric=metric):
                self.assertFalse(build_spirometry_analysis({"fev1": metric})["bronchodilator_positive"])

    def test_positive_response_just_above_ten_percent_is_not_rounded_away(self):
        analysis = build_spirometry_analysis({"fev1": {"predicted": 2.99, "best": 1.5, "post": 1.8}})
        self.assertTrue(analysis["bronchodilator_positive"])


class CoverageInferenceTests(SimpleTestCase):
    def test_only_particular_stays_particular(self):
        self.assertEqual(infer_coverage_type("Particular"), "Particular")

    def test_any_other_coverage_becomes_mutual(self):
        self.assertEqual(infer_coverage_type("grassi"), "Mutual")
        self.assertEqual(infer_coverage_type("DOSEP"), "Mutual")
        self.assertEqual(infer_coverage_type(""), "Mutual")


class DrappImportParsingTests(SimpleTestCase):
    def test_extracts_patient_when_status_lines_come_before_name(self):
        rows = extract_drapp_rows_from_ocr_lines(
            [
                {"text": "Jueves 4 - junio 2026", "y": 0},
                {"text": "15:00", "y": 40},
                {"text": "hace 2 dias", "y": 70},
                {"text": "Reservado", "y": 100},
                {"text": "Oruetta , Ramona", "y": 130},
                {"text": "+54 2657 61 3457", "y": 160},
                {"text": "Particular", "y": 190},
                {"text": "Link de Pago", "y": 220},
                {"text": "Centro Respiratorio Integral", "y": 250},
            ]
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["patient_name"], "ORUETTA, RAMONA")
        self.assertEqual(rows[0]["coverage_raw"], "Particular")
        self.assertEqual(rows[0]["agenda_date"], date(2026, 6, 4))

    def test_keeps_importing_when_study_column_is_not_visible(self):
        rows = extract_drapp_rows_from_ocr_lines(
            [
                {"text": "Jueves 4 - junio 2026", "y": 0},
                {"text": "16:15", "y": 40},
                {"text": "Reservado", "y": 70},
                {"text": "Chavez9/144, Marcelo", "y": 100},
                {"text": "+542664648159", "y": 130},
                {"text": "DOSEP", "y": 160},
                {"text": "29.936.370", "y": 190},
            ]
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["patient_name"], "CHAVEZ, MARCELO")
        self.assertEqual(rows[0]["coverage_raw"], "DOSEP")
        self.assertEqual(rows[0]["practice_raw"], "")
        self.assertEqual(rows[0]["dni"], "29936370")

    def test_extracts_all_rows_from_notebook_screenshot_ocr(self):
        rows = extract_drapp_rows_from_ocr_lines(
            [
                {"text": "Viernes 5 - junio 2026 - Todos 5 Reservados 5 En Espera 0 En consulta 0 Atendidos 0 Ausentes 0 Cancelados 0 Pendiente 0", "y": 0},
                {"text": "@ 09:20 hace 2 dias ?+542657555332 Avila3/915, Maria Del Carmen 16.133.118 Particular Link de Pago Espirometria Espirometria Espirometria, Piguillem Gustavo Centro Respiratorio Integral", "y": 40},
                {"text": "Reservado", "y": 64},
                {"text": "@ 09:40 hace 15 horas +542658 40 7539 PERALTA, MARCELA 22.822.428 Particular Link de Pago Cicloespirometria Espirometria Espirometria, Piguillem Gustavo Centro Respiratorio Integral", "y": 98},
                {"text": "Reservado", "y": 124},
                {"text": "\u246010:00 Fredes, Josefa PAMI 6/535 Cicloespirometria Espirometria", "y": 160},
                {"text": "Reservado hace 6 dias +542657610914 5.182.672 Link de Pago Espirometria, Piguillem Gustavo Centro Respiratorio Integral", "y": 186},
                {"text": "\u2460 11:00 hace 3 dias Bigner, Maria Estela +5426575809643.697.049 DOSEP Link de Pago Cicloespirometria Espirometria Espirometria, Piguillem Gustavo Centro Respiratorio Integral", "y": 220},
                {"text": "Reservado", "y": 246},
                {"text": "\u246011:15 hace 1 dia +542657 65 4467 PAREDES, CARLOS FENIX 10.705.164 Particular Link de Pago Cicloespirometria Espirometria Espirometria, Piguillem Gustavo Centro Respiratorio Integral", "y": 282},
                {"text": "Reservado", "y": 308},
            ]
        )

        self.assertEqual(len(rows), 5)
        self.assertEqual(
            [(row["datetime_raw"], row["patient_name"]) for row in rows],
            [
                ("09:20", "AVILA, MARIA DEL CARMEN"),
                ("09:40", "PERALTA, MARCELA"),
                ("10:00", "FREDES, JOSEFA"),
                ("11:00", "BIGNER, MARIA ESTELA"),
                ("11:15", "PAREDES, CARLOS FENIX"),
            ],
        )
        self.assertEqual(rows[2]["coverage_raw"], "PAMI")
        self.assertEqual(rows[2]["dni"], "5182672")
        self.assertEqual(rows[3]["coverage_raw"], "DOSEP")
        self.assertEqual(rows[3]["dni"], "3697049")
        self.assertEqual(rows[4]["dni"], "10705164")
        self.assertEqual(rows[0]["agenda_date"], date(2026, 6, 5))

    def test_ocr_like_raw_text_falls_back_to_capture_parser(self):
        rows = extract_drapp_rows_from_text(
            "\n".join(
                [
                    "Viernes 5 - junio 2026",
                    "@ 09:20 hace 2 dias +542657555332 Avila3/915, Maria Del Carmen 16.133.118 Particular",
                    "@ 09:40 hace 15 horas +542658 40 7539 PERALTA, MARCELA 22.822.428 Particular",
                    "\u246010:00 Fredes, Josefa PAMI 6/535 Cicloespirometria",
                    "Reservado hace 6 dias +542657610914 5.182.672",
                    "\u2460 11:00 hace 3 dias Bigner, Maria Estela +5426575809643.697.049 DOSEP",
                    "\u246011:15 hace 1 dia +542657 65 4467 PAREDES, CARLOS FENIX 10.705.164 Particular",
                ]
            )
        )

        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[2]["patient_name"], "FREDES, JOSEFA")
        self.assertEqual(rows[3]["dni"], "3697049")

    def test_trims_study_fragments_and_false_prefixes_from_patient_name(self):
        rows = extract_drapp_rows_from_ocr_lines(
            [
                {"text": "Jueves 11 - junio 2026", "y": 0},
                {"text": "15:55 ORTIZ, MARTA LILIANA 16.484.284 Link de Pago Cicloespirometria Espirometria Espirometria, Piguillem Gustavo Centro Respiratorio Integral", "y": 40},
                {"text": "Reservado hace 6 horas Particular", "y": 64},
                {"text": "16:30 SUAREZ, RODRIGO ESPI 37.797.996 Particular", "y": 98},
                {"text": "16:55 OR DEVIA, CARLOS EVA 13.435.809 PAMI ESPIROMETRIA", "y": 130},
                {"text": "17:15 ESPIROMETRIA, DIM CE 6.484.284 Particular", "y": 160},
                {"text": "18:00 Mercado, Rosario 54.002.437 DOSEP 8/11 Cicloespirometria Espirometria", "y": 190},
            ]
        )

        self.assertEqual(
            [(row["datetime_raw"], row["patient_name"]) for row in rows],
            [
                ("15:55", "ORTIZ, MARTA LILIANA"),
                ("16:30", "SUAREZ, RODRIGO"),
                ("16:55", "DEVIA, CARLOS EVA"),
                ("18:00", "MERCADO, ROSARIO"),
            ],
        )
        self.assertEqual(rows[0]["dni"], "16484284")
        self.assertEqual(rows[1]["dni"], "37797996")
        self.assertEqual(rows[2]["dni"], "13435809")

    def test_browser_ocr_keeps_all_rows_when_patient_times_lose_the_colon(self):
        payload = [
            {
                "text": "O 16:35 ZARANDON, JESUS VALERIA pose Cicloespirometria Espirometria",
                "y": 103,
                "items": [
                    {"text": "O", "x": 48, "y": 99},
                    {"text": "16:35", "x": 74, "y": 101},
                    {"text": "ZARANDON,", "x": 193, "y": 96},
                    {"text": "JESUS", "x": 311, "y": 109},
                    {"text": "VALERIA", "x": 368, "y": 109},
                    {"text": "pose", "x": 624, "y": 99},
                    {"text": "Cicloespirometria", "x": 866, "y": 106},
                ],
            },
            {
                "text": "Pace mes O) +54 266 4857351 31.717.054 Sin valor de consulta Espirometria",
                "y": 136,
                "items": [
                    {"text": "Pace", "x": 41, "y": 127},
                    {"text": "mes", "x": 92, "y": 127},
                    {"text": "+54", "x": 224, "y": 137},
                    {"text": "266", "x": 259, "y": 137},
                    {"text": "4857351", "x": 291, "y": 137},
                    {"text": "31.717.054", "x": 383, "y": 137},
                    {"text": "Sin", "x": 623, "y": 145},
                    {"text": "valor", "x": 651, "y": 144},
                    {"text": "de", "x": 694, "y": 144},
                    {"text": "consulta", "x": 718, "y": 144},
                    {"text": "Espirometria", "x": 866, "y": 138},
                ],
            },
            {
                "text": "O 1730 BECERRA, MARIO ANDRES Particular Consulta Neumonologia",
                "y": 228,
                "items": [
                    {"text": "O", "x": 48, "y": 224},
                    {"text": "1730", "x": 74, "y": 226},
                    {"text": "BECERRA,", "x": 194, "y": 234},
                    {"text": "MARIO", "x": 285, "y": 234},
                    {"text": "ANDRES", "x": 352, "y": 234},
                    {"text": "Particular", "x": 624, "y": 219},
                    {"text": "Consulta", "x": 866, "y": 231},
                    {"text": "Neumonologia", "x": 954, "y": 229},
                ],
            },
            {
                "text": "hace 21 dias +5411 3087 7856 25.870.084 Estado de pago spirometria",
                "y": 257,
                "items": [
                    {"text": "hace", "x": 41, "y": 256},
                    {"text": "21", "x": 79, "y": 257},
                    {"text": "+5411", "x": 224, "y": 262},
                    {"text": "3087", "x": 284, "y": 262},
                    {"text": "7856", "x": 325, "y": 262},
                    {"text": "25.870.084", "x": 383, "y": 262},
                    {"text": "Estado", "x": 624, "y": 246},
                    {"text": "de", "x": 680, "y": 246},
                    {"text": "pago", "x": 705, "y": 251},
                    {"text": "spirometria", "x": 866, "y": 263},
                ],
            },
        ]

        rows = extract_drapp_rows_from_browser_ocr(__import__("json").dumps(payload))

        self.assertEqual(
            [(row["datetime_raw"], row["patient_name"], row["dni"], row["coverage_raw"]) for row in rows],
            [
                ("16:35", "ZARANDON, JESUS VALERIA", "31717054", ""),
                ("17:30", "BECERRA, MARIO ANDRES", "25870084", "Particular"),
            ],
        )
        self.assertEqual(rows[0]["practice_raw"], "Cicloespirometria")
        self.assertEqual(rows[1]["practice_raw"], "Espirometria")

    def test_browser_ocr_accepts_merged_time_prefix_and_long_patient_names(self):
        payload = [
            {
                "text": "016:35 ESPINOSA, CARLA PAMI Espirometria",
                "y": 88,
                "items": [
                    {"text": "016:35", "x": 41, "y": 88},
                    {"text": "ESPINOSA,", "x": 194, "y": 87},
                    {"text": "CARLA", "x": 304, "y": 87},
                    {"text": "PAMI", "x": 625, "y": 87},
                    {"text": "Espirometria", "x": 868, "y": 87},
                ],
            },
            {
                "text": "hace 3 dias +54 266 405 5005 36.500.505 Estado de pago Espirometria, Piguillem Gustavo Centro Respiratorio Integral",
                "y": 113,
                "items": [
                    {"text": "hace", "x": 42, "y": 117},
                    {"text": "+54", "x": 211, "y": 114},
                    {"text": "266", "x": 238, "y": 114},
                    {"text": "405", "x": 265, "y": 114},
                    {"text": "5005", "x": 293, "y": 114},
                    {"text": "36.500.505", "x": 331, "y": 114},
                    {"text": "Estado", "x": 626, "y": 109},
                    {"text": "Espirometria,", "x": 867, "y": 111},
                    {"text": "Piguillem", "x": 955, "y": 112},
                    {"text": "Gustavo", "x": 1015, "y": 112},
                    {"text": "Centro", "x": 1071, "y": 112},
                    {"text": "Respiratorio", "x": 1117, "y": 112},
                    {"text": "Integral", "x": 1197, "y": 112},
                ],
            },
            {
                "text": "©10:15 MARTINEZ DE LA TORRE, MARIA CRISTINA SWISS MEDICAL Espirometria",
                "y": 200,
                "items": [
                    {"text": "©10:15", "x": 41, "y": 200},
                    {"text": "MARTINEZ", "x": 194, "y": 200},
                    {"text": "DE", "x": 299, "y": 200},
                    {"text": "LA", "x": 331, "y": 200},
                    {"text": "TORRE,", "x": 361, "y": 200},
                    {"text": "MARIA", "x": 438, "y": 200},
                    {"text": "CRISTINA", "x": 505, "y": 200},
                    {"text": "SWISS", "x": 625, "y": 200},
                    {"text": "MEDICAL", "x": 688, "y": 200},
                    {"text": "Espirometria", "x": 868, "y": 200},
                ],
            },
            {
                "text": "hace 4 dias +54 266 411 5566 33.222.111 Estado de pago",
                "y": 226,
                "items": [
                    {"text": "hace", "x": 42, "y": 230},
                    {"text": "+54", "x": 211, "y": 227},
                    {"text": "266", "x": 238, "y": 227},
                    {"text": "411", "x": 265, "y": 227},
                    {"text": "5566", "x": 292, "y": 227},
                    {"text": "33.222.111", "x": 331, "y": 227},
                    {"text": "Estado", "x": 626, "y": 222},
                ],
            },
        ]

        rows = extract_drapp_rows_from_browser_ocr(__import__("json").dumps(payload))

        self.assertEqual(
            [(row["datetime_raw"], row["patient_name"], row["dni"], row["coverage_raw"]) for row in rows],
            [
                ("16:35", "ESPINOSA, CARLA", "36500505", "PAMI"),
                ("10:15", "MARTINEZ DE LA TORRE, MARIA CRISTINA", "33222111", "SWISS MEDICAL"),
            ],
        )
        self.assertEqual([row["practice_raw"] for row in rows], ["Espirometria", "Espirometria"])

    def test_browser_ocr_keeps_cicloespirometria_when_detail_column_reads_espirometria(self):
        payload = [
            {
                "text": "Jueves 17 - diciembre 2026 Pendiente ©",
                "y": 34,
                "items": [
                    {"text": "Jueves", "x": 170, "y": 34},
                    {"text": "Pendiente", "x": 1940, "y": 34},
                    {"text": "©", "x": 2053, "y": 34},
                ],
            },
            {
                "text": "O 16:35 ZARANDON, JESUS VALERIA DOS y Cicloespirometria Espirometría",
                "y": 146,
                "items": [
                    {"text": "O", "x": 67, "y": 146},
                    {"text": "16:35", "x": 104, "y": 146},
                    {"text": "ZARANDON,", "x": 272, "y": 146},
                    {"text": "JESUS", "x": 437, "y": 146},
                    {"text": "VALERIA", "x": 519, "y": 146},
                    {"text": "DOS", "x": 876, "y": 146},
                    {"text": "y", "x": 959, "y": 146},
                    {"text": "Cicloespirometria", "x": 1221, "y": 146},
                    {"text": "Espirometría", "x": 1452, "y": 146},
                ],
            },
            {
                "text": "hace Reservado 1 (O) +54 266 4857351 31.717.054 Sin valor de consulta",
                "y": 191,
                "items": [
                    {"text": "hace", "x": 63, "y": 191},
                    {"text": "+54", "x": 316, "y": 191},
                    {"text": "266", "x": 365, "y": 191},
                    {"text": "4857351", "x": 410, "y": 191},
                    {"text": "31.717.054", "x": 540, "y": 191},
                    {"text": "Sin", "x": 879, "y": 191},
                ],
            },
        ]

        rows = extract_drapp_rows_from_browser_ocr(json.dumps(payload))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["datetime_raw"], "16:35")
        self.assertEqual(rows[0]["patient_name"], "ZARANDON, JESUS VALERIA")
        self.assertEqual(rows[0]["dni"], "31717054")
        self.assertEqual(rows[0]["practice_raw"], "Cicloespirometria")
        self.assertEqual(infer_study_type(rows[0]["practice_raw"]), "Ciclometria")

    def test_browser_ocr_recovers_row_after_stray_time_fragment(self):
        payload = [
            {
                "text": "Jueves 17 - diciembre 2026 Pendiente ©",
                "y": 34,
                "items": [
                    {"text": "Jueves", "x": 170, "y": 34},
                    {"text": "Pendiente", "x": 1940, "y": 34},
                    {"text": "©", "x": 2053, "y": 34},
                ],
            },
            {
                "text": "O 16:35 ZARANDON, JESUS VALERIA Cicloespirometria",
                "y": 146,
                "items": [
                    {"text": "O", "x": 67, "y": 146},
                    {"text": "16:35", "x": 104, "y": 146},
                    {"text": "ZARANDON,", "x": 272, "y": 146},
                    {"text": "JESUS", "x": 437, "y": 146},
                    {"text": "VALERIA", "x": 519, "y": 146},
                    {"text": "Cicloespirometria", "x": 1221, "y": 146},
                ],
            },
            {
                "text": "hace Reservado +54 266 4857351 31.717.054",
                "y": 191,
                "items": [
                    {"text": "+54", "x": 316, "y": 191},
                    {"text": "266", "x": 365, "y": 191},
                    {"text": "4857351", "x": 410, "y": 191},
                    {"text": "31.717.054", "x": 540, "y": 191},
                ],
            },
            {
                "text": "O 17: 17:30 BECERRA, MARIO ANDRES Prod hd Consulta Neumonologa",
                "y": 323,
                "items": [
                    {"text": "O", "x": 66, "y": 323},
                    {"text": "17:", "x": 104, "y": 323},
                    {"text": "17:30", "x": 139, "y": 323},
                    {"text": "BECERRA,", "x": 272, "y": 323},
                    {"text": "MARIO", "x": 400, "y": 323},
                    {"text": "ANDRES", "x": 496, "y": 323},
                ],
            },
            {
                "text": "hace Reservado 21 días +54 1130877856 25.870.084",
                "y": 368,
                "items": [
                    {"text": "+54", "x": 317, "y": 368},
                    {"text": "1130877856", "x": 366, "y": 368},
                    {"text": "25.870.084", "x": 539, "y": 368},
                ],
            },
        ]

        rows = extract_drapp_rows_from_browser_ocr(json.dumps(payload))

        self.assertEqual(
            [(row["datetime_raw"], row["patient_name"], row["dni"]) for row in rows],
            [
                ("16:35", "ZARANDON, JESUS VALERIA", "31717054"),
                ("17:30", "BECERRA, MARIO ANDRES", "25870084"),
            ],
        )

    def test_extracts_ocr_confused_and_attached_dni_without_swallowing_phone(self):
        cases = [
            ("+54 266 485 7351 31.717.054", "+542664857351", "31717054"),
            ("+54 266 485 7351 3I.7I7.054", "+542664857351", "31717054"),
            ("+5411 3087 7856 25.87O.O84", "+541130877856", "25870084"),
            ("+54113087785625.870.084", "+541130877856", "25870084"),
            ("+5426575809643.697.049", "+542657580964", "3697049"),
            ("+542664857351 31717054", "+542664857351", "31717054"),
            ("+5411 2087 785 25.870.084", "+54112087785", "25870084"),
            ("+54 266 485 7351 31.717054", "+542664857351", "31717054"),
        ]

        for raw_text, expected_phone, expected_dni in cases:
            with self.subTest(raw_text=raw_text):
                self.assertEqual(
                    extract_phone_and_dni_from_drapp_text(raw_text),
                    (expected_phone, expected_dni),
                )

    def test_practice_detection_tolerates_common_ocr_substitutions(self):
        for raw_practice in (
            "C1cloesp1rometr1a",
            "GICLOESPIROMETRIA",
            "CicIo espirometria",
            "Ciclometria",
        ):
            with self.subTest(raw_practice=raw_practice):
                self.assertEqual(detect_drapp_practice_raw(raw_practice), "Cicloespirometria")
                self.assertEqual(infer_study_type(raw_practice), "Ciclometria")
        for raw_practice in ("Espirometria", "spirometr1a", "Espirometr1a", "5pirometria"):
            with self.subTest(raw_practice=raw_practice):
                self.assertEqual(detect_drapp_practice_raw(raw_practice), "Espirometria")
                self.assertEqual(infer_study_type(raw_practice), "Espirometria")

    def test_raw_text_accepts_compact_ocr_time_at_line_start(self):
        rows = extract_drapp_rows_from_text(
            "\n".join(
                [
                    "Jueves 17 - diciembre 2026",
                    "16:35 ZARANDON, JESUS VALERIA +54 266 485 7351 31.717.054",
                    "1730 BECERRA, MARIO ANDRES +54 11 3087 7856 25.870.084 Particular Espirometria",
                ]
            )
        )

        self.assertEqual(
            [(row["datetime_raw"], row["patient_name"]) for row in rows],
            [
                ("16:35", "ZARANDON, JESUS VALERIA"),
                ("17:30", "BECERRA, MARIO ANDRES"),
            ],
        )

    def test_browser_ocr_structured_columns_keep_name_dni_and_coverage_clean(self):
        payload = [
            {
                "text": "15:55 ORTIZ, MARTA LILIANA Link de Pago Cicloespirometria",
                "y": 40,
                "items": [
                    {"text": "15:55", "x": 60, "y": 40},
                    {"text": "ORTIZ,", "x": 210, "y": 40},
                    {"text": "MARTA", "x": 290, "y": 40},
                    {"text": "LILIANA", "x": 370, "y": 40},
                    {"text": "Link", "x": 700, "y": 40},
                    {"text": "de", "x": 745, "y": 40},
                    {"text": "Pago", "x": 780, "y": 40},
                    {"text": "Cicloespirometria", "x": 980, "y": 40},
                ],
            },
            {
                "text": "16.484.284",
                "y": 68,
                "items": [
                    {"text": "16.484.284", "x": 420, "y": 68},
                ],
            },
            {
                "text": "16:30 Suarez , Rodrigo +54 2657 29 0348 37.797.996 Particular",
                "y": 110,
                "items": [
                    {"text": "16:30", "x": 60, "y": 110},
                    {"text": "Suarez", "x": 210, "y": 110},
                    {"text": ",", "x": 300, "y": 110},
                    {"text": "Rodrigo", "x": 325, "y": 110},
                    {"text": "+54", "x": 215, "y": 138},
                    {"text": "2657", "x": 255, "y": 138},
                    {"text": "29", "x": 320, "y": 138},
                    {"text": "0348", "x": 355, "y": 138},
                    {"text": "37.797.996", "x": 430, "y": 138},
                    {"text": "Particular", "x": 710, "y": 110},
                ],
            },
            {
                "text": "16:55 OR DEVIA, CARLOS EVARISTO PAMI",
                "y": 180,
                "items": [
                    {"text": "16:55", "x": 60, "y": 180},
                    {"text": "OR", "x": 190, "y": 180},
                    {"text": "DEVIA,", "x": 220, "y": 180},
                    {"text": "CARLOS", "x": 320, "y": 180},
                    {"text": "EVARISTO", "x": 405, "y": 180},
                    {"text": "PAMI", "x": 710, "y": 180},
                    {"text": "+54", "x": 215, "y": 208},
                    {"text": "2657", "x": 255, "y": 208},
                    {"text": "44", "x": 320, "y": 208},
                    {"text": "8093", "x": 355, "y": 208},
                    {"text": "13.435.809", "x": 430, "y": 208},
                ],
            },
        ]

        rows = extract_drapp_rows_from_browser_ocr(__import__("json").dumps(payload))

        self.assertEqual(
            [(row["datetime_raw"], row["patient_name"], row["dni"], row["coverage_raw"]) for row in rows],
            [
                ("15:55", "ORTIZ, MARTA LILIANA", "16484284", ""),
                ("16:30", "SUAREZ, RODRIGO", "37797996", "Particular"),
                ("16:55", "DEVIA, CARLOS EVARISTO", "13435809", "PAMI"),
            ],
        )


class DrappImportViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="drapp-test", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda")

    def test_falls_back_to_uploaded_screenshot_when_browser_ocr_returns_no_rows(self):
        self.client.force_login(self.user)
        screenshot = make_png_upload("drapp.png")
        screenshot_rows = [
            {
                "patient_name": "PERALTA, MARCELA",
                "coverage_raw": "Particular",
                "practice_raw": "Cicloespirometria",
                "datetime_raw": "09:40",
                "phone": "+542658407539",
                "dni": "22822428",
                "agenda_date": date(2026, 6, 5),
            }
        ]

        with (
            patch("clinic.views.agenda.extract_drapp_rows_from_text", return_value=[]),
            patch("clinic.views.agenda.extract_drapp_rows_from_browser_ocr", return_value=[]),
            patch("clinic.views.agenda.extract_drapp_rows_from_screenshot", return_value=screenshot_rows) as screenshot_mock,
        ):
            response = self.client.post(
                reverse("clinic:dashboard"),
                {
                    "action": "import_drapp",
                    "raw_text": "texto pobre del OCR del navegador",
                    "ocr_lines_json": '[{"text":"ruido","y":0}]',
                    "screenshot": screenshot,
                },
            )

        self.assertEqual(response.status_code, 200)
        screenshot_mock.assert_called_once()
        self.assertContains(response, "Revisar antes de agregar")
        self.assertContains(response, "PERALTA, MARCELA")
        self.assertEqual(Encounter.objects.count(), 0)

    def test_prefers_browser_ocr_rows_over_plain_raw_text_from_same_capture(self):
        self.client.force_login(self.user)
        browser_rows = [
            {
                "patient_name": "ORTIZ, MARTA LILIANA",
                "coverage_raw": "Particular",
                "practice_raw": "Cicloespirometria",
                "datetime_raw": "15:55",
                "phone": "",
                "dni": "16484284",
                "agenda_date": date(2026, 6, 11),
            },
            {
                "patient_name": "SUAREZ, RODRIGO",
                "coverage_raw": "Particular",
                "practice_raw": "Cicloespirometria",
                "datetime_raw": "16:30",
                "phone": "+542657292348",
                "dni": "37797896",
                "agenda_date": date(2026, 6, 11),
            },
        ]

        with (
            patch(
                "clinic.views.agenda.extract_drapp_rows_from_text",
                return_value=[
                    {
                        "patient_name": "ESPIROMETRIA, DINOS CENTRO I RESPIRATORIO CL INTEGRAL I",
                        "coverage_raw": "Particular",
                        "practice_raw": "Cicloespirometria",
                        "datetime_raw": "15:55",
                        "phone": "",
                        "dni": "",
                        "agenda_date": date(2026, 6, 11),
                    }
                ],
            ) as text_mock,
            patch("clinic.views.agenda.extract_drapp_rows_from_browser_ocr", return_value=browser_rows),
        ):
            response = self.client.post(
                reverse("clinic:dashboard"),
                {
                    "action": "import_drapp",
                    "raw_text": "15:55 ORTIZ, MARTA LILIANA Particular Espirometria Centro Respiratorio Integral",
                    "ocr_lines_json": '[{"text":"15:55 ORTIZ, MARTA LILIANA","y":40}]',
                },
            )

        self.assertEqual(response.status_code, 200)
        text_mock.assert_not_called()
        self.assertContains(response, "ORTIZ, MARTA LILIANA")
        self.assertContains(response, "SUAREZ, RODRIGO")
        self.assertNotContains(response, "ESPIROMETRIA, DINOS")
        self.assertEqual(Encounter.objects.count(), 0)

    def test_confirm_preview_is_the_only_step_that_creates_encounters(self):
        self.client.force_login(self.user)
        browser_rows = [
            {
                "patient_name": "ORTIZ, MARTA LILIANA",
                "coverage_raw": "PAMI",
                "practice_raw": "Cicloespirometria",
                "datetime_raw": "15:55",
                "phone": "+542657123456",
                "dni": "16484284",
                "agenda_date": date(2026, 6, 11),
            }
        ]
        with patch("clinic.views.agenda.extract_drapp_rows_from_browser_ocr", return_value=browser_rows):
            preview_response = self.client.post(
                reverse("clinic:dashboard"),
                {"action": "import_drapp", "ocr_lines_json": '[{"text":"fila","y":1}]'},
            )

        self.assertEqual(preview_response.status_code, 200)
        self.assertEqual(Encounter.objects.count(), 0)
        token = preview_response.context["import_preview_token"]
        confirm_response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "confirm_drapp_import",
                "import_preview_token": token,
                "row_0_selected": "1",
                "row_0_patient_name": "ORTIZ, MARTA LILIANA",
                "row_0_dni": "16.484.284",
                "row_0_coverage": "Mutual",
                "row_0_study": "Ciclometria",
                "row_0_date": "2026-06-12",
                "row_0_time": "15:55",
            },
        )

        self.assertRedirects(confirm_response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.get()
        self.assertEqual(encounter.patient.dni, "16484284")
        self.assertEqual(encounter.coverage_type, CoverageType.MUTUAL)
        self.assertEqual(encounter.encounter_date, date(2026, 6, 12))
        self.assertEqual(encounter.encounter_time, time(15, 55))

    def test_confirm_preview_rejects_missing_date_instead_of_using_today(self):
        self.client.force_login(self.user)
        browser_rows = [
            {
                "patient_name": "ORTIZ, MARTA LILIANA",
                "coverage_raw": "Particular",
                "practice_raw": "Espirometria",
                "datetime_raw": "15:55",
                "phone": "",
                "dni": "16484284",
                "agenda_date": None,
            }
        ]
        with patch("clinic.views.agenda.extract_drapp_rows_from_browser_ocr", return_value=browser_rows):
            preview_response = self.client.post(
                reverse("clinic:dashboard"),
                {"action": "import_drapp", "ocr_lines_json": '[{"text":"fila","y":1}]'},
            )

        token = preview_response.context["import_preview_token"]
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "confirm_drapp_import",
                "import_preview_token": token,
                "row_0_selected": "1",
                "row_0_patient_name": "ORTIZ, MARTA LILIANA",
                "row_0_dni": "16484284",
                "row_0_coverage": "Particular",
                "row_0_study": "Espirometria",
                "row_0_time": "15:55",
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        self.assertEqual(Encounter.objects.count(), 0)


class DashboardInlineUpdateTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="agenda-test", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="SUAREZ, MARIA JESUS", dni="10731742")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 5),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_agenda_state_shows_latest_reports_and_prohibits_caching(self):
        for report_type, names in (
            (ReportType.COMPLETO, ("complete-old.docx", "complete-new.docx")),
            (ReportType.MUTUAL, ("mutual-old.docx", "mutual-new.docx")),
            (ReportType.ESPIROMETRIA, ("spirometry.docx",)),
        ):
            for name in names:
                attachment = Attachment.objects.create(
                    encounter=self.encounter,
                    file_kind=AttachmentKind.INFORME_DOCX,
                    original_name=name,
                    file=name,
                )
                GeneratedReport.objects.create(
                    encounter=self.encounter,
                    report_type=report_type,
                    attachment=attachment,
                )

        with patch("clinic.views.timezone.localdate", return_value=self.encounter.encounter_date):
            response = self.client.get(reverse("clinic:dashboard_rows_state"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("private", response.headers["Cache-Control"])
        self.assertIn("no-store", response.headers["Cache-Control"])
        row, = response.json()["rows"]
        self.assertEqual(row["encounter_id"], self.encounter.pk)
        self.assertTrue(row["has_generated_reports"])
        self.assertEqual(row["latest_report_name"], "complete-new.docx")
        self.assertEqual(row["complete_report_name"], "complete-new.docx")
        self.assertEqual(row["mutual_report_name"], "mutual-new.docx")

    def test_inline_time_update_persists_and_returns_normalized_value(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "inline_update",
                "encounter_id": self.encounter.pk,
                "field_name": "encounter_time",
                "value": "15:30",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.encounter_time, time(15, 30))
        payload = response.json()
        self.assertEqual(payload["value"], "15:30")
        self.assertEqual(payload["encounter_time"], "15:30")

    def test_secretary_can_toggle_medical_control_from_dashboard(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {"action": "toggle_medical_control", "encounter_id": self.encounter.pk},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.medical_control_today)
        self.assertTrue(response.json()["medical_control_today"])

    def test_dni_owned_by_another_patient_never_reassigns_encounter(self):
        other_patient = Patient.objects.create(full_name="OTRO, PACIENTE", dni="99888777")

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "update_dni",
                "encounter_id": self.encounter.pk,
                "patient_dni": "99.888.777",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 409)
        self.encounter.refresh_from_db()
        self.patient.refresh_from_db()
        self.assertEqual(self.encounter.patient_id, self.patient.pk)
        self.assertEqual(self.patient.dni, "10731742")
        self.assertEqual(other_patient.encounters.count(), 0)

    def test_inline_time_update_accepts_compact_manual_value(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "inline_update",
                "encounter_id": self.encounter.pk,
                "field_name": "encounter_time",
                "value": "1530",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.encounter_time, time(15, 30))
        self.assertEqual(response.json()["value"], "15:30")

    def test_rest_vitals_are_saved_together_and_mark_encounter_attended(self):
        self.encounter.no_show = True
        self.encounter.status = EncounterStatus.NO_LLEGO
        self.encounter.save(update_fields=["no_show", "status", "updated_at"])

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "save_vitals_group",
                "encounter_id": self.encounter.pk,
                "vitals_group": "rest",
                "so2": "100",
                "fc": "77",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.attended)
        self.assertFalse(self.encounter.no_show)
        self.assertEqual(self.encounter.status, EncounterStatus.CARGADA)
        self.assertEqual(self.encounter.vital_signs.so2_rest, 100)
        self.assertEqual(self.encounter.vital_signs.fc_rest, 77)
        self.assertIsNotNone(self.encounter.first_vitals_recorded_at)

    def test_waiting_to_post_vitals_records_operational_timestamps_once(self):
        self.encounter.no_show = True
        self.encounter.status = EncounterStatus.NO_LLEGO
        self.encounter.save(update_fields=["no_show", "status", "updated_at"])
        waiting_time = timezone.make_aware(datetime(2026, 6, 5, 10, 0))
        rest_time = timezone.make_aware(datetime(2026, 6, 5, 10, 7))
        post_time = timezone.make_aware(datetime(2026, 6, 5, 10, 31))

        with patch("clinic.views.timezone.now", return_value=waiting_time):
            waiting_response = self.client.post(
                reverse("clinic:dashboard"),
                {"action": "toggle_attendance", "encounter_id": self.encounter.pk},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(waiting_response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertFalse(self.encounter.attended)
        self.assertFalse(self.encounter.no_show)
        self.assertEqual(self.encounter.waiting_started_at, waiting_time)
        self.assertEqual(waiting_response.json()["waiting_elapsed_label"], "Esperando 0 min")

        with patch("clinic.views.timezone.now", return_value=rest_time):
            rest_response = self.client.post(
                reverse("clinic:dashboard"),
                {
                    "action": "save_vitals_group",
                    "encounter_id": self.encounter.pk,
                    "vitals_group": "rest",
                    "so2": "98",
                    "fc": "76",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(rest_response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.first_vitals_recorded_at, rest_time)

        with patch("clinic.views.timezone.now", return_value=post_time):
            post_response = self.client.post(
                reverse("clinic:dashboard"),
                {
                    "action": "save_vitals_group",
                    "encounter_id": self.encounter.pk,
                    "vitals_group": "post",
                    "so2": "96",
                    "fc": "104",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(post_response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.discharged_at, post_time)
        summary = build_operational_time_summary([self.encounter])
        self.assertEqual(summary["waiting_average_minutes"], 7)
        self.assertEqual(summary["care_average_minutes"], 24)
        self.assertEqual(summary["total_average_minutes"], 31)

    def test_bronchodilator_reminder_is_optional_and_does_not_change_report_data(self):
        timer_time = timezone.make_aware(datetime(2026, 6, 5, 11, 0))
        with patch("clinic.views.timezone.now", return_value=timer_time):
            response = self.client.post(
                reverse("clinic:dashboard"),
                {
                    "action": "start_bronchodilator_timer",
                    "encounter_id": self.encounter.pk,
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.bronchodilator_administered_at, timer_time)
        self.assertEqual(self.encounter.bronchodilator_wait_minutes, 10)
        self.assertTrue(response.json()["bronchodilator_timer_active"])
        self.assertEqual(response.json()["bronchodilator_timer_label"], "0 min")
        self.assertEqual(self.encounter.status, EncounterStatus.PENDIENTE)
        self.assertTrue(response.json()["bronchodilator_timer_due_at"].startswith("2026-06-05T11:10"))

    def test_bronchodilator_timer_renders_elapsed_minutes_from_persisted_start(self):
        started_at = timezone.make_aware(datetime(2026, 6, 5, 11, 0))
        self.encounter.bronchodilator_administered_at = started_at
        self.encounter.save(update_fields=["bronchodilator_administered_at"])
        due_at = (started_at + timedelta(minutes=10)).astimezone(UTC).isoformat(timespec="milliseconds")

        for seconds, label, ready in ((119, "1 min", False), (599, "9 min", False), (600, "10 min (listo)", True)):
            with self.subTest(seconds=seconds), patch(
                "clinic.views.timezone.now", return_value=started_at + timedelta(seconds=seconds)
            ):
                response = self.client.get(reverse("clinic:dashboard"))

            self.assertContains(response, f'data-bronchodilator-label>{label}</span>')
            self.assertContains(response, f'data-bronchodilator-due-at="{due_at}"')
            if ready:
                self.assertContains(response, 'class="bronchodilator-reminder is-active is-ready"')
            else:
                self.assertNotContains(response, 'class="bronchodilator-reminder is-active is-ready"')

    def test_bronchodilator_timer_can_be_cancelled(self):
        self.encounter.bronchodilator_administered_at = timezone.now()
        self.encounter.save(update_fields=["bronchodilator_administered_at", "updated_at"])
        response = self.client.post(
            reverse("clinic:dashboard"),
            {"action": "clear_bronchodilator_timer", "encounter_id": self.encounter.pk},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertIsNone(self.encounter.bronchodilator_administered_at)
        self.assertFalse(response.json()["bronchodilator_timer_active"])

    def test_invalid_vitals_batch_rolls_back_both_values(self):
        self.encounter.no_show = True
        self.encounter.status = EncounterStatus.NO_LLEGO
        self.encounter.save(update_fields=["no_show", "status", "updated_at"])
        VitalSigns.objects.create(encounter=self.encounter, so2_rest=95, fc_rest=70)

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "save_vitals_group",
                "encounter_id": self.encounter.pk,
                "vitals_group": "rest",
                "so2": "101",
                "fc": "80",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.encounter.refresh_from_db()
        self.encounter.vital_signs.refresh_from_db()
        self.assertEqual(self.encounter.vital_signs.so2_rest, 95)
        self.assertEqual(self.encounter.vital_signs.fc_rest, 70)
        self.assertFalse(self.encounter.attended)
        self.assertTrue(self.encounter.no_show)

    def test_individual_vital_update_is_rejected(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "inline_update",
                "encounter_id": self.encounter.pk,
                "field_name": "so2_rest",
                "value": "95",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(VitalSigns.objects.filter(encounter=self.encounter, so2_rest__isnull=False).exists())

    def test_inline_referring_physician_can_create_new_doctor_name(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "inline_update",
                "encounter_id": self.encounter.pk,
                "field_name": "referring_physician",
                "value": "Dr. Pepito Perez",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertIsNotNone(self.encounter.referring_physician)
        self.assertEqual(self.encounter.referring_physician.full_name, "DR. Pepito Perez")
        self.assertTrue(ReferringPhysician.objects.filter(full_name__iexact="DR. Pepito Perez").exists())

    def test_dashboard_uses_explicit_save_for_physician_search(self):
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('data-physician-form', html)
        self.assertIn('data-physician-suggestions', html)
        self.assertIn('Escribi y elegi un doctor de la lista.', html)
        self.assertNotIn('physician-save-button', html)
        self.assertNotIn('data-inline-submit data-physician-search', html)

    def test_authenticated_users_see_the_server_backed_session_label(self):
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('class="work-mode-session"', html)
        self.assertNotIn('id="work-mode"', html)
        self.assertNotIn("clinica-espiro-work-mode", html)
        self.assertIn('data-work-mode-visible="secretaria espirometrista"', html)
        self.assertIn("clinic/css/base.css", html)
        self.assertIn('[data-work-mode-visible][hidden]', static_asset_text("clinic/css/base.css"))
        self.assertIn('id="site-topbar"', html)

    def test_dashboard_uses_safe_background_agenda_sync_without_scroll_reset(self):
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('data-agenda-sync-notice', html)
        self.assertIn('/static/clinic-polling.js', html)
        self.assertIn("clinic/js/dashboard-3.js", html)
        dashboard_sync_js = static_asset_text("clinic/js/dashboard-3.js")
        self.assertIn('interval: 15000', dashboard_sync_js)
        self.assertIn('espiro-agenda-scroll-y', dashboard_sync_js)
        self.assertIn('skipReorder: true, preserveViewport: true', dashboard_sync_js)
        self.assertIn("function binarizeCanvasForOcr", dashboard_sync_js)
        self.assertIn("2200 / image.width", dashboard_sync_js)

    def test_dashboard_renders_manual_save_buttons_for_vitals(self):
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('data-inline-action="save_vitals_group"', html)
        self.assertIn('data-vitals-batch="1" data-vitals-group="rest"', html)
        self.assertIn('data-vitals-batch="1" data-vitals-group="post"', html)
        self.assertIn('name="so2"', html)
        self.assertIn('name="fc"', html)
        self.assertIn('title="Guardar SO2 y FC en reposo"', html)
        self.assertIn('title="Guardar SO2 y FC post"', html)

    def test_espirometrista_dashboard_renders_compact_bronchodilator_button_without_wait_chip(self):
        session = self.client.session
        session["clinic_work_mode"] = "espirometrista"
        session.save()
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('<td class="bronchodilator-cell"', html)
        self.assertIn('<th class="col-vitals">Bronco</th>', html)
        self.assertIn('data-bronchodilator-timer-form', html)
        self.assertNotIn('<span class="waiting-elapsed"', html)

    def test_next_agenda_api_returns_today_rows_and_summary(self):
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:agenda_today_api"))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["date"], "2026-06-05")
        self.assertEqual(payload["summary"]["total"], 1)
        self.assertEqual(payload["rows"][0]["encounter_id"], self.encounter.pk)
        self.assertEqual(payload["rows"][0]["patient_name"], self.encounter.patient.full_name)

    def test_next_calendar_api_returns_month_and_selected_day_rows(self):
        response = self.client.get(
            f"{reverse('clinic:calendar_month_api')}?month=2026-06&date=2026-06-05"
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["month"], "2026-06")
        self.assertEqual(payload["selected_date"], "2026-06-05")
        self.assertEqual(payload["summary"]["total"], 1)
        self.assertEqual(payload["rows"][0]["encounter_id"], self.encounter.pk)

    def test_next_statistics_api_returns_monthly_clinical_metrics(self):
        grant_clinic_permissions(self.user, "view_clinical_statistics")
        self.encounter.attended = True
        self.encounter.save(update_fields=["attended", "updated_at"])
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")

        response = self.client.get(f"{reverse('clinic:month_statistics_api')}?month=2026-06")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["total"], 1)
        self.assertEqual(payload["clinical"]["with_result"], 1)
        self.assertEqual(payload["diagnoses"][0]["code"], "N")

    def test_next_patient_search_api_supports_dni_and_pagination(self):
        patient = Patient.objects.create(full_name="Paciente API", dni="30111222", phone="2664000000")
        Encounter.objects.create(patient=patient, encounter_date=timezone.localdate())

        response = self.client.get(reverse("clinic:patient_search_api"), {"q": "30.111.222", "page": 1})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["rows"][0]["full_name"], "Paciente API")
        self.assertEqual(payload["rows"][0]["dni"], "30.111.222")

    def test_next_patient_detail_api_returns_longitudinal_history(self):
        patient = Patient.objects.create(full_name="Historia Next", dni="30111222")
        first = Encounter.objects.create(patient=patient, encounter_date=date(2026, 6, 1), study_type=StudyType.ESPIROMETRIA)
        latest = Encounter.objects.create(patient=patient, encounter_date=date(2026, 7, 1), study_type=StudyType.CICLOMETRIA)
        VitalSigns.objects.create(encounter=latest, so2_rest=98, fc_rest=74, so2_post=95, fc_post=91)
        SpirometryResult.objects.create(encounter=latest, respiratory_pattern="Normal")

        response = self.client.get(reverse("clinic:patient_detail_api", args=[patient.pk]))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["patient"]["dni"], "30.111.222")
        self.assertEqual([row["encounter_id"] for row in payload["encounters"]], [latest.pk, first.pk])
        self.assertEqual(payload["encounters"][0]["result_code"], "N")
        self.assertEqual(payload["encounters"][0]["vitals"]["so2_post"], 95)

    def test_next_patient_report_api_generates_existing_document_artifacts(self):
        patient = Patient.objects.create(full_name="Informe Next", dni="30111222")
        encounter = Encounter.objects.create(patient=patient, encounter_date=date(2026, 7, 1), study_type=StudyType.ESPIROMETRIA)
        VitalSigns.objects.create(encounter=encounter, so2_rest=98, fc_rest=72)
        SpirometryResult.objects.create(encounter=encounter, respiratory_pattern="Normal")

        response = self.client.post(
            reverse("clinic:patient_report_generate_api", args=[patient.pk, encounter.pk]),
            data=json.dumps({"scope": "complete"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(GeneratedReport.objects.filter(encounter=encounter).exists())

    def test_next_review_queue_api_prioritizes_attended_patient_with_pdf(self):
        grant_clinic_permissions(self.user, "review_medically")
        Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="resultado.pdf",
        )
        self.encounter.attended = True
        self.encounter.save(update_fields=["attended", "updated_at"])

        response = self.client.get(reverse("clinic:doctor_review_queue_api"), {"date": "2026-06-05"})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["counters"]["pending"], 1)
        self.assertEqual(payload["rows"][0]["review_state"], "pending")

    def test_next_review_detail_api_returns_vitals_and_legacy_workflow(self):
        grant_clinic_permissions(self.user, "review_medically")
        self.encounter.attended = True
        self.encounter.save(update_fields=["attended", "updated_at"])
        VitalSigns.objects.create(encounter=self.encounter, so2_rest=98, fc_rest=72, so2_post=94, fc_post=90)
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal", suggested_code="N")

        response = self.client.get(reverse("clinic:doctor_review_detail_api", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["result_code"], "N")
        self.assertEqual(payload["vitals"]["rest"]["so2"], 98)
        self.assertIn("revision-medica", payload["legacy_review_url"])

    def test_next_review_result_api_saves_final_code(self):
        grant_clinic_permissions(self.user, "review_medically")

        response = self.client.post(
            reverse("clinic:doctor_review_result_api", args=[self.encounter.pk]),
            data=json.dumps({"respiratory_result": "RMOL"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(get_result_code_from_encounter(self.encounter), "RMOL")
        self.assertEqual(self.encounter.status, EncounterStatus.REVISADA)

    def test_next_agenda_api_saves_rest_vitals_as_one_transaction(self):
        response = self.client.post(
            reverse("clinic:agenda_vitals_api", args=[self.encounter.pk]),
            data=json.dumps({"group": "rest", "so2": 98, "fc": 76}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.attended)
        self.assertEqual(self.encounter.vital_signs.so2_rest, 98)
        self.assertEqual(self.encounter.vital_signs.fc_rest, 76)
        self.assertEqual(response.json()["attendance_label"], "Atendido")

    def test_next_agenda_api_updates_a_field_only_when_requested(self):
        response = self.client.post(
            reverse("clinic:agenda_inline_field_api", args=[self.encounter.pk]),
            data=json.dumps({"field_name": "encounter_time", "value": "1530"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.encounter_time, time(15, 30))
        self.assertEqual(response.json()["encounter_time"], "15:30")

    def test_next_agenda_api_requires_duplicate_choice_before_creating(self):
        existing = Patient.objects.create(full_name="PEREZ, JUAN", dni="30111222")
        payload = {
            "patient_name": "NOMBRE OCR",
            "patient_dni": "30.111.222",
            "encounter_time": "12:00",
            "study_type": StudyType.CICLOMETRIA,
            "coverage_type": CoverageType.PARTICULAR,
        }
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.post(
                reverse("clinic:agenda_quick_add_api"),
                data=json.dumps(payload),
                content_type="application/json",
            )

            self.assertEqual(response.status_code, 409)
            self.assertTrue(response.json()["needs_duplicate_choice"])
            self.assertEqual(Encounter.objects.count(), 1)

            response = self.client.post(
                reverse("clinic:agenda_quick_add_api"),
                data=json.dumps({**payload, "duplicate_action": "use_existing", "patient_id": existing.pk}),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Encounter.objects.count(), 2)
        self.assertEqual(Encounter.objects.get(pk=response.json()["encounter_id"]).patient_id, existing.pk)

    def test_espirometrista_dashboard_uses_review_bands_instead_of_a_duplicate_status(self):
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")
        session = self.client.session
        session["clinic_work_mode"] = "espirometrista"
        session.save()

        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("espirometrista-agenda", html)
        self.assertIn('data-review-state="result-ready"', html)
        self.assertNotIn('<th class="col-status">Estado</th>', html)
        self.assertNotIn('data-history-link>Historia</a>', html)
        self.assertIn('class="agenda-print-action" data-print-link', html)
        actions_html = html[html.index('class="agenda-print-action" data-print-link') :]
        self.assertIn('data-report-form', actions_html)
        self.assertIn("clinic/js/dashboard-1.js", html)
        dashboard_js = static_asset_text("clinic/js/dashboard-1.js")
        self.assertLess(dashboard_js.index('function escapeHtml(value)'), dashboard_js.index('function updateReportUI(row, payload)'))

    def test_secretary_mode_prioritizes_attendance_and_hides_clinical_controls(self):
        session = self.client.session
        session["clinic_work_mode"] = "secretaria"
        session.save()

        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("secretary-mode-table", html)
        self.assertIn("Asistencia", html)
        self.assertIn("clinic/js/dashboard-1.js", html)
        self.assertIn("clinic/js/dashboard-2.js", html)
        self.assertIn("No llego", static_asset_text("clinic/js/dashboard-2.js"))
        self.assertIn('data-agenda-count="total"', html)
        self.assertIn('data-agenda-count="attended"', html)
        self.assertIn('data-agenda-count="no_show"', html)
        self.assertIn('data-agenda-count="waiting"', html)
        self.assertNotIn("Pegar Drapp", html)
        self.assertNotIn('data-inline-action="save_vitals_group"', html)
        self.assertNotIn("Resultado rapido:", html)
        self.assertNotIn('href="#agregar-paciente"', html)
        self.assertNotIn('<span class="waiting-elapsed"', html)
        self.assertIn('name="medical_control_today"', html)
        self.assertIn('data-inline-action="toggle_medical_control"', html)

    def test_dashboard_ignores_missing_storage_files_in_latest_report(self):
        result = SpirometryResult.objects.create(
            encounter=self.encounter,
            respiratory_pattern="Normal",
        )
        VitalSigns.objects.create(encounter=self.encounter, so2_rest=95, fc_rest=66)
        artifacts = build_reports_for_encounter(self.encounter)
        save_generated_report_artifacts(self.encounter, artifacts, self.user)
        report_attachment = self.encounter.generated_reports.first().attachment
        report_attachment.file.storage.delete(report_attachment.file.name)

        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 5)):
            response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("SUAREZ, MARIA JESUS", html)


class DashboardQuickAddTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="quick-add-test", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)

    def test_quick_add_without_time_uses_current_local_time(self):
        with (
            patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 18)),
            patch("clinic.views.timezone.localtime", return_value=datetime(2026, 6, 18, 14, 37, 44)),
        ):
            response = self.client.post(
                reverse("clinic:dashboard"),
                {
                    "patient_name": "Paciente Hora Auto",
                    "patient_dni": "",
                    "encounter_time": "",
                    "study_type": StudyType.CICLOMETRIA,
                    "coverage_type": CoverageType.PARTICULAR,
                    "distance_meters": "200",
                    "borg_final": "0",
                    "completed": "on",
                },
            )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.get(patient__full_name="PACIENTE HORA AUTO")
        self.assertEqual(encounter.encounter_date, date(2026, 6, 18))
        self.assertEqual(encounter.encounter_time, time(14, 37))
        self.assertFalse(encounter.attended)
        self.assertTrue(encounter.no_show)
        self.assertEqual(encounter.status, EncounterStatus.NO_LLEGO)

    def test_quick_add_keeps_manual_time_when_present(self):
        with patch("clinic.views.timezone.localtime", return_value=datetime(2026, 6, 18, 14, 37, 44)):
            response = self.client.post(
                reverse("clinic:dashboard"),
                {
                    "patient_name": "Paciente Hora Manual",
                    "encounter_time": "09:15",
                    "study_type": StudyType.CICLOMETRIA,
                    "coverage_type": CoverageType.PARTICULAR,
                    "distance_meters": "200",
                    "borg_final": "0",
                    "completed": "on",
                },
            )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.get(patient__full_name="PACIENTE HORA MANUAL")
        self.assertEqual(encounter.encounter_time, time(9, 15))
        self.assertTrue(encounter.no_show)

    def test_quick_add_can_mark_medical_control_today(self):
        session = self.client.session
        session["clinic_work_mode"] = "secretaria"
        session.save()

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "patient_name": "Paciente Control Hoy",
                "study_type": StudyType.CICLOMETRIA,
                "coverage_type": CoverageType.PARTICULAR,
                "distance_meters": "200",
                "borg_final": "1",
                "completed": "on",
                "no_show": "on",
                "medical_control_today": "on",
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.get(patient__full_name="PACIENTE CONTROL HOY")
        self.assertTrue(encounter.medical_control_today)

    def test_secretary_quick_add_works_without_hidden_clinical_fields(self):
        session = self.client.session
        session["clinic_work_mode"] = "secretaria"
        session.save()

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "patient_name": "LAUTARO",
                "study_type": StudyType.CICLOMETRIA,
                "coverage_type": CoverageType.PARTICULAR,
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.get(patient__full_name="LAUTARO")
        self.assertEqual(encounter.walk_test.distance_meters, 200)
        self.assertEqual(encounter.walk_test.borg_final, 1)

    def test_quick_add_with_incomplete_rest_vitals_stays_not_attended(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "patient_name": "Paciente Con Signos",
                "encounter_time": "10:00",
                "study_type": StudyType.CICLOMETRIA,
                "coverage_type": CoverageType.PARTICULAR,
                "so2_rest": "95",
                "distance_meters": "200",
                "borg_final": "0",
                "completed": "on",
                "no_show": "on",
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.get(patient__full_name="PACIENTE CON SIGNOS")
        self.assertFalse(encounter.attended)
        self.assertTrue(encounter.no_show)
        self.assertEqual(encounter.status, EncounterStatus.NO_LLEGO)

    def test_quick_add_with_complete_rest_vitals_starts_attended(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "patient_name": "Paciente Con Signos Completos",
                "encounter_time": "10:10",
                "study_type": StudyType.CICLOMETRIA,
                "coverage_type": CoverageType.PARTICULAR,
                "so2_rest": "95",
                "fc_rest": "74",
                "distance_meters": "200",
                "borg_final": "0",
                "completed": "on",
                "no_show": "on",
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.get(patient__full_name="PACIENTE CON SIGNOS COMPLETOS")
        self.assertTrue(encounter.attended)
        self.assertFalse(encounter.no_show)
        self.assertEqual(encounter.status, EncounterStatus.CARGADA)

    def test_quick_add_accepts_custom_referring_physician_name(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "patient_name": "Paciente Con Doctor Libre",
                "encounter_time": "11:15",
                "study_type": StudyType.CICLOMETRIA,
                "coverage_type": CoverageType.PARTICULAR,
                "referring_physician": "Dra. Nueva Propuesta",
                "distance_meters": "200",
                "borg_final": "0",
                "completed": "on",
                "no_show": "on",
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        encounter = Encounter.objects.select_related("referring_physician").get(patient__full_name="PACIENTE CON DOCTOR LIBRE")
        self.assertIsNotNone(encounter.referring_physician)
        self.assertEqual(encounter.referring_physician.full_name, "DRA. Nueva Propuesta")
        self.assertTrue(ReferringPhysician.objects.filter(full_name__iexact="DRA. Nueva Propuesta").exists())

    def test_existing_dni_never_overwrites_canonical_patient_name(self):
        patient = Patient.objects.create(full_name="PEREZ, JUAN", dni="30111222")

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "patient_name": "NOMBRE OCR EQUIVOCADO",
                "patient_dni": "30.111.222",
                "encounter_time": "12:00",
                "study_type": StudyType.CICLOMETRIA,
                "coverage_type": CoverageType.PARTICULAR,
                "distance_meters": "200",
                "borg_final": "0",
                "completed": "on",
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        patient.refresh_from_db()
        self.assertEqual(patient.full_name, "PEREZ, JUAN")
        self.assertTrue(Encounter.objects.filter(patient=patient, encounter_time=time(12, 0)).exists())

    def test_quick_add_reuses_deleted_patient_identity_without_restoring_old_encounters(self):
        patient = Patient.objects.create(full_name="PEREZ, JUAN", dni="30111222")
        old_encounter = Encounter.objects.create(
            patient=patient,
            encounter_date=date(2026, 5, 1),
            study_type=StudyType.ESPIROMETRIA,
            coverage_type=CoverageType.PARTICULAR,
        )
        patient.soft_delete(deleted_by=self.user)

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "patient_name": "PEREZ, JUAN",
                "patient_dni": "30.111.222",
                "encounter_time": "12:30",
                "study_type": StudyType.CICLOMETRIA,
                "coverage_type": CoverageType.PARTICULAR,
                "distance_meters": "200",
                "borg_final": "0",
                "completed": "on",
            },
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        patient.refresh_from_db()
        old_encounter.refresh_from_db()
        self.assertIsNone(patient.deleted_at)
        self.assertIsNotNone(old_encounter.deleted_at)
        self.assertEqual(Encounter.objects.filter(patient=patient).count(), 1)

    def test_quick_add_requires_a_choice_for_existing_dni(self):
        patient = Patient.objects.create(full_name="PEREZ, JUAN", dni="30111222")
        payload = {
            "action": "quick_add",
            "patient_name": "NOMBRE OCR EQUIVOCADO",
            "patient_dni": "30.111.222",
            "encounter_time": "12:00",
            "study_type": StudyType.CICLOMETRIA,
            "coverage_type": CoverageType.PARTICULAR,
        }

        response = self.client.post(reverse("clinic:dashboard"), payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Encounter.objects.count(), 0)
        self.assertContains(response, "Posible paciente existente")
        self.assertContains(response, "PEREZ, JUAN")

        response = self.client.post(
            reverse("clinic:dashboard"),
            {**payload, "duplicate_action": f"use_existing:{patient.pk}"},
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        patient.refresh_from_db()
        self.assertEqual(patient.full_name, "PEREZ, JUAN")
        self.assertEqual(Encounter.objects.get().patient_id, patient.pk)

    def test_quick_add_allows_creating_a_different_patient_with_similar_name(self):
        Patient.objects.create(full_name="PEREZ, JUAN")
        payload = {
            "action": "quick_add",
            "patient_name": "Perez Juan Carlos",
            "encounter_time": "12:15",
            "study_type": StudyType.CICLOMETRIA,
            "coverage_type": CoverageType.PARTICULAR,
        }

        response = self.client.post(reverse("clinic:dashboard"), payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nombre muy parecido")
        self.assertEqual(Patient.objects.count(), 1)

        response = self.client.post(
            reverse("clinic:dashboard"),
            {**payload, "duplicate_action": "create_new"},
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        self.assertEqual(Patient.objects.filter(full_name="PEREZ JUAN CARLOS").count(), 1)

    def test_quick_add_same_name_requires_a_new_dni_for_a_new_history(self):
        patient = Patient.objects.create(full_name="PEREZ, JUAN", dni="30111222")
        payload = {
            "action": "quick_add",
            "patient_name": "Perez Juan",
            "encounter_time": "12:15",
            "study_type": StudyType.CICLOMETRIA,
            "coverage_type": CoverageType.PARTICULAR,
        }

        response = self.client.post(reverse("clinic:dashboard"), payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DNI de esta historia")
        self.assertContains(response, "30.111.222")

        response = self.client.post(
            reverse("clinic:dashboard"),
            {**payload, "duplicate_action": "create_new"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "completa un DNI distinto")
        self.assertEqual(Patient.objects.count(), 1)

        response = self.client.post(
            reverse("clinic:dashboard"),
            {**payload, "patient_dni": "30.111.223", "duplicate_action": "create_new"},
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        self.assertEqual(Patient.objects.count(), 2)
        self.assertTrue(Encounter.objects.filter(patient__dni="30111223").exists())
        self.assertEqual(Encounter.objects.exclude(patient=patient).count(), 1)


class PatientCreateDuplicateWarningTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="patient-create-duplicate", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)

    def test_patient_create_offers_existing_history_for_matching_dni(self):
        patient = Patient.objects.create(full_name="LOPEZ, ANA", dni="28123456")
        payload = {"full_name": "ANA OCR", "dni": "28.123.456", "phone": "", "notes": ""}

        response = self.client.post(reverse("clinic:patient_create"), payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Posible paciente existente")
        self.assertEqual(Patient.objects.count(), 1)

        response = self.client.post(
            reverse("clinic:patient_create"),
            {**payload, "duplicate_action": f"open_existing:{patient.pk}"},
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[patient.pk]))
        # Reusing an existing history must also render the destination page.
        # A redirect alone can hide a production-only failure in the history view.
        response = self.client.get(reverse("clinic:patient_detail", args=[patient.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "LOPEZ, ANA")
        self.assertEqual(Patient.objects.count(), 1)

    def test_patient_create_same_name_requires_a_new_dni_for_a_new_history(self):
        Patient.objects.create(full_name="LOPEZ, ANA", dni="28123456")
        payload = {"full_name": "Lopez Ana", "dni": "", "phone": "", "notes": ""}

        response = self.client.post(reverse("clinic:patient_create"), payload)
        self.assertEqual(response.status_code, 200)

        response = self.client.post(
            reverse("clinic:patient_create"),
            {**payload, "duplicate_action": "create_new"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "completa un DNI distinto")
        self.assertEqual(Patient.objects.count(), 1)



class PatientIdentityHintTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="identity-hints", password="secret123")
        self.patient = Patient.objects.create(
            full_name="PEREZ, ANA",
            dni="28123456",
            phone="+54 2657 123456",
            birth_date=date(1980, 5, 14),
        )
        Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 7, 22),
            encounter_time=time(10, 0),
            study_type=StudyType.ESPIROMETRIA,
            coverage_type=CoverageType.MUTUAL,
            coverage_name="GRASSI",
            status=EncounterStatus.NO_LLEGO,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_dni_is_primary_and_other_identity_signals_are_visible(self):
        matches = find_possible_patient_duplicates(
            "Perez, Ana",
            "28.123.456",
            phone="542657123456",
            birth_date=date(1980, 5, 14),
            coverage_name="GRASSI",
        )

        self.assertEqual(len(matches), 1)
        match = matches[0]
        self.assertTrue(match["same_dni"])
        self.assertTrue(match["same_phone"])
        self.assertTrue(match["same_birth_date"])
        self.assertTrue(match["same_name"])
        self.assertTrue(match["same_coverage"])
        self.assertIn("DNI coincide", match["match_summary"])
        self.assertIn("Telefono coincide", match["match_summary"])
        self.assertEqual(match["coverage_hint"], "GRASSI")


class DoctorReviewViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="review-test", password="secret123")
        grant_clinic_permissions(self.user, "review_medically")
        self.patient = Patient.objects.create(full_name="SIPOLLONI, FELISA", dni=None)
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 4),
            encounter_time=time(16, 35),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_review_refreshes_legacy_suggestion_without_changing_manual_result(self):
        self.client.force_login(self.user)
        result = SpirometryResult.objects.create(
            encounter=self.encounter,
            respiratory_pattern="Obstructivo",
            obstruction_grade="Leve",
            suggested_code="RM",
            suggested_bronchodilator_positive=True,
            suggested_bronchodilator_reason="Lectura anterior incorrecta.",
        )
        Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="estudio.pdf",
            file="encounters/test/estudio.pdf",
            mime_type="application/pdf",
        )
        extracted_text = (
            "Parametros LLN Teor. Best %Teor. Z-score PRE #1 PRE #2 PRE #3 POST %Teor. %Cam\n"
            "FVC L -0,03 0,60 0,75 125 0,41 0,75 0,73 122 -3\n"
            "FEV1 L 0,18 0,65 0,75 115 0,41 0,75 0,73 112 -3\n"
            "FEV1/FVC % 85 97 100 103 0,32 100 100 103 0"
        )
        review_url = reverse("clinic:doctor_review_detail", args=[self.encounter.pk])
        preview_url = reverse("clinic:doctor_review_preview_api", args=[self.encounter.pk])
        with (
            patch("clinic.views.review.build_result_preview_images", return_value=[]),
            patch("clinic.pdf_intake.extract_pdf_text_content", return_value=extracted_text) as extract,
        ):
            first_response = self.client.get(review_url)
            second_response = self.client.get(review_url)
            extract.assert_not_called()
            first_html = first_response.content.decode("utf-8")
            self.assertIn("clinic/css/doctor_review_detail.css", first_html)
            self.assertRegex(
                static_asset_text("clinic/css/doctor_review_detail.css"),
                r"\.pdf-preview-loading\[hidden\]\s*\{\s*display:\s*none;\s*\}",
            )
            for response in (first_response, second_response):
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["needs_auto_analysis"])
                self.assertIsNone(response.context["spirometry_suggestion"])
                self.assertNotContains(response, "Lectura anterior incorrecta.")

            preview_response = self.client.post(preview_url)
            self.assertEqual(preview_response.status_code, 200)
            self.assertTrue(preview_response.json()["ok"])
            extract.assert_called_once()

            refreshed_response = self.client.get(review_url)

        suggestion = refreshed_response.context["spirometry_suggestion"]
        self.assertEqual(suggestion["values"]["fev1"]["best"], 0.75)
        self.assertEqual(suggestion["values"]["fev1"]["post"], 0.73)
        self.assertFalse(suggestion["bronchodilator_positive"])
        self.assertNotContains(refreshed_response, "Lectura anterior incorrecta.")
        result.refresh_from_db()
        self.assertFalse(result.suggested_bronchodilator_positive)
        self.assertFalse(result.bronchodilator_positive)
        self.assertEqual(result.respiratory_pattern, "Obstructivo")

    def test_list_defaults_to_buenos_aires_calendar_date(self):
        self.client.force_login(self.user)

        with patch("clinic.views.timezone.localdate", return_value=date(2026, 7, 13)):
            response = self.client.get(reverse("clinic:doctor_review_list"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_date"], "2026-07-13")
        self.assertEqual(response.context["today"], date(2026, 7, 13))

    def test_review_shows_rest_and_post_vital_signs(self):
        self.client.force_login(self.user)
        VitalSigns.objects.create(
            encounter=self.encounter,
            so2_rest=97,
            fc_rest=74,
            so2_post=95,
            fc_post=108,
        )
        WalkTest.objects.create(
            encounter=self.encounter,
            completed=True,
            stopped=False,
            symptoms=False,
            borg_final=2,
        )

        response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Signos vitales de la atencion")
        self.assertContains(response, "En reposo")
        self.assertContains(response, "Post caminata")
        self.assertContains(response, 'class="review-vital-value so2 is-ok"')
        self.assertContains(response, 'class="review-vital-value fc"')
        self.assertContains(response, "Prueba realizada con normalidad")
        self.assertContains(response, "Borg final 2/10")
        self.assertContains(response, "97")
        self.assertContains(response, "108")
        self.assertTrue(response.context["review_vitals"]["has_data"])
        self.assertEqual(response.context["review_vitals"]["post"]["so2"], 95)

    def test_review_marks_walk_for_attention_when_so2_falls(self):
        self.client.force_login(self.user)
        VitalSigns.objects.create(
            encounter=self.encounter,
            so2_rest=98,
            fc_rest=76,
            so2_post=86,
            fc_post=109,
        )
        WalkTest.objects.create(encounter=self.encounter, borg_final=7)

        response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="review-vital-value so2 is-alert"')
        self.assertContains(response, "Prueba con hallazgos a revisar")
        self.assertContains(response, "desaturacion al esfuerzo")
        self.assertContains(response, "Borg final 7/10")
        self.assertEqual(response.context["review_vitals"]["walk"]["tone"], "alert")

    def test_list_deduplicates_same_patient_same_day_and_keeps_latest_card(self):
        self.client.force_login(self.user)
        duplicate_patient = Patient.objects.create(full_name="THEO, CORNEJO", dni="59158072")
        Encounter.objects.create(
            patient=duplicate_patient,
            encounter_date=date(2026, 7, 14),
            encounter_time=time(12, 10),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )
        latest_encounter = Encounter.objects.create(
            patient=duplicate_patient,
            encounter_date=date(2026, 7, 14),
            encounter_time=time(12, 16),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.CARGADA,
            attended=True,
            attended_at=timezone.make_aware(datetime(2026, 7, 14, 12, 20)),
            created_by=self.user,
            updated_by=self.user,
        )
        Attachment.objects.create(
            encounter=latest_encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="theo.pdf",
            file="encounters/theo/theo.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
        )

        response = self.client.get(reverse("clinic:doctor_review_list"), {"date": "2026-07-14"})

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertEqual(html.count("THEO, CORNEJO"), 1)
        self.assertIn("Revisar PDF", html)
        self.assertNotIn("Abrir ficha", html)

    def test_upload_suggestion_does_not_become_medical_result(self):
        self.client.force_login(self.user)
        pdf_file = SimpleUploadedFile("felisa ñ resultado final.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        analysis = {
            "source": "browser-pdf-text",
            "code": "RM",
            "probability": 99,
            "summary": "99% probable RM. FVC debajo del LIN/LLN.",
            "bronchodilator_positive": True,
            "bronchodilator_reason": "Respuesta positiva sugerida por FEV1.",
            "values": {
                "fvc": {"lln": 1.75, "predicted": 2.69, "best": 1.65, "percent": 61},
                "fev1": {"lln": 1.36, "predicted": 1.98, "best": 1.58, "percent": 80},
                "fev1_fvc": {"lln": 65.5, "predicted": 77.1, "best": 95.8, "percent": 124},
            },
        }

        with patch("clinic.views.common.build_analysis_for_uploaded_result", return_value=analysis):
            response = self.client.post(
                reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
                {
                    "pdf_file": pdf_file,
                    "respiratory_result": "",
                    "analysis_payload_json": "{}",
                },
            )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.attended)
        self.assertFalse(self.encounter.no_show)
        self.assertEqual(self.encounter.status, EncounterStatus.CARGADA)
        self.assertEqual(self.encounter.spirometry_result.suggested_code, "RM")
        self.assertEqual(self.encounter.spirometry_result.respiratory_pattern, "")
        self.assertTrue(self.encounter.spirometry_result.suggested_bronchodilator_positive)
        self.assertFalse(self.encounter.spirometry_result.bronchodilator_positive)
        attachment = Attachment.objects.get(encounter=self.encounter, file_kind=AttachmentKind.PDF_RESULTADO)
        self.assertEqual(attachment.original_name, "felisa ñ resultado final.pdf")
        self.assertIn("felisa_n_resultado_final", attachment.file.name)
        self.assertNotIn("ñ", attachment.file.name)
        self.assertNotIn(" ", attachment.file.name)
        self.assertEqual(attachment.analysis_status, "detected")
        self.assertEqual(attachment.analysis_error, "")

    def test_next_upload_reads_file_without_deciding_medical_result(self):
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        session = self.client.session
        session["clinic_work_mode"] = "espirometrista"
        session.save()
        pdf_file = SimpleUploadedFile("resultado con ñ.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        analysis = {"source": "server-pdf-text", "code": "RL", "summary": "Sugerencia RL.", "values": {"fvc": {"best": 1.8}}}

        with patch("clinic.views.common.build_analysis_for_uploaded_result", return_value=analysis):
            response = self.client.post(
                reverse("clinic:doctor_review_upload_api", args=[self.encounter.pk]),
                {"pdf_file": pdf_file},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.attended)
        self.assertEqual(self.encounter.status, EncounterStatus.CARGADA)
        self.assertEqual(self.encounter.spirometry_result.suggested_code, "RL")
        self.assertEqual(self.encounter.spirometry_result.respiratory_pattern, "")
        attachment = Attachment.objects.get(encounter=self.encounter, file_kind=AttachmentKind.PDF_RESULTADO)
        self.assertIn("resultado_con_n", attachment.file.name)

        response = self.client.get(reverse("clinic:doctor_review_detail_api", args=[self.encounter.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["can_edit_file"])

    def test_next_upload_is_not_available_to_medical_session(self):
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        session = self.client.session
        session["clinic_work_mode"] = "medico"
        session.save()
        pdf_file = SimpleUploadedFile("resultado.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

        response = self.client.post(
            reverse("clinic:doctor_review_upload_api", args=[self.encounter.pk]),
            {"pdf_file": pdf_file},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Attachment.objects.filter(encounter=self.encounter).exists())

    def test_failed_file_read_keeps_original_upload_and_marks_retryable(self):
        self.client.force_login(self.user)
        pdf_file = SimpleUploadedFile("estudio.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

        with patch("clinic.views.common.build_analysis_for_uploaded_result", side_effect=RuntimeError("OCR unavailable")):
            response = self.client.post(
                reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
                {"pdf_file": pdf_file, "respiratory_result": "", "analysis_payload_json": "{}"},
            )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        attachment = Attachment.objects.get(encounter=self.encounter, file_kind=AttachmentKind.PDF_RESULTADO)
        self.assertTrue(bool(attachment.file.name))
        self.assertEqual(attachment.analysis_status, "failed")
        self.assertIn("archivo qued", attachment.analysis_error.lower())

        response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.assertContains(response, "Falló la lectura")

    def test_file_status_distinguishes_missing_uploaded_detected_and_resolved(self):
        self.assertEqual(get_result_file_status(self.encounter)["key"], "missing")
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="resultado.pdf",
            file="encounters/test/resultado.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status="uploaded",
        )
        self.assertEqual(get_result_file_status(self.encounter, attachment)["key"], "uploaded")

        attachment.analysis_status = "detected"
        attachment.save(update_fields=["analysis_status", "updated_at"])
        self.assertEqual(get_result_file_status(self.encounter, attachment)["key"], "detected")

        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")
        self.assertEqual(get_result_file_status(self.encounter, attachment)["key"], "resolved")

    def test_retry_read_updates_file_state_without_saving_medical_result(self):
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        session = self.client.session
        session["clinic_work_mode"] = "espirometrista"
        session.save()
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="resultado.pdf",
            file="encounters/test/resultado.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status="failed",
            analysis_error="No se detectaron datos clínicos legibles.",
        )
        analysis = {
            "source": "server-pdf-text",
            "code": "RM",
            "probability": 95,
            "summary": "Sugerencia disponible.",
            "values": {"fvc": {"best": 1.2}},
        }

        with patch("clinic.views.common.build_analysis_for_uploaded_result", return_value=analysis):
            response = self.client.post(
                reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
                {"action": "retry_pdf_analysis"},
            )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        attachment.refresh_from_db()
        self.encounter.refresh_from_db()
        self.assertEqual(attachment.analysis_status, "detected")
        self.assertEqual(attachment.analysis_error, "")
        self.assertEqual(self.encounter.spirometry_result.suggested_code, "RM")
        self.assertEqual(self.encounter.spirometry_result.respiratory_pattern, "")

    def test_review_list_shows_file_read_state(self):
        self.client.force_login(self.user)
        self.encounter.attended = True
        self.encounter.status = EncounterStatus.CARGADA
        self.encounter.save(update_fields=["attended", "status", "updated_at"])
        Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="resultado.pdf",
            file="encounters/test/resultado.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status="failed",
            analysis_error="No se detectaron datos clínicos legibles.",
        )

        response = self.client.get(
            reverse("clinic:doctor_review_list"),
            {"date": self.encounter.encounter_date.isoformat()},
        )

        self.assertContains(response, "Falló la lectura")

    def test_upload_autofills_missing_document_profile_and_replaces_random_name(self):
        self.client.force_login(self.user)
        self.patient.full_name = "ASDASDAS"
        self.patient.dni = None
        self.patient.save(update_fields=["full_name", "dni", "updated_at"])
        pdf_file = SimpleUploadedFile("palermo.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        analysis = {
            "source": "browser-pdf-text",
            "code": "N",
            "probability": 99,
            "summary": "99% probable N.",
            "values": {
                "fvc": {"lln": 1.79, "predicted": 2.50, "best": 2.37, "percent": 95},
                "fev1": {"lln": 1.48, "predicted": 2.11, "best": 2.34, "percent": 111},
                "fev1_fvc": {"lln": 67.9, "predicted": 78.6, "best": 98.7, "percent": 125},
            },
            "snapshot": {
                "patient_code": "12345678",
                "dni": "12345678",
                "last_name": "MARTIN",
                "first_name": "PALERMO",
                "full_name": "MARTIN, PALERMO",
                "birth_date": date(1970, 11, 23),
                "age_reported": 23,
                "gender": "Femenino",
                "height_cm": 154,
                "weight_kg": "100",
                "bmi": "42.17",
                "ethnicity": "Caucasico",
                "smoking_status": "No fumador",
            },
        }

        with patch("clinic.views.common.build_analysis_for_uploaded_result", return_value=analysis):
            response = self.client.post(
                reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
                {
                    "pdf_file": pdf_file,
                    "respiratory_result": "",
                    "analysis_payload_json": "{}",
                },
            )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.full_name, "MARTIN, PALERMO")
        self.assertEqual(self.patient.dni, "12345678")
        self.assertEqual(self.patient.patient_code, "12345678")
        self.assertEqual(self.patient.last_name, "MARTIN")
        self.assertEqual(self.patient.first_name, "PALERMO")
        self.assertEqual(self.patient.birth_date, date(1970, 11, 23))
        self.assertEqual(self.patient.age_reported, 55)
        self.assertEqual(self.patient.gender, "Femenino")
        self.assertEqual(self.patient.height_cm, 154)
        self.assertEqual(str(self.patient.bmi), "42.17")

    def test_save_review_re_reads_existing_pdf_and_autofills_profile(self):
        self.client.force_login(self.user)
        Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="castro.pdf",
            file="encounters/45/castro.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
        )
        analysis = {
            "source": "server-pdf-text",
            "code": "RS",
            "probability": 99,
            "summary": "99% probable RS.",
            "values": {
                "fvc": {"lln": 1.96, "predicted": 2.90, "best": 0.68, "percent": 23},
                "fev1": {"lln": 1.62, "predicted": 2.23, "best": 0.59, "percent": 26},
                "fev1_fvc": {"lln": 66.1, "predicted": 77.7, "best": 86.8, "percent": 112},
            },
            "snapshot": {
                "patient_code": "12231324",
                "dni": "12231324",
                "last_name": "CASTRO",
                "first_name": "ARGENTINA",
                "full_name": "CASTRO, ARGENTINA",
                "birth_date": date(1955, 12, 25),
                "age_reported": 70,
                "gender": "Femenino",
                "height_cm": 165,
                "weight_kg": "63",
                "bmi": "23.14",
                "ethnicity": "Caucásico",
            },
        }

        self.patient.full_name = "CASTRO ARGENTINA"
        self.patient.dni = "12231324"
        self.patient.save(update_fields=["full_name", "dni", "updated_at"])
        with patch("clinic.views.common.build_analysis_for_uploaded_result", return_value=analysis):
            response = self.client.post(
                reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
                {
                    "pdf_file": "",
                    "respiratory_result": "RS",
                    "analysis_payload_json": "",
                },
            )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.gender, "Femenino")
        self.assertEqual(self.patient.birth_date, date(1955, 12, 25))
        self.assertEqual(self.patient.age_reported, 70)
        self.assertEqual(self.patient.height_cm, 165)
        self.assertEqual(str(self.patient.bmi), "23.14")

    def test_save_review_persists_manual_bronchodilator_flag(self):
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        session = self.client.session
        session["clinic_work_mode"] = "espirometrista"
        session.save()

        response = self.client.post(
            reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
            {
                "pdf_file": "",
                "respiratory_result": "RM",
                "bronchodilator_positive": "on",
                "analysis_payload_json": "",
            },
        )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.spirometry_result.bronchodilator_positive)

    def test_medico_sees_bronchodilator_as_read_only_and_preserves_value(self):
        SpirometryResult.objects.create(encounter=self.encounter, bronchodilator_positive=True)
        self.client.force_login(self.user)
        session = self.client.session
        session["clinic_work_mode"] = "medico"
        session.save()

        response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Broncodilatador positivo")
        self.assertNotContains(response, "Marcar broncodilatador positivo en el informe")
        self.assertNotContains(response, "Subir PDF o foto")
        self.assertNotContains(response, "Nota breve para el medico")

        response = self.client.post(
            reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
            {"pdf_file": "", "respiratory_result": "RM", "analysis_payload_json": ""},
        )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.spirometry_result.bronchodilator_positive)


class DoctorReviewNavigationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="doctor-nav", password="secret123")
        grant_clinic_permissions(self.user, "review_medically")
        self.client.force_login(self.user)
        self.today = date(2026, 6, 28)

        self.current_patient = Patient.objects.create(full_name="PACIENTE ACTUAL", dni="11111111")
        self.next_patient = Patient.objects.create(full_name="PACIENTE SIGUIENTE", dni="22222222")
        self.done_patient = Patient.objects.create(full_name="PACIENTE RESUELTO", dni="33333333")

        self.current_encounter = Encounter.objects.create(
            patient=self.current_patient,
            encounter_date=self.today,
            encounter_time=time(15, 0),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.CARGADA,
            attended=True,
            attended_at=timezone.make_aware(datetime(2026, 6, 28, 15, 5)),
            created_by=self.user,
            updated_by=self.user,
        )
        self.next_encounter = Encounter.objects.create(
            patient=self.next_patient,
            encounter_date=self.today,
            encounter_time=time(15, 20),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.CARGADA,
            attended=True,
            attended_at=timezone.make_aware(datetime(2026, 6, 28, 15, 12)),
            created_by=self.user,
            updated_by=self.user,
        )
        self.done_encounter = Encounter.objects.create(
            patient=self.done_patient,
            encounter_date=self.today,
            encounter_time=time(15, 40),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.REVISADA,
            attended=True,
            attended_at=timezone.make_aware(datetime(2026, 6, 28, 15, 30)),
            created_by=self.user,
            updated_by=self.user,
        )

        Attachment.objects.create(
            encounter=self.current_encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="actual.pdf",
            file="encounters/current/actual.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
        )
        Attachment.objects.create(
            encounter=self.next_encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="next.pdf",
            file="encounters/next/next.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
        )
        Attachment.objects.create(
            encounter=self.done_encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="done.pdf",
            file="encounters/done/done.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
        )

    def test_review_detail_exposes_queue_context(self):
        response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.current_encounter.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["review_queue"]["pending_total"], 2)
        self.assertEqual(response.context["review_queue"]["remaining_after_current"], 2)
        self.assertIsNone(response.context["previous_review_encounter"])
        self.assertEqual(response.context["next_review_encounter"].pk, self.next_encounter.pk)

    def test_review_queue_state_returns_next_pending_patient(self):
        response = self.client.get(reverse("clinic:doctor_review_queue_state", args=[self.current_encounter.pk]))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["pending_total"], 2)
        self.assertTrue(payload["current_is_pending"])
        self.assertEqual(payload["remaining_after_current"], 2)
        self.assertIsNone(payload["previous_encounter_id"])
        self.assertEqual(payload["previous_encounter_name"], "")
        self.assertEqual(payload["previous_encounter_label"], "")
        self.assertEqual(payload["next_encounter_id"], self.next_encounter.pk)
        self.assertEqual(payload["next_encounter_name"], "PACIENTE SIGUIENTE")
        self.assertEqual(payload["next_encounter_label"], "15:20 - PACIENTE SIGUIENTE")
        self.assertIn("private", response.headers["Cache-Control"])
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_queue_only_fetches_pending_studies_with_pdf_or_photo(self):
        self.next_encounter.attachments.update(file_kind=AttachmentKind.FOTO_RESULTADO)
        omitted = Encounter.objects.create(
            patient=self.done_patient,
            encounter_date=self.today,
            status=EncounterStatus.CARGADA,
            attended=True,
        )
        Attachment.objects.create(
            encounter=omitted,
            file_kind=AttachmentKind.INFORME_PDF,
            original_name="only-report.pdf",
            file="encounters/test/only-report.pdf",
        )
        with self.assertNumQueries(1):
            queue = build_doctor_review_queue(self.today, self.next_encounter)
            self.assertEqual(
                [row.pk for row in queue["pending_encounters"]],
                [self.current_encounter.pk, self.next_encounter.pk],
            )
            self.assertEqual(queue["previous_encounter"].patient.full_name, self.current_patient.full_name)
            self.assertEqual(queue["previous_encounter"].encounter_time, self.current_encounter.encounter_time)
            self.assertIsNone(queue["next_encounter"])

    def test_queue_state_rejects_authenticated_user_without_review_permission(self):
        other_user = get_user_model().objects.create_user(username="without-review-permission")
        self.client.force_login(other_user)
        response = self.client.get(reverse("clinic:doctor_review_queue_state", args=[self.current_encounter.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, self.next_patient.full_name, status_code=403)

    def test_review_search_preserves_global_counters_for_duplicate_encounters(self):
        duplicate = Encounter.objects.create(
            patient=self.current_patient,
            encounter_date=self.today,
            status=EncounterStatus.REVISADA,
            attended=True,
        )
        SpirometryResult.objects.create(encounter=duplicate, respiratory_pattern="Normal")
        response = self.client.get(reverse("clinic:doctor_review_list"), {"q": self.next_patient.full_name})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["review_counters"], {"pending": 1, "missing_pdf": 0, "done": 2})
        self.assertEqual(response.context["page_obj"][0]["encounter"].pk, self.next_encounter.pk)

    def test_queue_decreases_only_after_saving_a_final_result(self):
        first_state = self.client.get(
            reverse("clinic:doctor_review_queue_state", args=[self.current_encounter.pk])
        ).json()
        self.assertEqual(first_state["pending_total"], 2)

        with patch("clinic.views.common.build_analysis_for_uploaded_result", return_value={}):
            response = self.client.post(
                reverse("clinic:doctor_review_detail", args=[self.current_encounter.pk]),
                {
                    "pdf_file": "",
                    "respiratory_result": "N",
                    "analysis_payload_json": "",
                },
            )

        self.assertRedirects(
            response,
            reverse("clinic:doctor_review_detail", args=[self.current_encounter.pk]),
        )
        self.current_encounter.refresh_from_db()
        self.assertEqual(self.current_encounter.status, EncounterStatus.REVISADA)

        final_state = self.client.get(
            reverse("clinic:doctor_review_queue_state", args=[self.current_encounter.pk])
        ).json()
        self.assertEqual(final_state["pending_total"], 1)
        self.assertFalse(final_state["current_is_pending"])
        self.assertEqual(final_state["next_encounter_id"], self.next_encounter.pk)


class TechnicianNotesTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="technician-notes", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda", "review_medically")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="NOTAS, PACIENTE", dni="44555666")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 7, 20),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_espirometrist_note_is_saved_and_visible_in_medical_review(self):
        response = self.client.post(
            reverse("clinic:encounter_technician_notes", args=[self.encounter.pk]),
            {
                "technician_notes": "Paciente con tos durante la prueba.",
                "medical_control_today": "on",
            },
        )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.technician_notes, "Paciente con tos durante la prueba.")
        self.assertTrue(self.encounter.medical_control_today)
        detail_response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.assertContains(detail_response, "Nota breve para el medico")
        self.assertContains(detail_response, "Paciente con tos durante la prueba.")
        self.assertContains(detail_response, "CONTROL MEDICO HOY")

    def test_medical_mode_cannot_modify_technician_note(self):
        mode_response = self.client.post(
            reverse("clinic:set_work_mode"),
            {"work_mode": "medico"},
        )
        self.assertRedirects(mode_response, reverse("clinic:doctor_review_list"))

        response = self.client.post(
            reverse("clinic:encounter_technician_notes", args=[self.encounter.pk]),
            {"technician_notes": "No debe guardarse."},
        )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.technician_notes, "")

    def test_medical_mode_renders_note_as_read_only_without_edit_controls(self):
        self.encounter.technician_notes = "Refiere dolor al respirar."
        self.encounter.medical_control_today = True
        self.encounter.save(update_fields=["technician_notes", "medical_control_today", "updated_at"])
        self.client.post(reverse("clinic:set_work_mode"), {"work_mode": "medico"})

        response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))

        self.assertContains(response, "Refiere dolor al respirar.")
        self.assertNotContains(response, 'name="technician_notes"')
        self.assertNotContains(response, "Guardar nota")
        self.assertNotContains(response, 'name="medical_control_today"')


class DrappImportDeduplicationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="dedupe-test", password="secret123")

    def create_encounter(self, full_name="ORUETTA, RAMONA", dni="", encounter_date=date(2026, 6, 4)):
        patient = Patient.objects.create(full_name=full_name, dni=dni or None)
        return Encounter.objects.create(
            patient=patient,
            encounter_date=encounter_date,
            encounter_time=time(15, 0),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_skips_same_name_on_same_day_even_if_time_changes(self):
        self.create_encounter()

        created, skipped = import_drapp_rows(
            [
                {
                    "patient_name": "Oruetta, Ramona",
                    "coverage_raw": "Particular",
                    "practice_raw": "Espirometria",
                    "datetime_raw": "16:30",
                    "phone": "",
                    "dni": "",
                    "agenda_date": date(2026, 6, 4),
                }
            ],
            self.user,
        )

        self.assertEqual(created, 0)
        self.assertEqual(skipped, 1)
        self.assertEqual(Encounter.objects.filter(encounter_date=date(2026, 6, 4)).count(), 1)

    def test_skips_same_dni_on_same_day_even_if_name_has_ocr_prefix(self):
        self.create_encounter(full_name="ORUETTA, RAMONA", dni="42999801")

        created, skipped = import_drapp_rows(
            [
                {
                    "patient_name": "O ORUETTA, RAMONA",
                    "coverage_raw": "Particular",
                    "practice_raw": "Cicloespirometria",
                    "datetime_raw": "17:00",
                    "phone": "",
                    "dni": "42.999.801",
                    "agenda_date": date(2026, 6, 4),
                }
            ],
            self.user,
        )

        self.assertEqual(created, 0)
        self.assertEqual(skipped, 1)
        self.assertEqual(Encounter.objects.filter(patient__dni="42999801").count(), 1)

    def test_allows_same_patient_on_another_day(self):
        self.create_encounter(full_name="ORUETTA, RAMONA", dni="42999801")

        created, skipped = import_drapp_rows(
            [
                {
                    "patient_name": "ORUETTA, RAMONA",
                    "coverage_raw": "Particular",
                    "practice_raw": "Cicloespirometria",
                    "datetime_raw": "15:00",
                    "phone": "",
                    "dni": "42999801",
                    "agenda_date": date(2026, 6, 5),
                }
            ],
            self.user,
        )

        self.assertEqual(created, 1)
        self.assertEqual(skipped, 0)
        self.assertEqual(Encounter.objects.filter(patient__dni="42999801").count(), 2)
        imported = Encounter.objects.get(patient__dni="42999801", encounter_date=date(2026, 6, 5))
        self.assertTrue(imported.no_show)
        self.assertFalse(imported.attended)
        self.assertEqual(imported.status, EncounterStatus.NO_LLEGO)

    def test_import_does_not_reuse_a_history_only_because_the_name_matches(self):
        patient = self.create_encounter(
            full_name="PEREZ, MARIA", dni="11111111", encounter_date=date(2026, 6, 4)
        ).patient
        patient.phone = "+542657111111"
        patient.save(update_fields=["phone", "updated_at"])

        created, skipped = import_drapp_rows(
            [
                {
                    "patient_name": "PEREZ, MARIA",
                    "coverage_raw": "Particular",
                    "practice_raw": "Espirometria",
                    "datetime_raw": "15:00",
                    "phone": "+542657222222",
                    "dni": "",
                    "agenda_date": date(2026, 6, 5),
                }
            ],
            self.user,
        )

        self.assertEqual((created, skipped), (1, 0))
        imported = Encounter.objects.get(encounter_date=date(2026, 6, 5))
        self.assertNotEqual(imported.patient_id, patient.pk)
        self.assertEqual(imported.patient.phone, "+542657222222")

    def test_preview_warns_about_existing_history_without_blocking_another_day(self):
        self.create_encounter(full_name="ORUETTA, RAMONA", dni="42999801")

        preview, _ = build_drapp_import_preview(
            [
                {
                    "patient_name": "ORUETTA, RAMONA",
                    "dni": "42.999.801",
                    "phone": "",
                    "coverage_raw": "Particular",
                    "practice_raw": "Cicloespirometria",
                    "datetime_raw": "15:00",
                    "agenda_date": date(2026, 6, 5),
                }
            ]
        )

        self.assertTrue(preview[0]["valid"])
        self.assertFalse(preview[0]["duplicate"])
        self.assertIn("Posible historia existente", preview[0]["warning"])

    def test_import_reuses_deleted_patient_identity_without_restoring_old_encounters(self):
        old_encounter = self.create_encounter(full_name="ORUETTA, RAMONA", dni="42999801")
        patient = old_encounter.patient
        patient.soft_delete(deleted_by=self.user)

        created, skipped = import_drapp_rows(
            [
                {
                    "patient_name": "ORUETTA, RAMONA",
                    "coverage_raw": "Particular",
                    "practice_raw": "Cicloespirometria",
                    "datetime_raw": "15:00",
                    "phone": "",
                    "dni": "42.999.801",
                    "agenda_date": date(2026, 6, 5),
                }
            ],
            self.user,
        )

        patient.refresh_from_db()
        old_encounter.refresh_from_db()
        self.assertEqual((created, skipped), (1, 0))
        self.assertIsNone(patient.deleted_at)
        self.assertIsNotNone(old_encounter.deleted_at)
        self.assertTrue(Encounter.objects.filter(patient=patient, encounter_date=date(2026, 6, 5)).exists())

    def test_allows_same_name_with_different_dni_on_same_day(self):
        self.create_encounter(full_name="PEREZ, MARIA", dni="11111111")

        created, skipped = import_drapp_rows(
            [
                {
                    "patient_name": "PEREZ, MARIA",
                    "coverage_raw": "Particular",
                    "practice_raw": "Espirometria",
                    "datetime_raw": "16:00",
                    "phone": "",
                    "dni": "22222222",
                    "agenda_date": date(2026, 6, 4),
                }
            ],
            self.user,
        )

        self.assertEqual((created, skipped), (1, 0))
        self.assertEqual(Encounter.objects.filter(encounter_date=date(2026, 6, 4)).count(), 2)
        self.assertTrue(Encounter.objects.filter(patient__dni="22222222").exists())

    def test_rejects_practice_text_as_patient_name(self):
        created, skipped = import_drapp_rows(
            [
                {
                    "patient_name": "ESPIROMETRIA, CENTRO RESPIRATORIO",
                    "coverage_raw": "Particular",
                    "practice_raw": "Espirometria",
                    "datetime_raw": "16:00",
                    "phone": "",
                    "dni": "6484284",
                    "agenda_date": date(2026, 6, 4),
                }
            ],
            self.user,
        )

        self.assertEqual((created, skipped), (0, 1))
        self.assertFalse(Patient.objects.exists())

    def test_display_uniques_existing_duplicate_encounters(self):
        patient = Patient.objects.create(full_name="O ORUETTA, RAMONA", dni="42999801")
        first = Encounter.objects.create(
            patient=patient,
            encounter_date=date(2026, 6, 4),
            encounter_time=time(15, 0),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
        )
        Encounter.objects.create(
            patient=patient,
            encounter_date=date(2026, 6, 4),
            encounter_time=time(16, 0),
            study_type=StudyType.ESPIROMETRIA,
            coverage_type=CoverageType.MUTUAL,
            status=EncounterStatus.PENDIENTE,
        )

        unique = unique_encounters_by_patient_day(
            Encounter.objects.select_related("patient").order_by("encounter_time")
        )

        self.assertEqual(unique, [first])


class PdfPreviewCacheTests(SimpleTestCase):
    def pdf_bytes(self, page_count):
        content = BytesIO()
        with pdfium.PdfDocument.new() as document:
            for _ in range(page_count):
                document.new_page(100, 100).close()
            document.save(content)
        return content.getvalue()

    def test_complete_preview_reuses_pages_without_reopening_remote_pdf(self):
        storage = Mock()
        storage.path.side_effect = NotImplementedError
        original = self.pdf_bytes(2)
        field = SimpleNamespace(name="synthetic.pdf", storage=storage, open=Mock(side_effect=lambda _: BytesIO(original)))
        attachment = SimpleNamespace(pk=123, file=field)

        with TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root, USE_SUPABASE_STORAGE=True):
            # OCR may have already saved only the first page.
            legacy_dir = Path(root) / "previews" / "attachment_123"
            legacy_dir.mkdir(parents=True)
            Image.new("RGB", (1, 1)).save(legacy_dir / "page-1.png")

            first = build_pdf_preview_images(attachment)
            self.assertEqual([page["index"] for page in first], [1, 2])
            self.assertTrue(all(page["url"].startswith("data:image/png;base64,") for page in first))
            self.assertEqual(build_pdf_preview_images(attachment), first)
            field.open.assert_called_once_with("rb")

            next(legacy_dir.glob("pdf-*/page-2.png")).unlink()
            self.assertEqual(build_pdf_preview_images(attachment), first)
            self.assertEqual(field.open.call_count, 2)

            replacement = self.pdf_bytes(1)
            field.name = "synthetic-replacement.pdf"
            field.open.side_effect = lambda _: BytesIO(replacement)
            self.assertEqual([page["index"] for page in build_pdf_preview_images(attachment)], [1])
            self.assertEqual(field.open.call_count, 3)

    def test_local_preview_urls_follow_numeric_page_order(self):
        with TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root, MEDIA_URL="/media/", USE_SUPABASE_STORAGE=False):
            source = Path(root) / "synthetic.pdf"
            source.write_bytes(self.pdf_bytes(12))
            storage = Mock()
            storage.path.return_value = str(source)
            field = SimpleNamespace(name=source.name, storage=storage, open=Mock())
            attachment = SimpleNamespace(pk=124, file=field)

            pages = build_pdf_preview_images(attachment)
            self.assertEqual([page["url"].rsplit("/", 1)[1] for page in pages], [f"page-{i}.png" for i in range(1, 13)])
            for page in pages:
                self.assertTrue((Path(root) / page["url"].removeprefix("/media/")).is_file())
            field.open.assert_not_called()


class SpirometryPdfParsingTests(SimpleTestCase):
    def test_uploaded_scan_reuses_ocr_for_identity_and_labeled_post_values(self):
        rows = [
            ("Parametros", "LLN", "Teor.", "Best", "%Teor.", "Z-score", "PRE #1", "POST", "%Teor.", "%Cam"),
            ("FEV1", "1,6", "2,5", "2,0", "80", "-1,1", "2,0", "2,30", "92", "15"),
        ]
        items = [
            {"text": "Cod. paciente 90000001", "norm": "CODPACIENTE90000001", "x": 100, "y": 80},
            *[
                {"text": value, "norm": value.upper(), "x": 100 + column * 105, "y": 1400 + row * 30}
                for row, values in enumerate(rows)
                for column, value in enumerate(values)
            ],
        ]
        with (
            patch("clinic.pdf_intake.extract_pdf_text_content", return_value="") as read_text,
            patch("clinic.pdf_intake.ocr_items_from_pdf", return_value=items) as read_scan,
        ):
            analysis = build_uploaded_pdf_analysis("scan.pdf", attachment_id=7)

        read_text.assert_called_once_with("scan.pdf")
        read_scan.assert_called_once_with("scan.pdf", attachment_id=7)
        self.assertEqual(analysis["snapshot"]["patient_code"], "90000001")
        self.assertEqual(analysis["values"]["fev1"]["post"], 2.3)
        self.assertTrue(analysis["bronchodilator_positive"])

    def test_uploaded_pdf_with_identity_and_measurements_needs_only_one_text_read(self):
        text = "Cod. paciente 90000001\nFVC 2.50 3.20 1.80 56\nFEV1 1.80 2.60 1.00 38\nFEV1/FVC 70 81 55"
        with (
            patch("clinic.pdf_intake.extract_pdf_text_content", return_value=text) as read_text,
            patch("clinic.pdf_intake.ocr_items_from_pdf") as read_scan,
        ):
            analysis = build_uploaded_pdf_analysis("vector.pdf")

        read_text.assert_called_once_with("vector.pdf")
        read_scan.assert_not_called()
        self.assertEqual(analysis, build_analysis_from_text(text, source="server-pdf-text"))

    def test_low_lln_and_z_score_do_not_shift_best_or_post_columns(self):
        analysis = build_analysis_from_text(
            "%Teór. %Cam\n"
            "Parametros LLN Teór. %Teór. Z-score PRE #1 PRE #2 PRE #3 POST\n"
            "PRE\n"
            "Teóricos\n"
            "Best\n"
            "FVC L -0,03 0,60 0,75* 125 0,41 0,75 0,73* 122 -3\n"
            "FEV1 L 0,18 0,65 0,75* 115 0,41 0,75 0,73* 112 -3\n"
            "FEV1/FVC % 85 97 100* 103 0,32 100 100* 103 0"
        )
        self.assertEqual(analysis["values"]["fvc"]["lln"], -0.03)
        self.assertEqual(analysis["values"]["fev1"]["lln"], 0.18)
        for key in ("fvc", "fev1"):
            self.assertEqual(analysis["values"][key]["best"], 0.75)
            self.assertEqual(analysis["values"][key]["post"], 0.73)
        self.assertFalse(analysis["bronchodilator_positive"])

    def test_post_measurement_requires_column_header_and_consistent_triplet(self):
        pre_header = "Parametros LLN Teor. Best %Teor. Z-score PRE #1 PRE #2 PRE #3"
        incomplete_row = "FEV1 L 1,6 2,5 2,0 80 -1,1 2,0 1,98 1,95"
        valid_post_row = incomplete_row + " 2,30 92 15"
        for header, row, expected_post in (
            (pre_header, valid_post_row, None),
            (pre_header + " POST %Teor. %Cam", incomplete_row, None),
            (pre_header + " POST %Teor. %Cam", incomplete_row + " 92 15", None),
            (pre_header + " POST %Teor. %Cam", valid_post_row, 2.3),
        ):
            with self.subTest(row=row, expected_post=expected_post):
                values = extract_spirometry_numbers_from_text(f"{header}\n{row}")
                self.assertEqual(values["fev1"]["best"], 2.0)
                self.assertEqual(values["fev1"]["post"], expected_post)
                self.assertEqual(build_spirometry_analysis(values)["bronchodilator_positive"], expected_post is not None)

    def test_ocr_reads_labeled_post_without_using_fixed_column_positions(self):
        rows = [
            ("Parametros", "LLN", "Teor.", "Best", "%Teor.", "Z-score", "PRE #1", "POST", "%Teor.", "%Cam"),
            ("FEV1", "1,6", "2,5", "2,0", "80", "-1,1", "2,0", "2,30", "92", "15"),
        ]
        items = [
            {"text": value, "norm": value.upper(), "x": 100 + column * 105, "y": 1400 + row * 30}
            for row, values in enumerate(rows)
            for column, value in enumerate(values)
        ]
        with (
            patch("clinic.pdf_intake.extract_pdf_text_content", return_value=""),
            patch("clinic.pdf_intake.ocr_items_from_pdf", return_value=items),
        ):
            values = extract_spirometry_numbers_from_pdf("scan.pdf")

        self.assertEqual(values["fev1"]["best"], 2.0)
        self.assertEqual(values["fev1"]["post"], 2.3)
        self.assertTrue(build_spirometry_analysis(values)["bronchodilator_positive"])

    def test_restrictive_pdf_table_is_not_called_normal(self):
        analysis = build_analysis_from_text(
            "\n".join(
                [
                    "FVC FEV1 FEV1%",
                    "Fecha de visita 04/06/2026",
                    "Cod. paciente 5999253",
                    "Apellido SIPOLLONI",
                    "Nom. FELISA",
                    "Genero Femenino",
                    "Altura, cm 164",
                    "Peso, kg 88",
                    "BMI 32,72",
                    "Parametros LLN Teor. Best %Teor. Z-score PRE #1 PRE #2 PRE #3 POST %Teor. %Cam",
                    "FVC L 1,75 2,69 1,65* 61 -1,82 1,65 1,54* 57 -7",
                    "FEV1 L 1,36 1,98 1,58* 80 -1,07 1,58 1,49* 75 -6",
                    "FEV1/FVC % 65,5 77,1 95,8* 124 2,66 95,8 96,8* 126 1",
                ]
            ),
            source="browser-pdf-text",
        )

        self.assertEqual(analysis["values"]["fvc"]["lln"], 1.75)
        self.assertEqual(analysis["values"]["fvc"]["best"], 1.65)
        self.assertEqual(analysis["values"]["fvc"]["percent"], 61)
        self.assertEqual(analysis["values"]["fev1_fvc"]["best"], 95.8)
        self.assertEqual(analysis["code"], "RM")

    def test_uses_distinct_fev1_and_ratio_lines_for_mixed_pattern(self):
        values = extract_spirometry_numbers_from_text(
            "\n".join(
                [
                    "FVC 2.50 3.20 1.80 56",
                    "FEV1 1.80 2.60 1.00 38",
                    "FEV1/FVC 70 81 55",
                ]
            )
        )
        analysis = build_spirometry_analysis(values)

        self.assertEqual(values["fev1_fvc"]["lln"], 70)
        self.assertEqual(values["fev1_fvc"]["best"], 55)
        self.assertEqual(analysis["code"], "RMSOS")

    def test_does_not_call_normal_when_key_values_are_missing(self):
        analysis = build_spirometry_analysis(
            {
                "fvc": {"lln": None, "predicted": None, "best": None, "percent": None},
                "fev1": {"lln": None, "predicted": None, "best": None, "percent": None},
                "fev1_fvc": {"lln": None, "predicted": None, "best": None, "percent": None},
            }
        )

        self.assertEqual(analysis["code"], "")
        self.assertIsNone(analysis["probability"])

    def test_rejects_physically_impossible_repeated_rows(self):
        analysis = build_spirometry_analysis(
            {
                "fvc": {"lln": 4.0, "predicted": None, "best": 16.0, "percent": 77.0},
                "fev1": {"lln": 4.0, "predicted": None, "best": 16.0, "percent": 77.0},
                "fev1_fvc": {"lln": 4.0, "predicted": None, "best": 16.0, "percent": 77.0},
            }
        )

        self.assertEqual(analysis["code"], "")
        self.assertIsNone(analysis["probability"])

    def test_reads_patient_profile_without_colons(self):
        snapshot = extract_patient_snapshot_from_text(
            "\n".join(
                [
                    "Cod. paciente 5999253",
                    "Apellido SIPOLLONI",
                    "Nom. FELISA",
                    "Fecha de nacimien 16/10/1949",
                    "Edad 76",
                    "Genero Femenino",
                    "Altura, cm 164",
                    "Peso, kg 88",
                    "BMI 32,72",
                ]
            )
        )

        self.assertEqual(snapshot["patient_code"], "5999253")
        self.assertEqual(snapshot["full_name"], "SIPOLLONI, FELISA")
        self.assertEqual(snapshot["gender"], "Femenino")
        self.assertEqual(snapshot["height_cm"], 164)

    def test_reads_accented_patient_code_label(self):
        snapshot = extract_patient_snapshot_from_text(
            "\n".join(
                [
                    "Código de paciente: 24.990.727",
                    "Apellido: MUÑOZ",
                    "Nombre: JAVIER ALEJANDRO",
                ]
            )
        )

        self.assertEqual(snapshot["patient_code"], "24990727")
        self.assertEqual(snapshot["dni"], "24990727")
        self.assertEqual(snapshot["full_name"], "MUÑOZ, JAVIER ALEJANDRO")

    def test_reads_patient_profile_when_pdf_joins_left_and_right_columns(self):
        snapshot = extract_patient_snapshot_from_text(
            "\n".join(
                [
                    "Fecha de visita 04/06/2026",
                    "Cod. paciente 5999253 Edad 76",
                    "Apellido SIPOLLONI Genero Femenino",
                    "Nom. FELISA Altura, cm 164",
                    "Fecha de nacimien 16/10/1949 Peso, kg 88",
                    "Grupo etnico Caucasico BMI 32,72",
                    "Fuma Paquete-ano",
                ]
            )
        )

        self.assertEqual(snapshot["patient_code"], "5999253")
        self.assertEqual(snapshot["dni"], "5999253")
        self.assertEqual(snapshot["full_name"], "SIPOLLONI, FELISA")
        self.assertEqual(snapshot["birth_date"], date(1949, 10, 16))
        self.assertEqual(snapshot["age_reported"], 76)
        self.assertEqual(snapshot["gender"], "Femenino")
        self.assertEqual(snapshot["height_cm"], 164)
        self.assertEqual(snapshot["weight_kg"], 88)
        self.assertEqual(str(snapshot["bmi"]), "32.72")
        self.assertEqual(snapshot["ethnicity"], "Caucásico")

    def test_reads_vertical_patient_profile_block_and_computes_age_from_birth_date(self):
        snapshot = extract_patient_snapshot_from_text(
            "\n".join(
                [
                    "Fecha de visita 04/06/2026",
                    "Cod. paciente 12345678 Edad 23",
                    "Apellido",
                    "Nom.",
                    "Fecha de nacimien",
                    "Grupo etnico",
                    "Fuma",
                    "Grupo pacientes",
                    "MARTIN",
                    "PALERMO",
                    "23/11/1970",
                    "Caucasico",
                    "No fumador",
                    "Genero Femenino",
                    "Altura, cm 154",
                    "Peso:, kg 100",
                    "BMI 42,17",
                    "Paquete-ano",
                ]
            )
        )
        snapshot = snapshot_with_computed_age(snapshot, date(2026, 6, 5))

        self.assertEqual(snapshot["patient_code"], "12345678")
        self.assertEqual(snapshot["dni"], "12345678")
        self.assertEqual(snapshot["last_name"], "MARTIN")
        self.assertEqual(snapshot["first_name"], "PALERMO")
        self.assertEqual(snapshot["full_name"], "MARTIN, PALERMO")
        self.assertEqual(snapshot["birth_date"], date(1970, 11, 23))
        self.assertEqual(snapshot["age_reported"], 55)
        self.assertEqual(snapshot["gender"], "Femenino")
        self.assertEqual(snapshot["height_cm"], 154)
        self.assertEqual(snapshot["weight_kg"], 100)
        self.assertEqual(str(snapshot["bmi"]), "42.17")
        self.assertEqual(snapshot["ethnicity"], "Caucásico")
        self.assertEqual(snapshot["smoking_status"], "No fumador")


class PrintReportViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="print-test", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="FONTANARI ALICIA NOEMI", dni="129")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 4),
            encounter_time=time(15, 0),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.MUTUAL,
            status=EncounterStatus.REVISADA,
            created_by=self.user,
            updated_by=self.user,
        )
        VitalSigns.objects.create(
            encounter=self.encounter,
            so2_rest=88,
            fc_rest=64,
            so2_post=65,
            fc_post=117,
        )
        WalkTest.objects.create(
            encounter=self.encounter,
            distance_meters=100,
            completed=False,
            stopped=False,
            symptoms=False,
            borg_final=1,
        )
        SpirometryResult.objects.create(
            encounter=self.encounter,
            respiratory_pattern="Restrictivo",
            restriction_grade="Moderada",
        )

    def test_mutual_patient_print_includes_mutual_packet(self):
        response = self.client.get(reverse("clinic:encounter_print", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Capacidad Vital Lenta", html)
        self.assertIn("PRUEBA DE LOS 6 Y 12 MINUTOS", html)
        self.assertIn("Resultado Espirometria Computarizada", html)
        self.assertIn("Moderadamente reducida", html)
        self.assertIn("dni-value", html)
        self.assertIn("PRUEBA NO NORMAL", html)
        self.assertIn("SO2: 88%", html)
        self.assertIn("FC: 64", html)
        self.assertNotIn("FC: 64%", html)
        self.assertNotIn("desaturacion al esfuerzo", html.lower())

    def test_daily_print_uses_same_mutual_packet(self):
        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 4)):
            response = self.client.get(reverse("clinic:daily_print"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("clinic/css/daily_print.css", html)
        daily_print_css = static_asset_text("clinic/css/daily_print.css")
        self.assertIn("@page { size: Letter; margin: 0; }", daily_print_css)
        self.assertIn(".sheet-pdf", daily_print_css)
        self.assertIn("Capacidad Vital Lenta", html)
        self.assertIn("Moderadamente reducida", html)
        self.assertIn("PRUEBA NO NORMAL", html)
        self.assertIn("SO2: 88%", html)
        self.assertIn("FC: 64", html)
        self.assertNotIn("FC: 64%", html)

    def test_print_attachment_pages_fit_within_a_single_sheet(self):
        for css_path in ("clinic/css/encounter_print.css", "clinic/css/daily_print.css"):
            with self.subTest(css_path=css_path):
                css = static_asset_text(css_path)
                self.assertIn(".sheet-pdf", css)
                self.assertIn(".print-attachment-image", css)
                self.assertIn("height: 11in;", css)
                self.assertIn("max-height: 11in;", css)
                self.assertIn("object-fit: contain;", css)
                self.assertIn("page-break-after: auto;", css)

    def test_daily_print_prefers_complete_duplicate_over_incomplete_duplicate(self):
        duplicate = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 4),
            encounter_time=time(12, 16),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )
        self.assertIsNotNone(duplicate.pk)

        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 4)):
            response = self.client.get(reverse("clinic:daily_print"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn("Faltan datos antes de imprimir todo el dia", html)
        self.assertIn("FONTANARI ALICIA NOEMI", html)
        self.assertIn("SO2: 88%", html)
        self.assertIn("FC: 64", html)

    def test_ten_distinct_diagnoses_print_individually_and_in_daily_batch(self):
        """End-to-end print smoke test using only the isolated Django test database."""
        cases = [
            ("QA PRINT 01", "N", StudyType.ESPIROMETRIA, CoverageType.PARTICULAR, None, False),
            ("QA PRINT 02", "OL", StudyType.CICLOMETRIA, CoverageType.MUTUAL, 0, False),
            ("QA PRINT 03", "OM", StudyType.CICLOMETRIA, CoverageType.PARTICULAR, 1, False),
            ("QA PRINT 04", "OMS", StudyType.CICLOMETRIA, CoverageType.MUTUAL, 2, True),
            ("QA PRINT 05", "OS", StudyType.ESPIROMETRIA, CoverageType.PARTICULAR, None, False),
            ("QA PRINT 06", "RL", StudyType.CICLOMETRIA, CoverageType.MUTUAL, 4, False),
            ("QA PRINT 07", "RMS", StudyType.CICLOMETRIA, CoverageType.PARTICULAR, 5, False),
            ("QA PRINT 08", "RS", StudyType.CICLOMETRIA, CoverageType.MUTUAL, 7, False),
            ("QA PRINT 09", "RLOM", StudyType.CICLOMETRIA, CoverageType.PARTICULAR, 10, False),
        ]
        encounters = [self.encounter]
        expected_borg_final = {self.encounter.pk: 1}
        bronchodilator_positive_ids = set()

        for index, (full_name, result_code, study_type, coverage_type, borg_final, bronchodilator_positive) in enumerate(cases, start=1):
            parsed = parse_result_code(result_code)
            patient = Patient.objects.create(full_name=full_name, dni=str(40_000_000 + index))
            encounter = Encounter.objects.create(
                patient=patient,
                encounter_date=date(2026, 6, 4),
                encounter_time=time(8 + index, 0),
                study_type=study_type,
                coverage_type=coverage_type,
                status=EncounterStatus.REVISADA,
                attended=True,
                attended_at=timezone.now(),
                created_by=self.user,
                updated_by=self.user,
            )
            VitalSigns.objects.create(
                encounter=encounter,
                so2_rest=97 - (index % 3),
                fc_rest=70 + index,
                so2_post=95 - (index % 4),
                fc_post=90 + index,
            )
            if study_type == StudyType.CICLOMETRIA:
                WalkTest.objects.create(
                    encounter=encounter,
                    distance_meters=200,
                    completed=True,
                    stopped=False,
                    symptoms=False,
                    borg_final=borg_final,
                )
                expected_borg_final[encounter.pk] = borg_final or 1
            SpirometryResult.objects.create(
                encounter=encounter,
                respiratory_pattern=parsed["pattern"],
                obstruction_grade=parsed["obstruction_grade"],
                restriction_grade=parsed["restriction_grade"],
                bronchodilator_positive=bronchodilator_positive,
            )
            if bronchodilator_positive:
                bronchodilator_positive_ids.add(encounter.pk)
            encounters.append(encounter)

        expected_codes = ["RM", "N", "OL", "OM", "OMS", "OS", "RL", "RMS", "RS", "RLOM"]
        self.assertEqual([get_result_code_from_encounter(item) for item in encounters], expected_codes)

        for encounter in encounters:
            response = self.client.get(reverse("clinic:encounter_print", args=[encounter.pk]))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, encounter.patient.full_name)
            artifacts = build_reports_for_encounter(encounter)
            self.assertGreaterEqual(len(artifacts), 1)
            document = Document(BytesIO(artifacts[0].bytes_content))
            document_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
            self.assertIn(encounter.patient.full_name, document_text)
            if encounter.pk in bronchodilator_positive_ids:
                self.assertIn("Broncodilatador Positivo", document_text)
            else:
                self.assertNotIn("Broncodilatador Positivo", document_text)
            if encounter.study_type == StudyType.CICLOMETRIA:
                rows = build_walk_measurement_rows(encounter.vital_signs, encounter.walk_test)
                self.assertEqual(len(rows), 7)
                self.assertEqual(rows[0]["borg"], 0)
                self.assertEqual(rows[-1]["borg"], expected_borg_final[encounter.pk])
                self.assertTrue(all(row["so2"] != "" and row["fc"] != "" for row in rows))
                self.assertEqual([row["borg"] for row in rows], sorted(row["borg"] for row in rows))
                walk_table = next(table for table in document.tables if table.rows[0].cells[0].text == "MINUTOS")
                self.assertEqual(walk_table.rows[7].cells[3].text, str(expected_borg_final[encounter.pk]))

        with patch("clinic.views.timezone.localdate", return_value=date(2026, 6, 4)):
            daily_response = self.client.get(reverse("clinic:daily_print"))

        self.assertEqual(daily_response.status_code, 200)
        self.assertEqual(len(daily_response.context["blocked_encounters"]), 0)
        self.assertEqual(len(daily_response.context["printable_packets"]), 10)
        daily_html = daily_response.content.decode()
        self.assertIn("Broncodilatador Positivo", daily_html)
        for encounter in encounters:
            self.assertIn(encounter.patient.full_name, daily_html)

    def test_generated_docx_prints_fc_without_percent_symbol(self):
        artifacts = build_reports_for_encounter(self.encounter)
        doc = Document(BytesIO(artifacts[0].bytes_content))
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs)

        self.assertIn("SO2: 88%", text)
        self.assertIn("FC: 64", text)
        self.assertNotIn("FC: 64%", text)

    def test_generated_mixed_report_keeps_compact_split_wording(self):
        result = self.encounter.spirometry_result
        result.respiratory_pattern = "Mixto"
        result.restriction_grade = "Moderadamente severa"
        result.obstruction_grade = "Severa"
        result.save(
            update_fields=[
                "respiratory_pattern",
                "restriction_grade",
                "obstruction_grade",
                "updated_at",
            ]
        )

        doc = Document(BytesIO(build_reports_for_encounter(self.encounter)[0].bytes_content))
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs)

        self.assertIn("patrón mixto:\n Restricción Moderadamente severa.", text)
        self.assertIn("\n Obstrucción Severa a las pequeñas vías respiratorias aéreas.", text)

    def test_bronchodilator_line_appears_only_when_final_flag_is_positive(self):
        result = self.encounter.spirometry_result
        negative_doc = Document(BytesIO(build_reports_for_encounter(self.encounter)[0].bytes_content))
        negative_text = "\n".join(paragraph.text for paragraph in negative_doc.paragraphs)
        self.assertNotIn("Broncodilatador Positivo", negative_text)

        result.bronchodilator_positive = True
        result.save(update_fields=["bronchodilator_positive", "updated_at"])
        positive_doc = Document(BytesIO(build_reports_for_encounter(self.encounter)[0].bytes_content))
        positive_text = "\n".join(paragraph.text for paragraph in positive_doc.paragraphs)
        self.assertIn("Broncodilatador Positivo", positive_text)

    def test_epoc_edit_controls_first_page_of_printed_and_generated_reports(self):
        grant_clinic_permissions(self.user, "manage_agenda")
        edit_url = reverse("clinic:encounter_edit", args=[self.encounter.pk])
        print_url = reverse("clinic:encounter_print", args=[self.encounter.pk])
        daily_url = reverse("clinic:daily_print")
        label = "<strong>DX: EPOC</strong>"
        form_data = {
            "patient_name": self.patient.full_name,
            "patient_dni": self.patient.dni,
            "study_type": self.encounter.study_type,
            "coverage_type": self.encounter.coverage_type,
            "respiratory_result": "N",
            "so2_rest": 88,
            "fc_rest": 64,
        }

        self.assertContains(self.client.get(edit_url), label)
        self.assertNotContains(self.client.get(print_url), label)
        self.assertEqual(self.client.post(edit_url, {**form_data, "dx_epoc": "on"}).status_code, 302)
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.spirometry_result.dx_epoc)
        self.assertTrue(self.client.get(edit_url).context["form"]["dx_epoc"].value())

        with patch("clinic.views.timezone.localdate", return_value=self.encounter.encounter_date):
            daily_response = self.client.get(daily_url)
        for response in (self.client.get(print_url), daily_response):
            self.assertContains(response, label, count=1)
            html = response.content.decode()
            self.assertLess(html.index("SO2: 88%"), html.index(label))
            self.assertLess(html.index(label), html.index('class="signature">'))

        report = Document(BytesIO(build_reports_for_encounter(self.encounter)[0].bytes_content))
        epoc = next(paragraph for paragraph in report.paragraphs if paragraph.text == "DX: EPOC")
        self.assertTrue(epoc.runs[0].bold)

        self.assertEqual(self.client.post(edit_url, form_data).status_code, 302)
        self.assertNotContains(self.client.get(print_url), label)

    def test_asma_bronquial_edit_controls_first_page_of_printed_and_generated_reports(self):
        grant_clinic_permissions(self.user, "manage_agenda")
        edit_url = reverse("clinic:encounter_edit", args=[self.encounter.pk])
        print_url = reverse("clinic:encounter_print", args=[self.encounter.pk])
        daily_url = reverse("clinic:daily_print")
        label = "<strong>DX: ASMA BRONQUIAL</strong>"
        form_data = {
            "patient_name": self.patient.full_name,
            "patient_dni": self.patient.dni,
            "study_type": self.encounter.study_type,
            "coverage_type": self.encounter.coverage_type,
            "respiratory_result": "N",
            "so2_rest": 88,
            "fc_rest": 64,
        }

        self.assertContains(self.client.get(edit_url), label)
        self.assertNotContains(self.client.get(print_url), label)
        self.assertEqual(
            self.client.post(edit_url, {**form_data, "dx_asma_bronquial": "on"}).status_code,
            302,
        )
        self.encounter.refresh_from_db()
        self.assertTrue(self.encounter.spirometry_result.dx_asma_bronquial)
        self.assertTrue(self.client.get(edit_url).context["form"]["dx_asma_bronquial"].value())

        with patch("clinic.views.timezone.localdate", return_value=self.encounter.encounter_date):
            daily_response = self.client.get(daily_url)
        for response in (self.client.get(print_url), daily_response):
            self.assertContains(response, label, count=1)
            html = response.content.decode()
            self.assertLess(html.index("SO2: 88%"), html.index(label))
            self.assertLess(html.index(label), html.index('class="signature">'))

        report = Document(BytesIO(build_reports_for_encounter(self.encounter)[0].bytes_content))
        asma = next(paragraph for paragraph in report.paragraphs if paragraph.text == "DX: ASMA BRONQUIAL")
        self.assertTrue(asma.runs[0].bold)

        self.assertEqual(self.client.post(edit_url, form_data).status_code, 302)
        self.assertNotContains(self.client.get(print_url), label)

    def test_bd_negative_edit_controls_first_page_and_clears_positive_bronchodilator(self):
        grant_clinic_permissions(self.user, "manage_agenda")
        edit_url = reverse("clinic:encounter_edit", args=[self.encounter.pk])
        print_url = reverse("clinic:encounter_print", args=[self.encounter.pk])
        daily_url = reverse("clinic:daily_print")
        label = "<strong>BD: NEGATIVO</strong>"
        form_data = {
            "patient_name": self.patient.full_name,
            "patient_dni": self.patient.dni,
            "study_type": self.encounter.study_type,
            "coverage_type": self.encounter.coverage_type,
            "respiratory_result": "N",
            "so2_rest": 88,
            "fc_rest": 64,
        }

        result = self.encounter.spirometry_result
        result.bronchodilator_positive = True
        result.save(update_fields=["bronchodilator_positive", "updated_at"])

        self.assertContains(self.client.get(edit_url), label)
        self.assertNotContains(self.client.get(print_url), label)
        self.assertEqual(
            self.client.post(
                edit_url,
                {
                    **form_data,
                    "bronchodilator_positive": "on",
                    "bronchodilator_negative": "on",
                },
            ).status_code,
            302,
        )
        result.refresh_from_db()
        self.assertTrue(result.bronchodilator_negative)
        self.assertFalse(result.bronchodilator_positive)
        self.assertTrue(self.client.get(edit_url).context["form"]["bronchodilator_negative"].value())

        with patch("clinic.views.timezone.localdate", return_value=self.encounter.encounter_date):
            daily_response = self.client.get(daily_url)
        for response in (self.client.get(print_url), daily_response):
            self.assertContains(response, label, count=1)
            html = response.content.decode()
            self.assertLess(html.index("SO2: 88%"), html.index(label))
            self.assertNotIn("Broncodilatador Positivo", html)

        report = Document(BytesIO(build_reports_for_encounter(self.encounter)[0].bytes_content))
        report_text = "\n".join(paragraph.text for paragraph in report.paragraphs)
        bd_line = next(paragraph for paragraph in report.paragraphs if paragraph.text == "BD: NEGATIVO")
        self.assertTrue(bd_line.runs[0].bold)
        self.assertNotIn("Broncodilatador Positivo", report_text)

        self.assertEqual(
            self.client.post(
                edit_url,
                {
                    **form_data,
                    "bronchodilator_positive": "on",
                    "bronchodilator_negative": "on",
                },
            ).status_code,
            302,
        )
        result.refresh_from_db()
        self.assertTrue(result.bronchodilator_positive)
        self.assertFalse(result.bronchodilator_negative)
        positive_print = self.client.get(print_url)
        self.assertContains(positive_print, "Broncodilatador Positivo")
        self.assertNotContains(positive_print, label)

        self.assertEqual(self.client.post(edit_url, form_data).status_code, 302)
        self.assertNotContains(self.client.get(print_url), label)

    def test_spirometry_only_never_adds_walk_page(self):
        self.encounter.study_type = StudyType.ESPIROMETRIA
        self.encounter.save(update_fields=["study_type", "updated_at"])

        artifacts = build_reports_for_encounter(self.encounter)
        doc = Document(BytesIO(artifacts[0].bytes_content))
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs)

        self.assertEqual(len(artifacts), 1)
        self.assertEqual(artifacts[0].report_type, ReportType.ESPIROMETRIA)
        self.assertNotIn("PRUEBA DE LOS 6 Y 12 MINUTOS", text)

    def test_generated_walk_table_never_invents_intermediate_measurements(self):
        artifacts = build_reports_for_encounter(self.encounter)
        doc = Document(BytesIO(artifacts[0].bytes_content))
        walk_table = next(table for table in doc.tables if table.rows[0].cells[0].text == "MINUTOS")

        self.assertEqual(len(walk_table.rows), 8)
        self.assertEqual(walk_table.rows[1].cells[0].text, "0")
        self.assertEqual(walk_table.rows[1].cells[1].text, "88")
        self.assertEqual(walk_table.rows[1].cells[2].text, "64")
        self.assertEqual(walk_table.rows[1].cells[3].text, "0")
        self.assertEqual(walk_table.rows[4].cells[0].text, "3")
        self.assertEqual(walk_table.rows[4].cells[1].text, "76")
        self.assertEqual(walk_table.rows[4].cells[2].text, "90")
        self.assertEqual(walk_table.rows[4].cells[3].text, "0")
        self.assertEqual(walk_table.rows[7].cells[0].text, "6")
        self.assertEqual(walk_table.rows[7].cells[1].text, "65")
        self.assertEqual(walk_table.rows[7].cells[2].text, "117")
        self.assertEqual(walk_table.rows[7].cells[3].text, "1")

    def test_default_zero_borg_prints_as_one_at_minute_six(self):
        walk = self.encounter.walk_test
        walk.borg_final = 0
        walk.save(update_fields=["borg_final", "updated_at"])

        artifacts = build_reports_for_encounter(self.encounter)
        doc = Document(BytesIO(artifacts[0].bytes_content))
        walk_table = next(table for table in doc.tables if table.rows[0].cells[0].text == "MINUTOS")

        self.assertEqual(walk_table.rows[1].cells[3].text, "0")
        self.assertEqual(walk_table.rows[6].cells[3].text, "0")
        self.assertEqual(walk_table.rows[7].cells[3].text, "1")

    def test_regenerated_report_keeps_source_snapshot_hash_and_version_chain(self):
        first_artifacts = build_reports_for_encounter(self.encounter)
        save_generated_report_artifacts(self.encounter, first_artifacts, self.user)
        first_report = GeneratedReport.objects.filter(
            encounter=self.encounter,
            report_type=ReportType.COMPLETO,
        ).latest("created_at")

        vital = self.encounter.vital_signs
        vital.so2_rest = 89
        vital.save(update_fields=["so2_rest", "updated_at"])
        second_artifacts = build_reports_for_encounter(self.encounter)
        save_generated_report_artifacts(self.encounter, second_artifacts, self.user)
        latest_report = GeneratedReport.objects.filter(
            encounter=self.encounter,
            report_type=ReportType.COMPLETO,
        ).latest("created_at")

        self.assertEqual(latest_report.supersedes_id, first_report.pk)
        self.assertEqual(len(latest_report.content_sha256), 64)
        self.assertEqual(latest_report.source_snapshot["patient"]["full_name"], "FONTANARI ALICIA NOEMI")
        self.assertEqual(latest_report.source_snapshot["vital_signs"]["so2_rest"], 89)


class AttachmentUrlResilienceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="storage-test", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda", "review_medically")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="PACIENTE STORAGE", dni="30111222")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 7, 14),
            encounter_time=time(10, 30),
            study_type=StudyType.ESPIROMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.REVISADA,
            attended=True,
            created_by=self.user,
            updated_by=self.user,
        )
        VitalSigns.objects.create(encounter=self.encounter, so2_rest=96, fc_rest=72)
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")
        self.attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.FOTO_RESULTADO,
            original_name="resultado-storage.png",
            file="encounters/storage/resultado-storage.png",
            mime_type="image/png",
            uploaded_by=self.user,
        )
        GeneratedReport.objects.create(
            encounter=self.encounter,
            report_type=ReportType.ESPIROMETRIA,
            attachment=self.attachment,
            generated_by=self.user,
        )

    def storage_url_failure(self):
        return patch.object(
            self.attachment.file.storage,
            "url",
            side_effect=RuntimeError("storage url unavailable"),
        )

    def test_doctor_review_defers_storage_url_signing_until_file_open(self):
        with self.storage_url_failure() as storage_url:
            response = self.client.get(reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("clinic:attachment_open", args=[self.attachment.pk]))
        storage_url.assert_not_called()

    def test_patient_history_defers_storage_url_signing_until_file_open(self):
        with self.storage_url_failure() as storage_url:
            response = self.client.get(reverse("clinic:patient_detail", args=[self.patient.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("clinic:attachment_open", args=[self.attachment.pk]))
        self.assertContains(response, "resultado-storage.png")
        storage_url.assert_not_called()

    def test_encounter_detail_defers_storage_url_signing_until_file_open(self):
        with self.storage_url_failure() as storage_url:
            response = self.client.get(reverse("clinic:encounter_detail", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("clinic:attachment_open", args=[self.attachment.pk]))
        self.assertContains(response, "resultado-storage.png")
        storage_url.assert_not_called()

    def test_file_open_reports_when_storage_cannot_sign_the_url(self):
        with self.storage_url_failure():
            response = self.client.get(reverse("clinic:attachment_open", args=[self.attachment.pk]))

        self.assertEqual(response.status_code, 404)

    def test_print_view_renders_without_broken_original_file_link(self):
        with self.storage_url_failure():
            response = self.client.get(reverse("clinic:encounter_print", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Abrir resultado original")
        self.assertContains(response, "PACIENTE STORAGE")


class PatientHistoryActionsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="history-test", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda", "purge_clinical_data")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="TEST, PACIENTE", dni="12345678")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 11),
            encounter_time=time(16, 30),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )
        VitalSigns.objects.create(encounter=self.encounter, so2_rest=88, fc_rest=64, so2_post=66, fc_post=117)
        WalkTest.objects.create(encounter=self.encounter, distance_meters=100, completed=False, stopped=False, symptoms=False, borg_final=1)

    def test_patient_detail_shows_walk_assessment_and_edit_action(self):
        response = self.client.get(reverse("clinic:patient_detail", args=[self.patient.pk]))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("PRUEBA NO NORMAL", html)
        self.assertIn("Editar atencion", html)
        self.assertIn("Generar completo", html)
        self.assertIn("Subir documento", html)

    def test_patient_detail_shows_first_middle_and_latest_clinical_comparison(self):
        self.encounter.study_type = StudyType.ESPIROMETRIA
        self.encounter.encounter_date = date(2026, 1, 10)
        self.encounter.save(update_fields=["study_type", "encounter_date", "updated_at"])
        SpirometryResult.objects.create(
            encounter=self.encounter,
            respiratory_pattern="Normal",
            measured_values={"fev1": {"percent": 80}, "fvc": {"percent": 82}},
        )
        second = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 3, 10),
            study_type=StudyType.ESPIROMETRIA,
            attended=True,
            created_by=self.user,
            updated_by=self.user,
        )
        SpirometryResult.objects.create(
            encounter=second,
            respiratory_pattern="Obstructivo",
            obstruction_grade="Leve",
            measured_values={"fev1": {"percent": 68}, "fvc": {"percent": 78}},
        )
        latest = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 10),
            study_type=StudyType.ESPIROMETRIA,
            attended=True,
            created_by=self.user,
            updated_by=self.user,
        )
        SpirometryResult.objects.create(
            encounter=latest,
            respiratory_pattern="Normal",
            measured_values={"fev1": {"percent": 88}, "fvc": {"percent": 90}},
        )

        response = self.client.get(reverse("clinic:patient_detail", args=[self.patient.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Comparacion entre visitas")
        self.assertContains(response, "Primera visita")
        self.assertContains(response, "Visita intermedia")
        self.assertContains(response, "Ultima visita")
        self.assertContains(response, "Cambio frente a la visita anterior")

    def test_print_without_final_result_is_blocked_instead_of_defaulting_to_normal(self):
        response = self.client.get(reverse("clinic:encounter_print", args=[self.encounter.pk]))

        self.assertRedirects(response, reverse("clinic:encounter_detail", args=[self.encounter.pk]))

    def test_print_is_allowed_when_result_is_set_even_without_generated_report(self):
        self.encounter.study_type = StudyType.ESPIROMETRIA
        self.encounter.save(update_fields=["study_type", "updated_at"])
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")

        response = self.client.get(reverse("clinic:encounter_print", args=[self.encounter.pk]))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Resultado Espirometria Computarizada", html)
        self.assertIn("El paciente presenta resultados normales.", html)

    def test_patient_detail_can_upload_document_to_specific_encounter(self):
        upload = SimpleUploadedFile(
            "otro-estudio.pdf",
            b"%PDF-1.4 extra",
            content_type="application/pdf",
        )

        response = self.client.post(
            reverse("clinic:patient_detail", args=[self.patient.pk]),
            {
                "action": "upload_patient_document",
                "encounter": self.encounter.pk,
                "file_kind": AttachmentKind.PDF_RESULTADO,
                "file": upload,
            },
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[self.patient.pk]))
        self.assertTrue(
            Attachment.objects.filter(encounter=self.encounter, original_name="otro-estudio.pdf").exists()
        )

    def test_encounter_edit_can_return_to_patient_history(self):
        response = self.client.post(
            reverse("clinic:encounter_edit", args=[self.encounter.pk]),
            {
                "patient_name": "TEST, PACIENTE",
                "patient_dni": "12345678",
                "encounter_time": "16:30",
                "study_type": "Ciclometria",
                "coverage_type": "Particular",
                "referring_physician": "",
                "so2_rest": 90,
                "fc_rest": 70,
                "so2_post": 85,
                "fc_post": 120,
                "distance_meters": 100,
                "completed": "on",
                "stopped": "",
                "symptoms": "",
                "borg_final": 1,
                "respiratory_result": "N",
                "attended": "",
                "no_show": "",
                "return_to": reverse("clinic:patient_detail", args=[self.patient.pk]),
            },
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[self.patient.pk]))

    def test_encounter_edit_preserves_original_date_and_status(self):
        self.encounter.encounter_date = date(2026, 6, 4)
        self.encounter.status = EncounterStatus.INFORME_GENERADO
        self.encounter.coverage_type = CoverageType.PARTICULAR
        self.encounter.save(update_fields=["encounter_date", "status", "coverage_type", "updated_at"])

        response = self.client.post(
            reverse("clinic:encounter_edit", args=[self.encounter.pk]),
            {
                "patient_name": "TEST, PACIENTE",
                "patient_dni": "12345678",
                "encounter_time": "16:30",
                "study_type": "Ciclometria",
                "coverage_type": "Mutual",
                "referring_physician": "",
                "so2_rest": 90,
                "fc_rest": 70,
                "so2_post": 85,
                "fc_post": 120,
                "distance_meters": 100,
                "completed": "on",
                "stopped": "",
                "symptoms": "",
                "borg_final": 1,
                "respiratory_result": "N",
                "attended": "on",
                "no_show": "",
                "return_to": reverse("clinic:patient_detail", args=[self.patient.pk]),
            },
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[self.patient.pk]))
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.encounter_date, date(2026, 6, 4))
        self.assertEqual(self.encounter.status, EncounterStatus.INFORME_GENERADO)
        self.assertEqual(self.encounter.coverage_type, CoverageType.MUTUAL)

    def test_encounter_edit_rejects_dni_owned_by_another_patient_atomically(self):
        other_patient = Patient.objects.create(full_name="OTRO, PACIENTE", dni="87654321")

        response = self.client.post(
            reverse("clinic:encounter_edit", args=[self.encounter.pk]),
            {
                "patient_name": "NOMBRE QUE NO DEBE GUARDARSE",
                "patient_dni": "87.654.321",
                "encounter_time": "18:15",
                "study_type": "Espirometria",
                "coverage_type": "Mutual",
                "referring_physician": "",
                "so2_rest": 90,
                "fc_rest": 70,
                "so2_post": 85,
                "fc_post": 120,
                "distance_meters": 100,
                "completed": "on",
                "borg_final": 1,
                "respiratory_result": "N",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ya pertenece a OTRO, PACIENTE")
        self.encounter.refresh_from_db()
        self.patient.refresh_from_db()
        other_patient.refresh_from_db()
        self.assertEqual(self.encounter.patient_id, self.patient.pk)
        self.assertEqual(self.encounter.encounter_time, time(16, 30))
        self.assertEqual(self.encounter.coverage_type, CoverageType.PARTICULAR)
        self.assertEqual(self.patient.full_name, "TEST, PACIENTE")
        self.assertEqual(other_patient.full_name, "OTRO, PACIENTE")

    def test_dashboard_delete_sends_encounter_to_trash_even_with_documents(self):
        Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="resultado.pdf",
            file="encounters/protegido/resultado.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
        )

        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "delete_encounter",
                "encounter_id": self.encounter.pk,
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.encounter.refresh_from_db()
        self.assertIsNotNone(self.encounter.deleted_at)
        self.assertFalse(Encounter.objects.filter(pk=self.encounter.pk).exists())
        self.assertTrue(Encounter.all_objects.filter(pk=self.encounter.pk).exists())
        self.assertEqual(response.json()["deleted"], True)

    def test_patient_detail_can_delete_encounter_from_history(self):
        response = self.client.post(
            reverse("clinic:patient_detail", args=[self.patient.pk]),
            {
                "action": "delete_encounter",
                "encounter_id": self.encounter.pk,
            },
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[self.patient.pk]))
        self.encounter.refresh_from_db()
        self.assertIsNotNone(self.encounter.deleted_at)
        self.assertFalse(Encounter.objects.filter(pk=self.encounter.pk).exists())
        self.assertTrue(Encounter.all_objects.filter(pk=self.encounter.pk).exists())

    def test_patient_delete_sends_patient_with_clinical_history_to_trash(self):
        response = self.client.post(reverse("clinic:patient_delete", args=[self.patient.pk]))

        self.assertRedirects(response, reverse("clinic:patient_list"))
        self.patient.refresh_from_db()
        self.encounter.refresh_from_db()
        self.assertIsNotNone(self.patient.deleted_at)
        self.assertIsNotNone(self.encounter.deleted_at)
        self.assertFalse(Patient.objects.filter(pk=self.patient.pk).exists())
        self.assertFalse(Encounter.objects.filter(pk=self.encounter.pk).exists())
        self.assertTrue(Patient.all_objects.filter(pk=self.patient.pk).exists())
        self.assertTrue(Encounter.all_objects.filter(pk=self.encounter.pk).exists())

    def test_recycle_bin_can_restore_patient_and_encounter(self):
        self.patient.soft_delete(deleted_by=self.user)

        response = self.client.post(
            reverse("clinic:recycle_bin"),
            {
                "action": "restore_patient",
                "patient_id": self.patient.pk,
            },
        )

        self.assertRedirects(response, reverse("clinic:recycle_bin"))
        self.patient.refresh_from_db()
        self.encounter.refresh_from_db()
        self.assertIsNone(self.patient.deleted_at)
        self.assertIsNone(self.encounter.deleted_at)
        self.assertTrue(Patient.objects.filter(pk=self.patient.pk).exists())
        self.assertTrue(Encounter.objects.filter(pk=self.encounter.pk).exists())

    def test_recycle_bin_api_lists_deleted_records_and_restores_patient(self):
        self.patient.soft_delete(deleted_by=self.user)

        response = self.client.get(reverse("clinic:recycle_bin_api"))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["retention_days"], 30)
        self.assertEqual(len(payload["patients"]), 1)
        self.assertEqual(payload["patients"][0]["name"], "TEST, PACIENTE")
        self.assertEqual(payload["patients"][0]["dni"], "12.345.678")

        restore = self.client.post(
            reverse("clinic:recycle_bin_action_api"),
            data=json.dumps({"action": "restore_patient", "id": self.patient.pk}),
            content_type="application/json",
        )

        self.assertEqual(restore.status_code, 200)
        self.assertEqual(restore.json()["patients"], [])
        self.patient.refresh_from_db()
        self.encounter.refresh_from_db()
        self.assertIsNone(self.patient.deleted_at)
        self.assertIsNone(self.encounter.deleted_at)

    def test_recycle_bin_api_requires_permanent_delete_permission(self):
        self.patient.soft_delete(deleted_by=self.user)
        self.user.user_permissions.remove(
            Permission.objects.get(codename="purge_clinical_data", content_type__app_label="clinic")
        )

        response = self.client.post(
            reverse("clinic:recycle_bin_action_api"),
            data=json.dumps({"action": "purge_patient", "id": self.patient.pk}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(Patient.all_objects.filter(pk=self.patient.pk).exists())

    def test_recycle_bin_retention_is_configurable_and_auto_purge_uses_it(self):
        self.patient.soft_delete(deleted_by=self.user)
        Patient.all_objects.filter(pk=self.patient.pk).update(
            deleted_at=timezone.now() - timedelta(days=10)
        )

        with override_settings(RECYCLE_BIN_RETENTION_DAYS=30):
            response = self.client.get(reverse("clinic:recycle_bin_api"))
            self.assertEqual(response.json()["retention_days"], 30)
            self.assertEqual(purge_expired_recycle_bin()["patients"], 0)
            self.assertTrue(Patient.all_objects.filter(pk=self.patient.pk).exists())

        with override_settings(AUTO_PURGE_RECYCLE_BIN=True, RECYCLE_BIN_RETENTION_DAYS=7):
            response = self.client.get(reverse("clinic:recycle_bin_api"))
            self.assertEqual(response.json()["retention_days"], 7)
            self.assertFalse(Patient.all_objects.filter(pk=self.patient.pk).exists())
            self.assertEqual(purge_expired_recycle_bin()["patients"], 0)

    def test_restoring_patient_does_not_restore_an_older_independent_deletion(self):
        older_encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 5, 1),
            study_type=StudyType.ESPIROMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            created_by=self.user,
            updated_by=self.user,
        )
        older_encounter.soft_delete(deleted_by=self.user)
        older_batch = Encounter.all_objects.get(pk=older_encounter.pk).deletion_batch

        self.patient.soft_delete(deleted_by=self.user)
        Patient.all_objects.get(pk=self.patient.pk).restore()

        restored_current = Encounter.all_objects.get(pk=self.encounter.pk)
        still_deleted_older = Encounter.all_objects.get(pk=older_encounter.pk)
        self.assertIsNone(restored_current.deleted_at)
        self.assertIsNotNone(still_deleted_older.deleted_at)
        self.assertEqual(still_deleted_older.deletion_batch, older_batch)

    def test_failed_report_generation_does_not_change_attendance(self):
        self.encounter.no_show = True
        self.encounter.attended = False
        self.encounter.status = EncounterStatus.NO_LLEGO
        self.encounter.save(update_fields=["no_show", "attended", "status", "updated_at"])

        response = self.client.post(
            reverse("clinic:encounter_generate_report", args=[self.encounter.pk]),
            {"next": reverse("clinic:dashboard")},
        )

        self.assertRedirects(response, reverse("clinic:dashboard"))
        self.encounter.refresh_from_db()
        self.assertFalse(self.encounter.attended)
        self.assertTrue(self.encounter.no_show)
        self.assertEqual(self.encounter.status, EncounterStatus.NO_LLEGO)

    def test_report_inconsistency_warning_does_not_change_attendance(self):
        self.encounter.no_show = True
        self.encounter.attended = False
        self.encounter.status = EncounterStatus.NO_LLEGO
        self.encounter.save(update_fields=["no_show", "attended", "status", "updated_at"])
        vital = self.encounter.vital_signs
        vital.so2_post = 40
        vital.save(update_fields=["so2_post", "updated_at"])
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")

        response = self.client.post(
            reverse("clinic:encounter_generate_report", args=[self.encounter.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 409)
        self.encounter.refresh_from_db()
        self.assertFalse(self.encounter.attended)
        self.assertTrue(self.encounter.no_show)
        self.assertEqual(self.encounter.status, EncounterStatus.NO_LLEGO)

    def test_patient_detail_inconsistency_warning_does_not_generate_or_change_attendance(self):
        self.encounter.no_show = True
        self.encounter.attended = False
        self.encounter.status = EncounterStatus.NO_LLEGO
        self.encounter.save(update_fields=["no_show", "attended", "status", "updated_at"])
        vital = self.encounter.vital_signs
        vital.so2_post = 40
        vital.save(update_fields=["so2_post", "updated_at"])
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")

        response = self.client.post(
            reverse("clinic:patient_detail", args=[self.patient.pk]),
            {
                "action": "generate_patient_report",
                "encounter_id": self.encounter.pk,
                "report_scope": "complete",
            },
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[self.patient.pk]))
        self.encounter.refresh_from_db()
        self.assertFalse(self.encounter.attended)
        self.assertTrue(self.encounter.no_show)
        self.assertEqual(self.encounter.status, EncounterStatus.NO_LLEGO)
        self.assertFalse(GeneratedReport.objects.filter(encounter=self.encounter).exists())

    def test_report_build_error_does_not_change_attendance(self):
        self.encounter.no_show = True
        self.encounter.attended = False
        self.encounter.status = EncounterStatus.NO_LLEGO
        self.encounter.save(update_fields=["no_show", "attended", "status", "updated_at"])
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")

        with patch("clinic.views.encounters.build_reports_for_encounter", side_effect=RuntimeError("fallo controlado")):
            response = self.client.post(
                reverse("clinic:encounter_generate_report", args=[self.encounter.pk]),
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )

        self.assertEqual(response.status_code, 500)
        self.encounter.refresh_from_db()
        self.assertFalse(self.encounter.attended)
        self.assertTrue(self.encounter.no_show)
        self.assertEqual(self.encounter.status, EncounterStatus.NO_LLEGO)

    def test_recycle_bin_can_purge_patient_and_associated_encounter(self):
        self.patient.soft_delete(deleted_by=self.user)

        response = self.client.post(
            reverse("clinic:recycle_bin"),
            {
                "action": "purge_patient",
                "patient_id": self.patient.pk,
            },
        )

        self.assertRedirects(response, reverse("clinic:recycle_bin"))
        self.assertFalse(Patient.all_objects.filter(pk=self.patient.pk).exists())
        self.assertFalse(Encounter.all_objects.filter(pk=self.encounter.pk).exists())

    def test_recycle_bin_cannot_purge_an_active_patient(self):
        response = self.client.post(
            reverse("clinic:recycle_bin"),
            {
                "action": "purge_patient",
                "patient_id": self.patient.pk,
            },
        )

        self.assertEqual(response.status_code, 404)
        self.assertTrue(Patient.objects.filter(pk=self.patient.pk).exists())
        self.assertTrue(Encounter.objects.filter(pk=self.encounter.pk).exists())

    def test_patient_detail_can_generate_mutual_report_only(self):
        self.encounter.coverage_type = CoverageType.MUTUAL
        self.encounter.save(update_fields=["coverage_type", "updated_at"])
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")

        response = self.client.post(
            reverse("clinic:patient_detail", args=[self.patient.pk]),
            {
                "action": "generate_patient_report",
                "encounter_id": self.encounter.pk,
                "report_scope": "mutual",
            },
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[self.patient.pk]))
        reports = GeneratedReport.objects.filter(encounter=self.encounter)
        self.assertEqual(reports.count(), 1)
        self.assertEqual(reports.get().report_type, ReportType.MUTUAL)

    def test_patient_detail_complete_report_includes_mutual_when_coverage_is_mutual(self):
        self.encounter.coverage_type = CoverageType.MUTUAL
        self.encounter.save(update_fields=["coverage_type", "updated_at"])
        SpirometryResult.objects.create(encounter=self.encounter, respiratory_pattern="Normal")

        response = self.client.post(
            reverse("clinic:patient_detail", args=[self.patient.pk]),
            {
                "action": "generate_patient_report",
                "encounter_id": self.encounter.pk,
                "report_scope": "complete",
            },
        )

        self.assertRedirects(response, reverse("clinic:patient_detail", args=[self.patient.pk]))
        report_types = set(GeneratedReport.objects.filter(encounter=self.encounter).values_list("report_type", flat=True))
        self.assertIn(ReportType.COMPLETO, report_types)
        self.assertIn(ReportType.MUTUAL, report_types)


class CalendarEditingTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="calendar-edit", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="ARRIETA, LIDIA", dni="17124122")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 12),
            encounter_time=time(10, 0),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_calendar_allows_updating_coverage(self):
        response = self.client.post(
            reverse("clinic:calendar"),
            {
                "action": "update_encounter_field",
                "encounter_id": self.encounter.pk,
                "field_name": "coverage_type",
                "value": "Mutual",
                "month": "2026-06",
                "date": "2026-06-12",
            },
        )

        self.assertRedirects(response, f"{reverse('clinic:calendar')}?month=2026-06&date=2026-06-12")
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.coverage_type, CoverageType.MUTUAL)

    def test_calendar_detail_renders_inline_edit_selects(self):
        response = self.client.get(f"{reverse('clinic:calendar')}?month=2026-06&date=2026-06-12")

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('name="field_name" value="coverage_type"', html)
        self.assertIn('name="field_name" value="study_type"', html)
        self.assertIn("Editar ficha", html)


class StatisticsMonthNavigationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="stats-months", password="secret123")
        grant_clinic_permissions(self.user, "view_clinical_statistics")
        self.client.force_login(self.user)
        patient = Patient.objects.create(full_name="MES, PRUEBA", dni="11111111")
        Encounter.objects.create(
            patient=patient,
            encounter_date=date(2026, 5, 20),
            encounter_time=time(9, 0),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.MUTUAL,
            coverage_name="Grassi",
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )
        Encounter.objects.create(
            patient=patient,
            encounter_date=date(2026, 6, 10),
            encounter_time=time(10, 0),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_statistics_allows_browsing_previous_month(self):
        response = self.client.get(f"{reverse('clinic:statistics')}?month=2026-05")

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("mayo 2026", html.lower())
        self.assertIn("Mes elegido", html)
        self.assertIn("Coberturas que mas se usaron", html)
        self.assertIn("Grassi", html)

    def test_statistics_caps_future_month_to_current(self):
        response = self.client.get(f"{reverse('clinic:statistics')}?month=2099-01")

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Mes actual", html)

    def test_statistics_shows_operational_time_section(self):
        response = self.client.get(f"{reverse('clinic:statistics')}?month=2026-06")

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Espera promedio", html)
        self.assertIn("Atencion promedio", html)
        self.assertIn("Tiempo total", html)


class ClinicalPatientSearchTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="clinical-search", password="secret123")
        grant_clinic_permissions(self.user, "manage_agenda")
        self.client.force_login(self.user)
        self.matched_patient = Patient.objects.create(full_name="BUSQUEDA, CLINICA", dni="32455323")
        self.other_patient = Patient.objects.create(full_name="OTRO, PACIENTE", dni="11222333")
        encounter = Encounter.objects.create(
            patient=self.matched_patient,
            encounter_date=date(2026, 7, 14),
            study_type=StudyType.ESPIROMETRIA,
            coverage_type=CoverageType.MUTUAL,
            coverage_name="Grassi",
            attended=True,
            created_by=self.user,
            updated_by=self.user,
        )
        SpirometryResult.objects.create(encounter=encounter, respiratory_pattern="Normal")

    def test_clinical_search_finds_mutual_dni_date_and_result(self):
        for query in ("Grassi", "32.455.323", "14/07/2026", "Normal"):
            with self.subTest(query=query):
                response = self.client.get(reverse("clinic:patient_list"), {"q": query})

                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn("BUSQUEDA, CLINICA", html)
                self.assertNotIn("OTRO, PACIENTE", html)

    def test_patient_list_paginates_every_twenty_results_and_keeps_search(self):
        for index in range(21):
            Patient.objects.create(full_name=f"PAGINACION, PACIENTE {index:02d}")

        response = self.client.get(reverse("clinic:patient_list"), {"q": "PAGINACION"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["patients_total"], 21)
        self.assertEqual(response.context["page_obj"].number, 1)
        self.assertEqual(len(response.context["patients"]), 20)
        self.assertEqual(response.context["pagination_query"], "q=PAGINACION")
        self.assertContains(response, "Pagina 1 de 2")

        second_page = self.client.get(reverse("clinic:patient_list"), {"q": "PAGINACION", "page": 2})

        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertEqual(len(second_page.context["patients"]), 1)
        self.assertContains(second_page, "PAGINACION, PACIENTE 20")


class ClinicalAccessControlTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="read-only", password="secret123")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="SOLO, LECTURA", dni="55666777")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 7, 13),
            study_type=StudyType.CICLOMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            created_by=self.user,
            updated_by=self.user,
        )

    def test_read_only_user_cannot_mutate_dashboard(self):
        response = self.client.post(
            reverse("clinic:dashboard"),
            {
                "action": "inline_update",
                "encounter_id": self.encounter.pk,
                "field_name": "patient_name",
                "value": "ALTERADO",
            },
        )

        self.assertEqual(response.status_code, 403)

        self.patient.refresh_from_db()
        self.assertEqual(self.patient.full_name, "SOLO, LECTURA")

    def test_read_only_user_cannot_delete_patient(self):
        response = self.client.post(reverse("clinic:patient_delete", args=[self.patient.pk]))

        self.assertEqual(response.status_code, 403)
        self.assertTrue(Patient.objects.filter(pk=self.patient.pk).exists())

    def test_specialized_sections_require_their_permissions(self):
        self.assertEqual(self.client.get(reverse("clinic:doctor_review_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("clinic:statistics")).status_code, 403)
        self.assertEqual(self.client.get(reverse("clinic:recycle_bin")).status_code, 403)
        self.assertEqual(self.client.get(reverse("clinic:calendar")).status_code, 403)
        self.assertEqual(self.client.get(reverse("clinic:calendar_month_api")).status_code, 403)

    def test_medical_role_is_denied_calendar_view_and_month_api_consistently(self):
        medical_user = get_user_model().objects.create_user(username="calendar-medic", password="secret123")
        grant_clinic_permissions(medical_user, "review_medically")
        self.client.force_login(medical_user)

        view_response = self.client.get(reverse("clinic:calendar"))
        api_response = self.client.get(reverse("clinic:calendar_month_api"))

        self.assertEqual(view_response.status_code, 403)
        self.assertEqual(api_response.status_code, 403)
        mutation = self.client.post(
            reverse("clinic:calendar"),
            {"action": "update_encounter_field", "encounter_id": self.encounter.pk, "field_name": "coverage_type", "value": "Mutual"},
        )
        self.assertEqual(mutation.status_code, 403)
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.coverage_type, CoverageType.PARTICULAR)

    def test_agenda_role_can_read_calendar_view_and_month_api(self):
        agenda_user = get_user_model().objects.create_user(username="calendar-agenda", password="secret123")
        grant_clinic_permissions(agenda_user, "manage_agenda")
        self.client.force_login(agenda_user)

        self.assertEqual(self.client.get(reverse("clinic:calendar")).status_code, 200)
        self.assertEqual(self.client.get(reverse("clinic:calendar_month_api")).status_code, 200)


class SecurityHeadersTests(TestCase):
    def test_csp_uses_nonce_without_unsafe_inline(self):
        response = self.client.get(reverse("login"))

        csp = response["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("style-src 'self'", csp)
        self.assertIn("script-src 'self' 'nonce-", csp)
        self.assertNotIn("'unsafe-inline'", csp)
        self.assertEqual(response["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertIn("camera=()", response["Permissions-Policy"])

    @override_settings(CLINIC_SPECULATION_RULES=True)
    def test_speculation_rules_script_matches_response_nonce(self):
        user = get_user_model().objects.create_user(username="nonce-user", password="secret123")
        grant_clinic_permissions(
            user,
            "manage_agenda",
            "review_medically",
            "view_statistics",
            "manage_clinic_recycle_bin",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("clinic:dashboard"))
        csp = response["Content-Security-Policy"]
        content = response.content.decode("utf-8")
        nonce = csp.split("'nonce-", 1)[1].split("'", 1)[0]

        self.assertIn(f'<script type="speculationrules" nonce="{nonce}">', content)
        self.assertIn('name="csrf-token"', content)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("private", response["Cache-Control"])

    def test_speculation_rules_are_disabled_by_default(self):
        user = get_user_model().objects.create_user(username="default-speculation-user", password="secret123")
        grant_clinic_permissions(user, "manage_agenda")
        self.client.force_login(user)

        response = self.client.get(reverse("clinic:dashboard"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn('data-speculation-rules="off"', content)
        self.assertNotIn('type="speculationrules"', content)

    def test_unauthenticated_html_is_not_marked_private(self):
        response = self.client.get(reverse("login"))

        self.assertNotIn("private, no-store", response.get("Cache-Control", ""))


class ClinicRealtimeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.private_pem = cls.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        cls.issuer = "https://espirometrias-data-center.vercel.app"

    def realtime_settings(self, **overrides):
        values = {
            "CLINIC_REALTIME_ENABLED": True,
            "CLINIC_REALTIME_ISSUER_URL": self.issuer,
            "CLINIC_REALTIME_JWT_PRIVATE_KEY": self.private_pem,
            "CLINIC_REALTIME_JWT_KEY_ID": "clinic-test-key",
            "CLINIC_CLIENT_VERSION": "test-commit",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_REALTIME_PUBLISHABLE_KEY": "sb_publishable_test",
            "SUPABASE_REALTIME_PUBLISH_KEY": "sb_secret_server_test",
        }
        values.update(overrides)
        return override_settings(**values)

    def test_malformed_optional_realtime_url_is_disabled_safely(self):
        from .realtime import realtime_is_enabled

        with self.realtime_settings(CLINIC_REALTIME_ENABLED=False, SUPABASE_URL="https://["):
            self.assertFalse(realtime_is_enabled())

        with self.realtime_settings(SUPABASE_URL="https://["):
            self.assertFalse(realtime_is_enabled())

    def test_review_user_gets_only_private_review_topic_token(self):
        user = get_user_model().objects.create_user(username="realtime-doctor", password="secret123")
        grant_clinic_permissions(user, "review_medically")
        self.client.force_login(user)

        with self.realtime_settings():
            response = self.client.get(reverse("clinic:realtime_token"))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["topics"], ["clinic:review-queue"])
        self.assertEqual(payload["publishableKey"], "sb_publishable_test")
        self.assertNotIn("sb_secret_server_test", response.content.decode("utf-8"))
        claims = jwt.decode(
            payload["token"],
            self.private_key.public_key(),
            algorithms=["RS256"],
            audience="authenticated",
            issuer=self.issuer,
        )
        self.assertEqual(claims["role"], "authenticated")
        self.assertTrue(claims["clinic_review"])
        self.assertFalse(claims["clinic_agenda"])
        self.assertIn("private", response["Cache-Control"])
        self.assertIn("no-store", response["Cache-Control"])

    def test_token_requires_session_and_permission_and_is_disabled_by_default(self):
        response = self.client.get(reverse("clinic:realtime_token"))
        self.assertEqual(response.status_code, 302)

        user = get_user_model().objects.create_user(username="realtime-no-permission", password="secret123")
        self.client.force_login(user)
        with self.realtime_settings():
            forbidden = self.client.get(reverse("clinic:realtime_token"))
        self.assertEqual(forbidden.status_code, 403)

        with self.realtime_settings(CLINIC_REALTIME_ENABLED=False):
            disabled = self.client.get(reverse("clinic:realtime_token"))
        self.assertEqual(disabled.status_code, 404)

    def test_discovery_and_jwks_publish_only_the_configured_public_key(self):
        with self.realtime_settings():
            discovery = self.client.get(reverse("clinic:realtime_openid_configuration"))
            jwks = self.client.get(reverse("clinic:realtime_jwks"))

        self.assertEqual(discovery.status_code, 200)
        self.assertEqual(discovery.json()["issuer"], self.issuer)
        self.assertTrue(discovery.json()["jwks_uri"].endswith("/api/v1/realtime/jwks/"))
        self.assertIn("public", discovery["Cache-Control"])
        self.assertEqual(jwks.status_code, 200)
        self.assertIn("public", jwks["Cache-Control"])
        key, = jwks.json()["keys"]
        self.assertEqual(key["kid"], "clinic-test-key")
        self.assertEqual(key["alg"], "RS256")
        self.assertNotIn("d", key)

    def test_middleware_batches_model_invalidations_until_commit(self):
        from django.http import HttpResponse

        from .realtime import AGENDA_TOPIC, REVIEW_TOPIC, ClinicRealtimeInvalidationMiddleware

        request = RequestFactory().get("/")

        def view(_request):
            patient = Patient.objects.create(full_name="PACIENTE SINTETICO", dni=None)
            patient.full_name = "PACIENTE SINTETICO ACTUALIZADO"
            patient.save(update_fields=["full_name", "updated_at"])
            return HttpResponse("ok")

        with self.realtime_settings(), patch("clinic.realtime.publish_invalidation") as publish:
            with self.captureOnCommitCallbacks(execute=True):
                response = ClinicRealtimeInvalidationMiddleware(view)(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Clinic-Server-Version"], "test-commit")
        self.assertEqual(response["X-Clinic-Client-Version"], "legacy")
        publish.assert_called_once_with(tuple(sorted((AGENDA_TOPIC, REVIEW_TOPIC))))

    def test_broadcast_rest_request_contains_only_generic_invalidation(self):
        from .realtime import AGENDA_TOPIC, REVIEW_TOPIC, publish_invalidation

        fake_response = Mock(status=202)
        fake_response.__enter__ = Mock(return_value=fake_response)
        fake_response.__exit__ = Mock(return_value=False)
        with self.realtime_settings(), patch("urllib.request.urlopen", return_value=fake_response) as open_url:
            self.assertTrue(publish_invalidation({AGENDA_TOPIC, REVIEW_TOPIC}))

        request = open_url.call_args.args[0]
        message = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.full_url, "https://example.supabase.co/realtime/v1/api/broadcast")
        self.assertEqual(request.get_header("Apikey"), "sb_secret_server_test")
        self.assertEqual(len(message["messages"]), 2)
        for item in message["messages"]:
            self.assertEqual(item["event"], "state_changed")
            self.assertEqual(item["payload"], {"version": 1})
            self.assertNotIn("dni", item["payload"])
