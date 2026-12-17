from .common import (
    Attachment,
    AttachmentKind,
    CoverageType,
    DEFAULT_DOCTOR,
    Encounter,
    F,
    GeneratedReport,
    OuterRef,
    Prefetch,
    QuickEncounterForm,
    RESULT_CODE_SUGGESTIONS,
    ReferringPhysician,
    SPANISH_MONTHS,
    SPANISH_WEEKDAYS,
    Subquery,
    build_mutual_cvl_result,
    build_result_preview_images,
    build_walk_measurement_rows,
    build_walk_test_assessment,
    collapse_spaces,
    construir_informe_espirometria,
    date,
    datetime,
    formatear_dni,
    get_encounter_inconsistencies,
    get_latest_result_attachment,
    get_result_code_from_encounter,
    get_result_label_for_code,
    get_result_label_from_encounter,
    limpiar_entero,
    mean,
    normalizar_medico,
    normalizar_patron,
    parse_result_code,
    render,
    safe_attachment_url,
    timezone,
    unique_encounters_by_patient_day,
)

from .drapp import infer_coverage_type, summarize_encounter_list

def format_month_label(value: date) -> str:
    return f"{SPANISH_MONTHS[value.month - 1]} {value.year}"


def format_day_label(value: date) -> str:
    weekday = SPANISH_WEEKDAYS[value.weekday()]
    return f"{weekday} {value.day:02d}/{value.month:02d}/{value.year}"


def get_period_summary(queryset):
    if hasattr(queryset, "select_related"):
        encounters = queryset.select_related("patient")
    else:
        encounters = queryset
    return summarize_encounter_list(unique_encounters_by_patient_day(encounters))


def percent(part: int, total: int) -> int:
    return round((part / total) * 100) if total else 0


def format_average(number, digits: int = 1) -> str:
    if number is None:
        return "-"
    return f"{number:.{digits}f}".replace(".", ",")


def normalize_gender_bucket(raw_value: str) -> str:
    text = str(raw_value or "").strip().lower()
    if not text:
        return "Sin dato"
    if "femen" in text or text == "mujer":
        return "Femenino"
    if "mascul" in text or text == "hombre":
        return "Masculino"
    return collapse_spaces(raw_value)


def normalize_smoking_bucket(raw_value: str) -> str:
    text = str(raw_value or "").strip().lower()
    if not text:
        return "Sin dato"
    if "ex" in text and "fum" in text:
        return "Ex fumador"
    if "no" in text and "fum" in text:
        return "No fumador"
    if "fum" in text:
        return "Fumador"
    return collapse_spaces(raw_value)


def build_count_rows(values):
    counter = {}
    for value in values:
        counter[value] = counter.get(value, 0) + 1
    return [
        {"label": label, "total": total}
        for label, total in sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    ]


def build_patient_profile_summary(patients):
    patients = list(patients)
    total = len(patients)
    if total == 0:
        return {
            "total": 0,
            "women": 0,
            "men": 0,
            "smokers": 0,
            "with_birth_date": 0,
            "women_percent": 0,
            "men_percent": 0,
            "smokers_percent": 0,
            "avg_age": "-",
            "avg_height": "-",
            "avg_weight": "-",
            "avg_bmi": "-",
            "avg_pack_years": "-",
            "gender_rows": [],
            "smoking_rows": [],
            "ethnicity_rows": [],
            "profile_completion_percent": 0,
        }

    genders = [normalize_gender_bucket(patient.gender) for patient in patients]
    smoking = [normalize_smoking_bucket(patient.smoking_status) for patient in patients]
    ethnicities = [collapse_spaces(patient.ethnicity) or "Sin dato" for patient in patients]

    women = sum(1 for value in genders if value == "Femenino")
    men = sum(1 for value in genders if value == "Masculino")
    smokers = sum(1 for value in smoking if value == "Fumador")

    ages = [patient.age_reported for patient in patients if patient.age_reported is not None]
    heights = [patient.height_cm for patient in patients if patient.height_cm is not None]
    weights = [float(patient.weight_kg) for patient in patients if patient.weight_kg is not None]
    bmis = [float(patient.bmi) for patient in patients if patient.bmi is not None]
    pack_years = [float(patient.pack_years) for patient in patients if patient.pack_years is not None]

    completed_profiles = 0
    for patient in patients:
        required_points = [
            bool(patient.patient_code or patient.dni),
            bool(patient.full_name),
            patient.birth_date is not None or patient.age_reported is not None,
            bool(patient.gender),
            patient.height_cm is not None,
            patient.weight_kg is not None,
        ]
        if sum(1 for point in required_points if point) >= 5:
            completed_profiles += 1

    return {
        "total": total,
        "women": women,
        "men": men,
        "smokers": smokers,
        "with_birth_date": sum(1 for patient in patients if patient.birth_date is not None),
        "women_percent": percent(women, total),
        "men_percent": percent(men, total),
        "smokers_percent": percent(smokers, total),
        "avg_age": format_average(mean(ages), 1) if ages else "-",
        "avg_height": format_average(mean(heights), 1) if heights else "-",
        "avg_weight": format_average(mean(weights), 1) if weights else "-",
        "avg_bmi": format_average(mean(bmis), 2) if bmis else "-",
        "avg_pack_years": format_average(mean(pack_years), 1) if pack_years else "-",
        "gender_rows": build_count_rows(genders),
        "smoking_rows": build_count_rows(smoking),
        "ethnicity_rows": build_count_rows(ethnicities)[:6],
        "profile_completion_percent": percent(completed_profiles, total),
    }


SEVERITY_RANK = {
    "Leve": 1,
    "Moderada": 2,
    "Moderadamente severa": 3,
    "Severa": 4,
}


def get_result_severity_score(encounter) -> int | None:
    code = get_result_code_from_encounter(encounter)
    parsed = parse_result_code(code)
    if not parsed:
        return None
    if parsed["canonical_code"] == "N":
        return 0
    restriction_score = SEVERITY_RANK.get(parsed["restriction_grade"], 0)
    obstruction_score = SEVERITY_RANK.get(parsed["obstruction_grade"], 0)
    if parsed["pattern"] == "Mixto":
        return max(restriction_score, obstruction_score) + min(restriction_score, obstruction_score)
    return max(restriction_score, obstruction_score)


def get_measured_metric(result, metric_name: str, key: str):
    if not result:
        return None
    values = result.measured_values or {}
    metric_values = values.get(metric_name, {})
    try:
        value = metric_values.get(key)
    except AttributeError:
        return None
    return value


def describe_progression(previous_encounter, current_encounter):
    previous_result = getattr(previous_encounter, "spirometry_result", None)
    current_result = getattr(current_encounter, "spirometry_result", None)
    if not previous_result or not current_result:
        return {"label": "Sin base", "tone": "muted", "detail": "Todavia no hay dos estudios comparables."}

    previous_score = get_result_severity_score(previous_encounter)
    current_score = get_result_severity_score(current_encounter)
    previous_fev1 = get_measured_metric(previous_result, "fev1", "percent")
    current_fev1 = get_measured_metric(current_result, "fev1", "percent")

    if previous_score is not None and current_score is not None and current_score < previous_score:
        return {"label": "Mejoro", "tone": "ok", "detail": "El patron actual es menos severo que el estudio previo."}
    if previous_score is not None and current_score is not None and current_score > previous_score:
        return {"label": "Empeoro", "tone": "warn", "detail": "El patron actual es mas severo que el estudio previo."}
    if previous_fev1 is not None and current_fev1 is not None:
        delta = float(current_fev1) - float(previous_fev1)
        if delta >= 8:
            return {
                "label": "Mejoro",
                "tone": "ok",
                "detail": f"FEV1 % subio {delta:.1f} puntos frente al estudio previo.",
            }
        if delta <= -8:
            return {
                "label": "Empeoro",
                "tone": "warn",
                "detail": f"FEV1 % bajo {abs(delta):.1f} puntos frente al estudio previo.",
            }
    return {"label": "Estable", "tone": "muted", "detail": "No hay cambios clinicos marcados respecto del estudio previo."}


def format_progression_metric(value, suffix=""):
    if value is None:
        return "-"
    try:
        normalized = float(value)
    except (TypeError, ValueError):
        return "-"
    rendered = f"{normalized:.1f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{rendered}{suffix}"


def build_progression_snapshot(encounter):
    result = getattr(encounter, "spirometry_result", None)
    vital = getattr(encounter, "vital_signs", None)
    return {
        "date": encounter.encounter_date,
        "result_code": get_result_code_from_encounter(encounter) or "Sin resultado",
        "result_label": get_result_label_from_encounter(encounter) or "Sin resultado final",
        "fev1_percent": format_progression_metric(get_measured_metric(result, "fev1", "percent"), "%"),
        "fvc_percent": format_progression_metric(get_measured_metric(result, "fvc", "percent"), "%"),
        "so2_post": format_progression_metric(getattr(vital, "so2_post", None), "%"),
    }


def build_longitudinal_comparison(encounters):
    """Summarize the first, middle, and latest finalized study for one patient."""
    coded_encounters = sorted(
        (encounter for encounter in encounters if get_result_code_from_encounter(encounter)),
        key=lambda encounter: (
            encounter.encounter_date or date.min,
            encounter.encounter_time or datetime.min.time(),
            encounter.created_at,
        ),
    )
    if len(coded_encounters) < 2:
        return None

    baseline = coded_encounters[0]
    latest = coded_encounters[-1]
    previous = coded_encounters[-2]
    middle = coded_encounters[len(coded_encounters) // 2] if len(coded_encounters) >= 3 else None
    return {
        "total": len(coded_encounters),
        "baseline": build_progression_snapshot(baseline),
        "middle": build_progression_snapshot(middle) if middle else None,
        "latest": build_progression_snapshot(latest),
        "global": describe_progression(baseline, latest),
        "latest_change": describe_progression(previous, latest),
    }


def get_patient_age_value(patient) -> int | None:
    if patient.birth_date:
        today = timezone.localdate()
        return today.year - patient.birth_date.year - (
            (today.month, today.day) < (patient.birth_date.month, patient.birth_date.day)
        )
    if patient.age_reported is not None:
        return int(patient.age_reported)
    return None


def get_latest_coded_encounter(patient):
    encounters = sorted(
        [
            encounter
            for encounter in patient.encounters.all()
            if get_result_code_from_encounter(encounter)
        ],
        key=lambda encounter: (
            encounter.encounter_date or date.min,
            encounter.encounter_time or datetime.min.time(),
            encounter.created_at,
        ),
        reverse=True,
    )
    return encounters[0] if encounters else None


def build_diagnosis_distribution(encounters):
    rows = []
    counter = {}
    for encounter in encounters:
        code = get_result_code_from_encounter(encounter) or "Sin carga"
        counter[code] = counter.get(code, 0) + 1
    total = sum(counter.values())
    for code, quantity in sorted(counter.items(), key=lambda item: (-item[1], item[0])):
        rows.append(
            {
                "code": code,
                "label": get_result_label_for_code(code),
                "total": quantity,
                "percent": percent(quantity, total),
            }
        )
    return rows


def get_mutual_coverage_name(encounter) -> str:
    direct_name = collapse_spaces(getattr(encounter, "coverage_name", ""))
    if direct_name:
        return direct_name

    # Imports made before coverage_name existed still keep the original mutual
    # in their traceability event. Reuse it so historical statistics remain useful.
    events = getattr(encounter, "events", None)
    if events is not None:
        for event in events.all():
            raw_name = collapse_spaces((event.metadata or {}).get("coverage_raw", ""))
            if raw_name and infer_coverage_type(raw_name) == CoverageType.MUTUAL:
                return raw_name
    return "Mutual sin nombre"


def build_mutual_coverage_rows(encounters):
    """Summarize named mutual coverages without mixing them with particulares."""
    mutual_encounters = [
        encounter for encounter in encounters if encounter.coverage_type == CoverageType.MUTUAL
    ]
    grouped = {}
    for encounter in mutual_encounters:
        name = get_mutual_coverage_name(encounter)
        bucket = grouped.setdefault(
            name,
            {"name": name, "total": 0, "attended": 0, "with_result": 0},
        )
        bucket["total"] += 1
        bucket["attended"] += int(bool(encounter.attended))
        bucket["with_result"] += int(bool(get_result_code_from_encounter(encounter)))

    total_mutual = len(mutual_encounters)
    rows = []
    for bucket in grouped.values():
        rows.append(
            {
                **bucket,
                "share_percent": percent(bucket["total"], total_mutual),
                "attendance_percent": percent(bucket["attended"], bucket["total"]),
            }
        )
    return sorted(rows, key=lambda row: (-row["total"], row["name"]))


def build_month_clinical_summary(encounters):
    """Return descriptive monthly indicators; they never replace medical judgement."""
    encounters = list(encounters)
    attended = [encounter for encounter in encounters if encounter.attended]
    coded = [encounter for encounter in encounters if get_result_code_from_encounter(encounter)]
    normal = [encounter for encounter in coded if get_result_code_from_encounter(encounter) == "N"]
    bronchodilator_positive = [
        encounter
        for encounter in encounters
        if getattr(getattr(encounter, "spirometry_result", None), "bronchodilator_positive", False)
    ]
    comparable_so2 = []
    for encounter in encounters:
        vital = getattr(encounter, "vital_signs", None)
        if vital and vital.so2_rest is not None and vital.so2_post is not None:
            comparable_so2.append(vital.so2_rest - vital.so2_post)

    return {
        "with_result": len(coded),
        "result_completion_percent": percent(len(coded), len(attended)),
        "normal": len(normal),
        "altered": max(len(coded) - len(normal), 0),
        "bronchodilator_positive": len(bronchodilator_positive),
        "with_so2_comparison": len(comparable_so2),
        "so2_drop_4_or_more": sum(1 for drop in comparable_so2 if drop >= 4),
    }


def build_cohort_statistics_from_latest_encounters(latest_encounters):
    latest_encounters = list(latest_encounters)

    cohorts = [
        ("Hombres 60+", lambda patient: normalize_gender_bucket(patient.gender) == "Masculino" and (get_patient_age_value(patient) or -1) >= 60),
        ("Mujeres 60+", lambda patient: normalize_gender_bucket(patient.gender) == "Femenino" and (get_patient_age_value(patient) or -1) >= 60),
        ("40 a 59 años", lambda patient: 40 <= (get_patient_age_value(patient) or -1) <= 59),
        ("Menores de 40", lambda patient: 0 <= (get_patient_age_value(patient) or -1) < 40),
        ("Fumadores", lambda patient: normalize_smoking_bucket(patient.smoking_status) == "Fumador"),
        ("No fumadores", lambda patient: normalize_smoking_bucket(patient.smoking_status) == "No fumador"),
    ]

    rows = []
    for label, matcher in cohorts:
        encounters = [encounter for encounter in latest_encounters if matcher(encounter.patient)]
        total = len(encounters)
        diagnosis_rows = build_diagnosis_distribution(encounters)
        top_row = diagnosis_rows[0] if diagnosis_rows else None
        abnormal = sum(1 for encounter in encounters if (get_result_code_from_encounter(encounter) or "") not in {"", "N"})
        rows.append(
            {
                "label": label,
                "total": total,
                "abnormal_percent": percent(abnormal, total),
                "top_code": top_row["code"] if top_row else "-",
                "top_percent": top_row["percent"] if top_row else 0,
                "top_label": top_row["label"] if top_row else "Sin datos",
            }
        )
    return rows, build_diagnosis_distribution(latest_encounters)


def build_cohort_statistics(patients):
    """Compatibility helper for callers that already have patient histories loaded."""
    return build_cohort_statistics_from_latest_encounters(
        latest
        for patient in patients
        if (latest := get_latest_coded_encounter(patient))
    )


def get_latest_coded_encounters_for_statistics():
    """Fetch one final spirometry result per patient without loading full histories."""
    coded_patterns = ("Normal", "Obstructivo", "Restrictivo", "Mixto")
    latest_encounter_id = (
        Encounter.objects.filter(
            patient_id=OuterRef("patient_id"),
            spirometry_result__respiratory_pattern__in=coded_patterns,
        )
        .order_by("-encounter_date", F("encounter_time").desc(nulls_last=True), "-created_at")
        .values("pk")[:1]
    )
    return (
        Encounter.objects.filter(pk=Subquery(latest_encounter_id))
        .select_related("patient", "spirometry_result")
        .only(
            "id",
            "patient_id",
            "encounter_date",
            "encounter_time",
            "created_at",
            "patient__id",
            "patient__birth_date",
            "patient__age_reported",
            "patient__gender",
            "patient__smoking_status",
            "spirometry_result__id",
            "spirometry_result__respiratory_pattern",
            "spirometry_result__obstruction_grade",
            "spirometry_result__restriction_grade",
        )
    )


def build_inconsistency_message(encounter):
    flags = get_encounter_inconsistencies(encounter)
    if not flags:
        return ""
    return "Advertencias: " + " | ".join(flags)


def build_print_context_for_encounter(encounter):
    patient = encounter.patient
    vital = getattr(encounter, "vital_signs", None)
    walk = getattr(encounter, "walk_test", None)
    result = getattr(encounter, "spirometry_result", None)
    if not get_result_code_from_encounter(encounter):
        raise ValueError("Falta el resultado final del medico.")

    patron = normalizar_patron(getattr(result, "respiratory_pattern", "Normal"))
    grado_obst = (getattr(result, "obstruction_grade", "") or "Leve").strip().lower()
    grado_rest = (getattr(result, "restriction_grade", "") or "Leve").strip().lower()
    informe = construir_informe_espirometria(patron, grado_obst, grado_rest)
    broncodilatador_positivo = bool(getattr(result, "bronchodilator_positive", False))
    dx_epoc = bool(getattr(result, "dx_epoc", False))
    dx_asma_bronquial = bool(getattr(result, "dx_asma_bronquial", False))

    so2 = limpiar_entero(getattr(vital, "so2_rest", ""), default="") if vital else ""
    fc = limpiar_entero(getattr(vital, "fc_rest", ""), default="") if vital else ""
    include_walk = encounter.study_type == "Ciclometria" and (vital is not None or walk is not None)
    walk_rows = []
    if include_walk:
        walk_rows = build_walk_measurement_rows(vital, walk)

    pdf_attachment = get_latest_result_attachment(encounter)
    pdf_attachment_url = safe_attachment_url(pdf_attachment)
    try:
        pdf_preview_pages = (
            build_result_preview_images(pdf_attachment, image_url=pdf_attachment_url)
            if pdf_attachment
            else []
        )
    except Exception:
        pdf_preview_pages = []
    include_mutual_packet = encounter.coverage_type == CoverageType.MUTUAL and include_walk
    walk_assessment = (
        build_walk_test_assessment(
            getattr(vital, "so2_rest", None),
            getattr(vital, "so2_post", None),
            completed=bool(getattr(walk, "completed", True)),
            stopped=bool(getattr(walk, "stopped", False)),
            symptoms=bool(getattr(walk, "symptoms", False)),
        )
        if include_walk
        else None
    )

    return {
        "encounter": encounter,
        "patient_name": str(patient.full_name or "").strip().upper(),
        "dni": formatear_dni(patient.dni),
        "doctor_name": normalizar_medico(getattr(encounter.referring_physician, "full_name", DEFAULT_DOCTOR)),
        "print_date": encounter.encounter_date.strftime("%d/%m/%Y"),
        "so2": so2,
        "fc": fc,
        "report_text": informe,
        "is_normal": patron == "Normal",
        "bronchodilator_positive": broncodilatador_positivo,
        "bronchodilator_negative": bool(getattr(result, "bronchodilator_negative", False)),
        "dx_epoc": dx_epoc,
        "dx_asma_bronquial": dx_asma_bronquial,
        "pattern": patron,
        "include_walk": include_walk,
        "walk_rows": walk_rows,
        "distance": str(getattr(walk, "distance_meters", "") or "200"),
        "completed": bool(getattr(walk, "completed", True)),
        "stopped": bool(getattr(walk, "stopped", False)),
        "symptoms": bool(getattr(walk, "symptoms", False)),
        "walk_assessment": walk_assessment,
        "include_mutual_packet": include_mutual_packet,
        "mutual_cvl_result": build_mutual_cvl_result(patron, grado_obst, grado_rest),
        "pdf_preview_pages": pdf_preview_pages,
        "pdf_attachment": pdf_attachment,
        "pdf_attachment_url": pdf_attachment_url,
    }


def render_dashboard_response(
    request,
    *,
    today,
    quick_form,
    import_form,
    physician_form,
    today_encounters,
    status_cards,
    operation_alerts,
    import_preview=None,
    import_preview_token="",
    quick_duplicate_candidates=None,
):
    quick_duplicate_candidates = quick_duplicate_candidates or []
    attendance_summary = {
        "total": len(today_encounters),
        "attended": sum(1 for encounter in today_encounters if encounter.attended),
        "no_show": sum(1 for encounter in today_encounters if encounter.no_show),
    }
    attendance_summary["waiting"] = (
        attendance_summary["total"]
        - attendance_summary["attended"]
        - attendance_summary["no_show"]
    )
    context = {
        "today": today,
        "today_encounters": today_encounters,
        "status_cards": status_cards,
        "quick_form": quick_form,
        "import_form": import_form,
        "physician_form": physician_form,
        "study_choices": [choice for choice in QuickEncounterForm.base_fields["study_type"].choices],
        "coverage_choices": [("Mutual", "Mutual"), ("Particular", "Particular")],
        "physician_choices": ReferringPhysician.objects.filter(active=True).order_by("full_name"),
        "result_code_suggestions": RESULT_CODE_SUGGESTIONS,
        "operation_alerts": operation_alerts,
        "attendance_summary": attendance_summary,
        "import_preview": import_preview or [],
        "import_preview_token": import_preview_token,
        "quick_duplicate_candidates": quick_duplicate_candidates,
        "quick_duplicate_has_same_dni": any(candidate["same_dni"] for candidate in quick_duplicate_candidates),
        "quick_duplicate_has_same_name": any(candidate["same_name"] for candidate in quick_duplicate_candidates),
    }
    return render(request, "clinic/dashboard.html", context)


def get_agenda_encounters_queryset():
    return (
        Encounter.objects.select_related(
            "patient", "referring_physician", "vital_signs", "spirometry_result", "walk_test"
        )
        .defer(
            "technician_notes",
            "spirometry_result__suggested_bronchodilator_reason",
            "spirometry_result__physician_comment",
            "spirometry_result__measured_values",
            "spirometry_result__suggested_summary",
            "walk_test__minute_readings",
        )
        .prefetch_related(
            Prefetch(
                "attachments",
                queryset=Attachment.objects.filter(
                    file_kind__in=[AttachmentKind.PDF_RESULTADO, AttachmentKind.FOTO_RESULTADO]
                ).only("id", "encounter_id", "file_kind", "created_at"),
            ),
            Prefetch(
                "generated_reports",
                queryset=GeneratedReport.objects.select_related("attachment").only(
                    "id",
                    "encounter_id",
                    "report_type",
                    "created_at",
                    "attachment_id",
                    "attachment__id",
                    "attachment__original_name",
                ),
            ),
        )
    )
