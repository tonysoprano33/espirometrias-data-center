from .common import (
    BRONCHODILATOR_WAIT_MINUTES,
    Counter,
    CoverageType,
    DEFAULT_DOCTOR,
    DrappImportForm,
    Encounter,
    EncounterEvent,
    EncounterEventType,
    EncounterStatus,
    Exists,
    F,
    GeneratedReport,
    JsonResponse,
    Patient,
    Prefetch,
    QuickEncounterForm,
    ReferringPhysician,
    ReferringPhysicianForm,
    RowNumber,
    SPANISH_WEEKDAYS,
    StudyType,
    VitalSigns,
    WalkTest,
    Window,
    apply_result_code_to_spirometry,
    assign_encounter_patient_by_dni,
    build_operational_alerts,
    build_operational_time_summary,
    collapse_spaces,
    datetime,
    encounter_has_cycle_data,
    formatear_dni,
    get_agenda_review_visual_state,
    get_attendance_label,
    get_bronchodilator_timer_payload,
    get_default_physician,
    get_latest_report_info,
    get_object_or_404,
    get_operational_minutes,
    get_report_readiness,
    get_result_code_from_encounter,
    get_result_label_from_encounter,
    get_row_state_payload,
    get_row_state_payloads,
    get_status_badge_class,
    get_work_mode,
    is_ajax_request,
    json,
    login_required,
    looks_like_profile_data,
    mark_encounter_attended,
    messages,
    month_calendar,
    never_cache,
    normalize_patient_identity_name,
    parse_optional_int,
    parse_optional_time,
    permission_required,
    purge_expired_recycle_bin,
    quick_form_has_clinical_data,
    record_encounter_event,
    redirect,
    render,
    require_POST,
    require_any_clinic_permission,
    resolve_or_create_physician,
    rest_vital_signs_are_complete,
    reverse,
    review_result_attachments,
    save_vitals_group_values,
    soft_delete_encounter,
    sort_dashboard_encounters,
    sync_attendance_status,
    timedelta,
    timezone,
    transaction,
    unique_encounters_by_patient_day,
)

from .drapp import (
    build_drapp_import_preview,
    confirmed_drapp_rows_from_request,
    extract_drapp_rows_from_browser_ocr,
    extract_drapp_rows_from_screenshot,
    extract_drapp_rows_from_text,
    find_possible_patient_duplicates,
    import_drapp_rows,
    looks_like_drapp_tabular_text,
    summarize_encounter_list,
)
from .statistics import (
    build_cohort_statistics_from_latest_encounters,
    build_diagnosis_distribution,
    build_month_clinical_summary,
    build_mutual_coverage_rows,
    build_patient_profile_summary,
    format_day_label,
    format_month_label,
    get_agenda_encounters_queryset,
    get_latest_coded_encounters_for_statistics,
    render_dashboard_response,
)

def update_inline_field(encounter, field_name: str, raw_value: str, request_user, manual_save: bool = False):
    patient = encounter.patient
    vital, _ = VitalSigns.objects.get_or_create(encounter=encounter)
    raw_text = (raw_value or "").strip()
    if field_name in {"so2_rest", "fc_rest", "so2_post", "fc_post"}:
        raise ValueError("SO2 y FC se guardan juntos con el boton Guardar.")

    if field_name == "patient_name":
        old_value = patient.full_name
        if not raw_text:
            return
        patient.full_name = raw_text.upper()
        patient.save(update_fields=["full_name", "updated_at"])
        if old_value != patient.full_name:
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "Nombre del paciente actualizado",
                actor=request_user,
                details=f"Antes: {old_value} | Ahora: {patient.full_name}",
            )
        return

    if field_name == "patient_dni":
        old_dni = patient.dni or ""
        assign_encounter_patient_by_dni(encounter, raw_value)
        encounter.refresh_from_db()
        new_dni = encounter.patient.dni or ""
        if old_dni != new_dni:
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "DNI actualizado",
                actor=request_user,
                details=f"Antes: {old_dni or '-'} | Ahora: {new_dni or '-'}",
            )
        return

    if field_name == "encounter_time":
        old_label = encounter.encounter_time.strftime("%H:%M") if encounter.encounter_time else "-"
        encounter.encounter_time = parse_optional_time(raw_value)
        new_label = encounter.encounter_time.strftime("%H:%M") if encounter.encounter_time else "-"
    elif field_name == "study_type":
        old_label = encounter.study_type
        encounter.study_type = raw_value or encounter.study_type
        new_label = encounter.study_type
    elif field_name == "coverage_type":
        old_label = encounter.coverage_type
        encounter.coverage_type = raw_value or encounter.coverage_type
        new_label = encounter.coverage_type
    elif field_name == "referring_physician":
        old_label = encounter.referring_physician.full_name if encounter.referring_physician else DEFAULT_DOCTOR
        encounter.referring_physician = resolve_or_create_physician(raw_value) if raw_value else get_default_physician()
        new_label = encounter.referring_physician.full_name if encounter.referring_physician else DEFAULT_DOCTOR
    elif field_name == "so2_rest":
        encounter.updated_by = request_user
        old_value = vital.so2_rest
        vital.so2_rest = parse_optional_int(raw_value, max_value=99)
        vital.save()
        if old_value != vital.so2_rest:
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "SO2 en reposo actualizado",
                actor=request_user,
                details=f"Antes: {old_value if old_value is not None else '-'} | Ahora: {vital.so2_rest if vital.so2_rest is not None else '-'}",
            )
        if manual_save and rest_vital_signs_are_complete(vital):
            mark_encounter_attended(
                encounter,
                request_user,
                details="Se marco como atendido al completar SO2 y FC en reposo.",
            )
        return
    elif field_name == "fc_rest":
        encounter.updated_by = request_user
        old_value = vital.fc_rest
        vital.fc_rest = parse_optional_int(raw_value, max_value=999)
        vital.save()
        if old_value != vital.fc_rest:
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "FC en reposo actualizada",
                actor=request_user,
                details=f"Antes: {old_value if old_value is not None else '-'} | Ahora: {vital.fc_rest if vital.fc_rest is not None else '-'}",
            )
        if manual_save and rest_vital_signs_are_complete(vital):
            mark_encounter_attended(
                encounter,
                request_user,
                details="Se marco como atendido al completar SO2 y FC en reposo.",
            )
        return
    elif field_name == "so2_post":
        encounter.updated_by = request_user
        old_value = vital.so2_post
        vital.so2_post = parse_optional_int(raw_value, max_value=99)
        vital.save()
        if old_value != vital.so2_post:
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "SO2 post caminata actualizada",
                actor=request_user,
                details=f"Antes: {old_value if old_value is not None else '-'} | Ahora: {vital.so2_post if vital.so2_post is not None else '-'}",
            )
        if manual_save and rest_vital_signs_are_complete(vital):
            mark_encounter_attended(
                encounter,
                request_user,
                details="Se marco como atendido al completar SO2 y FC en reposo.",
            )
        return
    elif field_name == "fc_post":
        encounter.updated_by = request_user
        old_value = vital.fc_post
        vital.fc_post = parse_optional_int(raw_value, max_value=999)
        vital.save()
        if old_value != vital.fc_post:
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "FC post caminata actualizada",
                actor=request_user,
                details=f"Antes: {old_value if old_value is not None else '-'} | Ahora: {vital.fc_post if vital.fc_post is not None else '-'}",
            )
        if manual_save and rest_vital_signs_are_complete(vital):
            mark_encounter_attended(
                encounter,
                request_user,
                details="Se marco como atendido al completar SO2 y FC en reposo.",
            )
        return
    elif field_name == "respiratory_result":
        old_label = get_result_code_from_encounter(encounter) or "-"
        apply_result_code_to_spirometry(encounter, raw_value or "")
        encounter.updated_by = request_user
        encounter.save(update_fields=["updated_by", "updated_at"])
        new_label = get_result_code_from_encounter(encounter) or "-"
        if old_label != new_label:
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "Resultado respiratorio actualizado",
                actor=request_user,
                details=f"Antes: {old_label} | Ahora: {new_label}",
            )
        if get_result_code_from_encounter(encounter):
            mark_encounter_attended(
                encounter,
                request_user,
                details="Se marco como atendido al cargar resultado respiratorio.",
            )
        return
    else:
        return

    encounter.updated_by = request_user
    encounter.save(
        update_fields=["encounter_time", "study_type", "coverage_type", "referring_physician", "updated_by", "updated_at"]
    )
    if old_label != new_label:
        labels = {
            "encounter_time": "Hora actualizada",
            "study_type": "Tipo de estudio actualizado",
            "coverage_type": "Cobertura actualizada",
            "referring_physician": "Doctor derivante actualizado",
        }
        record_encounter_event(
            encounter,
            EncounterEventType.UPDATED,
            labels.get(field_name, "Dato actualizado"),
            actor=request_user,
            details=f"Antes: {old_label} | Ahora: {new_label}",
        )


def cycle_attendance(encounter, request_user):
    previous_label = get_attendance_label(encounter)
    if not encounter.attended and not encounter.no_show:
        encounter.attended = True
        encounter.no_show = False
        encounter.attended_at = timezone.now()
    elif encounter.attended:
        encounter.attended = False
        encounter.no_show = True
        encounter.attended_at = None
    else:
        encounter.attended = False
        encounter.no_show = False
        encounter.attended_at = None
        encounter.waiting_started_at = timezone.now()

    sync_attendance_status(encounter)
    encounter.updated_by = request_user
    encounter.save(
        update_fields=[
            "attended",
            "attended_at",
            "no_show",
            "waiting_started_at",
            "status",
            "updated_by",
            "updated_at",
        ]
    )
    new_label = get_attendance_label(encounter)
    if previous_label != new_label:
        record_encounter_event(
            encounter,
            EncounterEventType.ATTENDANCE,
            "Asistencia actualizada",
            actor=request_user,
            details=f"Antes: {previous_label} | Ahora: {new_label}",
        )


@transaction.atomic
def save_quick_encounter(
    form: QuickEncounterForm,
    request_user,
    encounter=None,
    selected_patient=None,
    force_new_patient=False,
):
    default_physician = get_default_physician()
    full_name = form.cleaned_data["patient_name"].strip().upper()
    patient_dni = (form.cleaned_data.get("patient_dni") or "").strip()
    selected_physician = resolve_or_create_physician(form.cleaned_data.get("referring_physician")) or default_physician

    patient = encounter.patient if encounter is not None else selected_patient
    selected_existing_patient = selected_patient is not None
    matched_existing_by_dni = selected_existing_patient
    if selected_existing_patient and patient.deleted_at:
        patient.restore(restore_batch=False)
    if encounter is not None and patient_dni:
        conflicting_patient = Patient.all_objects.filter(dni=patient_dni).exclude(pk=patient.pk).first()
        if conflicting_patient:
            raise ValueError(
                f"El DNI {formatear_dni(patient_dni)} ya pertenece a {conflicting_patient.full_name}. "
                "No se modifico esta atencion."
            )
    if patient is None and patient_dni:
        patient = Patient.all_objects.filter(dni=patient_dni).first()
        if patient is not None and patient.deleted_at:
            patient.restore(restore_batch=False)
        matched_existing_by_dni = patient is not None
    if patient is None and full_name and not force_new_patient:
        patient = Patient.objects.filter(full_name=full_name).order_by("-updated_at").first()
    if patient is None:
        patient = Patient.objects.create(full_name=full_name, dni=patient_dni or None)
    else:
        if not matched_existing_by_dni or normalize_patient_identity_name(patient.full_name) == normalize_patient_identity_name(full_name):
            patient.full_name = full_name
        if patient_dni:
            patient.dni = patient_dni
        patient.save()

    is_new = encounter is None
    if encounter is None:
        encounter = Encounter(
            created_by=request_user,
        )

    has_clinical_data = quick_form_has_clinical_data(form.cleaned_data)
    attended = bool(form.cleaned_data.get("attended")) or has_clinical_data
    no_show = bool(form.cleaned_data.get("no_show"))
    if is_new and not attended:
        no_show = True
    if attended:
        no_show = False
    encounter_time = form.cleaned_data.get("encounter_time")
    if is_new and encounter_time is None:
        encounter_time = timezone.localtime().time().replace(second=0, microsecond=0)
    encounter.patient = patient
    if is_new:
        encounter.encounter_date = timezone.localdate()
    encounter.encounter_time = encounter_time
    encounter.study_type = form.cleaned_data["study_type"]
    if is_new:
        encounter.status = EncounterStatus.PENDIENTE
    encounter.coverage_type = form.cleaned_data["coverage_type"]
    encounter.referring_physician = selected_physician
    encounter.attended = attended
    encounter.no_show = no_show
    encounter.medical_control_today = bool(form.cleaned_data.get("medical_control_today"))
    if attended and encounter.attended_at is None:
        encounter.attended_at = timezone.now()
    elif not attended:
        encounter.attended_at = None
    encounter.updated_by = request_user
    if encounter.pk is None:
        encounter.created_by = request_user
    sync_attendance_status(encounter)
    encounter.save()

    VitalSigns.objects.update_or_create(
        encounter=encounter,
        defaults={
            "so2_rest": form.cleaned_data.get("so2_rest"),
            "fc_rest": form.cleaned_data.get("fc_rest"),
            "so2_post": form.cleaned_data.get("so2_post"),
            "fc_post": form.cleaned_data.get("fc_post"),
        },
    )

    WalkTest.objects.update_or_create(
        encounter=encounter,
        defaults={
            "distance_meters": int(form.cleaned_data.get("distance_meters") or 200),
            "completed": bool(form.cleaned_data.get("completed")),
            "stopped": bool(form.cleaned_data.get("stopped")),
            "symptoms": bool(form.cleaned_data.get("symptoms")),
            "borg_final": int(form.cleaned_data.get("borg_final") or 1),
        },
    )

    result_code = form.cleaned_data.get("respiratory_result") or ""
    result = apply_result_code_to_spirometry(encounter, result_code)
    result.bronchodilator_positive = bool(form.cleaned_data.get("bronchodilator_positive"))
    result_fields = ["bronchodilator_positive", "updated_at"]
    if not is_new:
        result.bronchodilator_negative = bool(form.cleaned_data.get("bronchodilator_negative"))
        if result.bronchodilator_negative:
            result.bronchodilator_positive = False
        result.dx_epoc = form.cleaned_data["dx_epoc"]
        result.dx_asma_bronquial = form.cleaned_data["dx_asma_bronquial"]
        result_fields.extend(["bronchodilator_negative", "dx_epoc", "dx_asma_bronquial"])
    result.save(update_fields=result_fields)
    record_encounter_event(
        encounter,
        EncounterEventType.CREATED if is_new else EncounterEventType.UPDATED,
        "Atencion creada" if is_new else "Atencion editada",
        actor=request_user,
        details=(
            f"Estudio: {encounter.study_type} | Cobertura: {encounter.coverage_type} | "
            f"Asistencia: {get_attendance_label(encounter)}"
        ),
    )
    return encounter


@login_required
def dashboard(request):
    purge_expired_recycle_bin()
    if get_work_mode(request) == "medico":
        return redirect("clinic:doctor_review_list")
    if request.method == "POST":
        require_any_clinic_permission(request, "clinic.manage_agenda")
    today = timezone.localdate()
    quick_initial = {
        "study_type": "Ciclometria",
        "coverage_type": "Particular",
        "distance_meters": 200,
        "completed": True,
        "borg_final": 1,
        "bronchodilator_positive": False,
        "medical_control_today": False,
        "attended": False,
        "no_show": True,
    }
    today_encounters = get_agenda_encounters_queryset().filter(encounter_date=today).order_by(
        "encounter_time", "created_at"
    )
    today_encounters = unique_encounters_by_patient_day(today_encounters)
    today_encounters = sort_dashboard_encounters(today_encounters)
    for encounter in today_encounters:
        encounter.result_code = get_result_code_from_encounter(encounter)
        is_waiting = not encounter.attended and not encounter.no_show and encounter.waiting_started_at is not None
        elapsed_minutes = get_operational_minutes(encounter.waiting_started_at, timezone.now()) if is_waiting else None
        encounter.waiting_elapsed_label = f"Esperando {elapsed_minutes} min" if elapsed_minutes is not None else ""
        encounter.status_css_class = get_status_badge_class(encounter.status)
        encounter.review_visual_state = get_agenda_review_visual_state(encounter)
        encounter.can_generate_report, encounter.report_block_reason = get_report_readiness(encounter)
        encounter.has_generated_reports = len(encounter.generated_reports.all()) > 0
        encounter.has_cycle_data = encounter_has_cycle_data(encounter)
        latest_report_info = get_latest_report_info(encounter)
        encounter.latest_report_url = latest_report_info["latest_report_url"]
        encounter.latest_report_name = latest_report_info["latest_report_name"]
        encounter.complete_report_url = latest_report_info["complete_report_url"]
        encounter.mutual_report_url = latest_report_info["mutual_report_url"]
        encounter.detail_url = latest_report_info["detail_url"]
        encounter.bronchodilator_timer = get_bronchodilator_timer_payload(encounter)
    stats_map = Counter(encounter.status for encounter in today_encounters)
    status_cards = [
        {"value": value, "label": label, "total": stats_map.get(value, 0), "css_class": get_status_badge_class(value)}
        for value, label in EncounterStatus.choices
    ]
    operation_alerts = build_operational_alerts(today_encounters)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "import_drapp":
            import_form = DrappImportForm(request.POST, request.FILES)
            quick_form = QuickEncounterForm(initial=quick_initial)
            physician_form = ReferringPhysicianForm(initial={"active": True})
            if import_form.is_valid():
                imported_rows = []
                raw_text = import_form.cleaned_data.get("raw_text", "")
                ocr_lines_json = import_form.cleaned_data.get("ocr_lines_json", "")
                screenshot = import_form.cleaned_data.get("screenshot")
                browser_ocr_error = None
                screenshot_error = None
                if ocr_lines_json:
                    try:
                        imported_rows.extend(extract_drapp_rows_from_browser_ocr(ocr_lines_json))
                    except ValueError as error:
                        browser_ocr_error = error
                use_raw_text = bool(raw_text) and (not ocr_lines_json or looks_like_drapp_tabular_text(raw_text))
                if raw_text and not use_raw_text and ocr_lines_json:
                    # Cuando la captura ya trae OCR estructurado del navegador,
                    # evitamos reprocesar el texto plano autogenerado porque pierde
                    # la geometria de filas y puede mezclar estudios/clinica con nombres.
                    raw_text = ""
                if use_raw_text and (not imported_rows or looks_like_drapp_tabular_text(raw_text)):
                    imported_rows.extend(extract_drapp_rows_from_text(raw_text))
                if screenshot and not imported_rows:
                    try:
                        if hasattr(screenshot, "seek"):
                            screenshot.seek(0)
                        imported_rows.extend(extract_drapp_rows_from_screenshot(screenshot))
                    except Exception as error:
                        screenshot_error = error
                if not imported_rows:
                    if screenshot_error:
                        import_form.add_error(
                            "screenshot",
                            f"No se pudo leer la captura automaticamente: {screenshot_error}",
                        )
                        if browser_ocr_error:
                            import_form.add_error(
                                "ocr_lines_json",
                                f"El OCR del navegador tampoco se pudo interpretar: {browser_ocr_error}",
                            )
                        messages.warning(
                            request,
                            "La captura no se pudo leer automaticamente. Pega el texto de Drapp y volve a importar.",
                        )
                    elif browser_ocr_error:
                        import_form.add_error(
                            "ocr_lines_json",
                            f"El OCR del navegador devolvio un formato invalido: {browser_ocr_error}",
                        )
                        messages.warning(
                            request,
                            "El OCR del navegador no se pudo interpretar. Proba de nuevo con la captura o subi el archivo manualmente.",
                        )
                    else:
                        messages.warning(
                            request,
                            "Pude leer la captura, pero no encontre filas validas para importar. Proba con una captura donde se vean la hora, el nombre y la cobertura del paciente.",
                        )
                    messages.warning(
                        request,
                        "Si usaste captura desde notebook, ahora la app intenta el archivo original como respaldo cuando el OCR web no arma filas utiles.",
                    )
                    return render_dashboard_response(
                        request,
                        today=today,
                        quick_form=quick_form,
                        import_form=import_form,
                        physician_form=physician_form,
                        today_encounters=today_encounters,
                        status_cards=status_cards,
                        operation_alerts=operation_alerts,
                    )
                import_preview, import_preview_token = build_drapp_import_preview(imported_rows)
                messages.info(request, "Revisa las filas detectadas antes de agregarlas a la agenda.")
                return render_dashboard_response(
                    request,
                    today=today,
                    quick_form=quick_form,
                    import_form=import_form,
                    physician_form=physician_form,
                    today_encounters=today_encounters,
                    status_cards=status_cards,
                    operation_alerts=operation_alerts,
                    import_preview=import_preview,
                    import_preview_token=import_preview_token,
                )
        elif action == "confirm_drapp_import":
            try:
                confirmed_rows = confirmed_drapp_rows_from_request(request)
            except ValueError as error:
                messages.error(request, str(error))
                return redirect("clinic:dashboard")
            if not confirmed_rows:
                messages.warning(request, "No seleccionaste ninguna fila valida para importar.")
                return redirect("clinic:dashboard")
            created, skipped = import_drapp_rows(confirmed_rows, request.user)
            messages.success(
                request,
                f"Drapp confirmado: {created} paciente(s) agregados, {skipped} fila(s) omitidas.",
            )
            return redirect("clinic:dashboard")
        elif action == "add_physician":
            physician_form = ReferringPhysicianForm(request.POST)
            quick_form = QuickEncounterForm(initial=quick_initial)
            import_form = DrappImportForm()
            if physician_form.is_valid():
                physician = physician_form.save(commit=False)
                physician.full_name = collapse_spaces(physician.full_name)
                physician.active = True
                if physician.is_default:
                    ReferringPhysician.objects.filter(is_default=True).update(is_default=False)
                physician.save()
                messages.success(request, f"Doctor derivante agregado: {physician.full_name}")
                return redirect("clinic:dashboard")
        elif action == "update_dni":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            encounter_id = request.POST.get("encounter_id")
            new_dni = (request.POST.get("patient_dni") or "").strip()
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
                .prefetch_related("generated_reports"),
                pk=encounter_id,
            )
            try:
                patient, reassigned = assign_encounter_patient_by_dni(encounter, new_dni)
            except ValueError as error:
                if is_ajax_request(request):
                    return JsonResponse({"ok": False, "message": str(error)}, status=409)
                messages.error(request, str(error))
                return redirect("clinic:dashboard")
            encounter.refresh_from_db()
            if is_ajax_request(request):
                return JsonResponse(
                    {
                        "ok": True,
                        "patient_dni": encounter.patient.dni or "",
                        "patient_dni_display": formatear_dni(encounter.patient.dni) if encounter.patient.dni else "Completar DNI",
                        "message": "Historia clinica unificada por DNI." if reassigned else "",
                        **get_row_state_payload(encounter),
                    }
                )
            if reassigned:
                messages.success(request, f"DNI actualizado. La atencion quedo unificada con la historia de {patient.full_name}.")
            else:
                messages.success(request, f"DNI actualizado para {patient.full_name}.")
            return redirect("clinic:dashboard")
        elif action == "save_vitals_group":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            try:
                save_vitals_group_values(
                    encounter_id=request.POST.get("encounter_id"),
                    group_name=request.POST.get("vitals_group", ""),
                    so2_raw=request.POST.get("so2", ""),
                    fc_raw=request.POST.get("fc", ""),
                    request_user=request.user,
                )
            except (Encounter.DoesNotExist, ValueError) as error:
                message = str(error) or "No se pudieron guardar los signos vitales."
                if is_ajax_request(request):
                    return JsonResponse({"ok": False, "message": message}, status=400)
                messages.error(request, message)
                return redirect("clinic:dashboard")

            encounter = get_object_or_404(
                Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
                .prefetch_related("generated_reports__attachment"),
                pk=request.POST.get("encounter_id"),
            )
            payload = {
                "ok": True,
                "field_name": f"vitals_{request.POST.get('vitals_group', '')}",
                "message": "Signos vitales guardados.",
            }
            payload.update(get_row_state_payload(encounter))
            if is_ajax_request(request):
                return JsonResponse(payload)
            messages.success(request, payload["message"])
            return redirect("clinic:dashboard")
        elif action == "start_bronchodilator_timer":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
                .prefetch_related("generated_reports__attachment"),
                pk=request.POST.get("encounter_id"),
            )
            encounter.bronchodilator_wait_minutes = BRONCHODILATOR_WAIT_MINUTES
            encounter.bronchodilator_administered_at = timezone.now()
            encounter.updated_by = request.user
            encounter.save(
                update_fields=[
                    "bronchodilator_wait_minutes",
                    "bronchodilator_administered_at",
                    "updated_by",
                    "updated_at",
                ]
            )
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "Recordatorio de broncodilatador iniciado",
                actor=request.user,
                details=f"Espera visual de {encounter.bronchodilator_wait_minutes} minutos.",
            )
            payload = {"ok": True, "message": "Recordatorio de broncodilatador iniciado."}
            payload.update(get_row_state_payload(encounter))
            if is_ajax_request(request):
                return JsonResponse(payload)
            messages.success(request, payload["message"])
            return redirect("clinic:dashboard")
        elif action == "clear_bronchodilator_timer":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
                .prefetch_related("generated_reports__attachment"),
                pk=request.POST.get("encounter_id"),
            )
            encounter.bronchodilator_administered_at = None
            encounter.updated_by = request.user
            encounter.save(update_fields=["bronchodilator_administered_at", "updated_by", "updated_at"])
            payload = {"ok": True, "message": "Recordatorio de broncodilatador cancelado."}
            payload.update(get_row_state_payload(encounter))
            if is_ajax_request(request):
                return JsonResponse(payload)
            messages.success(request, payload["message"])
            return redirect("clinic:dashboard")
        elif action == "inline_update":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
                .prefetch_related("generated_reports"),
                pk=request.POST.get("encounter_id"),
            )
            try:
                update_inline_field(
                    encounter=encounter,
                    field_name=request.POST.get("field_name", ""),
                    raw_value=request.POST.get("value", ""),
                    request_user=request.user,
                    manual_save=request.POST.get("manual_save") == "1",
                )
            except ValueError as error:
                if is_ajax_request(request):
                    return JsonResponse({"ok": False, "message": str(error)}, status=400)
                messages.error(request, str(error))
                return redirect("clinic:dashboard")
            encounter.refresh_from_db()
            if is_ajax_request(request):
                payload = {
                    "ok": True,
                    "field_name": request.POST.get("field_name", ""),
                    "value": request.POST.get("value", ""),
                }
                payload.update(get_row_state_payload(encounter))
                if payload["field_name"] == "patient_name":
                    payload["value"] = encounter.patient.full_name
                elif payload["field_name"] == "coverage_type":
                    payload["value"] = encounter.coverage_type
                elif payload["field_name"] == "referring_physician":
                    payload["value"] = str(encounter.referring_physician_id or "")
                elif payload["field_name"] == "encounter_time":
                    payload["value"] = encounter.encounter_time.strftime("%H:%M") if encounter.encounter_time else ""
                elif payload["field_name"] == "study_type":
                    payload["value"] = encounter.study_type
                elif payload["field_name"] == "respiratory_result":
                    payload["value"] = get_result_code_from_encounter(encounter)
                elif payload["field_name"] == "patient_dni":
                    payload["value"] = encounter.patient.dni or ""
                elif payload["field_name"] in ["so2_rest", "fc_rest", "so2_post", "fc_post"]:
                    payload["value"] = payload.get(payload["field_name"], "")
                return JsonResponse(payload)
            return redirect("clinic:dashboard")
        elif action == "toggle_attendance":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
                .prefetch_related("generated_reports"),
                pk=request.POST.get("encounter_id"),
            )
            cycle_attendance(encounter, request.user)
            if is_ajax_request(request):
                payload = {"ok": True, "attended": encounter.attended, "no_show": encounter.no_show}
                payload.update(get_row_state_payload(encounter))
                return JsonResponse(payload)
            return redirect("clinic:dashboard")
        elif action == "toggle_medical_control":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
                .prefetch_related("generated_reports"),
                pk=request.POST.get("encounter_id"),
            )
            encounter.medical_control_today = not encounter.medical_control_today
            encounter.updated_by = request.user
            encounter.save(update_fields=["medical_control_today", "updated_by", "updated_at"])
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                "Control medico actualizado",
                actor=request.user,
                details=f"Control medico hoy: {'si' if encounter.medical_control_today else 'no'}.",
            )
            if is_ajax_request(request):
                payload = {"ok": True, "medical_control_today": encounter.medical_control_today}
                payload.update(get_row_state_payload(encounter))
                return JsonResponse(payload)
            return redirect("clinic:dashboard")
        elif action == "delete_encounter":
            physician_form = ReferringPhysicianForm(initial={"active": True})
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient").prefetch_related("attachments", "generated_reports"),
                pk=request.POST.get("encounter_id"),
            )
            encounter_id = encounter.pk
            patient_name = encounter.patient.full_name
            soft_delete_encounter(
                encounter,
                actor=request.user,
                reason=f"Se elimino la atencion del dia para {patient_name}.",
            )
            if is_ajax_request(request):
                return JsonResponse(
                    {
                        "ok": True,
                        "deleted": True,
                        "encounter_id": encounter_id,
                        "message": f"Se envio a papelera {patient_name}.",
                    }
                )
            messages.success(request, f"Se envio a papelera {patient_name}.")
            return redirect("clinic:dashboard")
        else:
            quick_form = QuickEncounterForm(request.POST)
            import_form = DrappImportForm()
            physician_form = ReferringPhysicianForm(initial={"active": True})
            if quick_form.is_valid():
                duplicate_candidates = []
                selected_patient = None
                force_new_patient = False
                is_duplicate_aware_submit = action == "quick_add"
                if is_duplicate_aware_submit:
                    duplicate_candidates = find_possible_patient_duplicates(
                        quick_form.cleaned_data["patient_name"],
                        quick_form.cleaned_data.get("patient_dni", ""),
                    )
                    duplicate_action = request.POST.get("duplicate_action", "")
                    if duplicate_candidates and not duplicate_action:
                        messages.warning(
                            request,
                            "Encontramos una historia que podria pertenecer a este paciente. Elegi como continuar antes de agendar.",
                        )
                        return render_dashboard_response(
                            request,
                            today=today,
                            quick_form=quick_form,
                            import_form=import_form,
                            physician_form=physician_form,
                            today_encounters=today_encounters,
                            status_cards=status_cards,
                            operation_alerts=operation_alerts,
                            quick_duplicate_candidates=duplicate_candidates,
                        )
                    if duplicate_action.startswith("use_existing:"):
                        try:
                            selected_patient_id = int(duplicate_action.rsplit(":", 1)[1])
                        except (TypeError, ValueError):
                            selected_patient_id = None
                        selected_match = next(
                            (
                                candidate
                                for candidate in duplicate_candidates
                                if candidate["patient"].pk == selected_patient_id and candidate["can_use"]
                            ),
                            None,
                        )
                        if selected_match is None:
                            quick_form.add_error(
                                "patient_name",
                                "La historia elegida no coincide con los datos ingresados. Revisalos y volve a intentar.",
                            )
                            return render_dashboard_response(
                                request,
                                today=today,
                                quick_form=quick_form,
                                import_form=import_form,
                                physician_form=physician_form,
                                today_encounters=today_encounters,
                                status_cards=status_cards,
                                operation_alerts=operation_alerts,
                                quick_duplicate_candidates=duplicate_candidates,
                            )
                        selected_patient = selected_match["patient"]
                    elif duplicate_action == "create_new":
                        if any(candidate["same_dni"] for candidate in duplicate_candidates):
                            quick_form.add_error(
                                "patient_dni",
                                "Ese DNI ya pertenece a una historia existente. Elegi esa historia para no duplicar al paciente.",
                            )
                            return render_dashboard_response(
                                request,
                                today=today,
                                quick_form=quick_form,
                                import_form=import_form,
                                physician_form=physician_form,
                                today_encounters=today_encounters,
                                status_cards=status_cards,
                                operation_alerts=operation_alerts,
                                quick_duplicate_candidates=duplicate_candidates,
                            )
                        if any(candidate["same_name"] for candidate in duplicate_candidates) and not quick_form.cleaned_data.get("patient_dni"):
                            quick_form.add_error(
                                "patient_dni",
                                "Para crear un paciente nuevo con el mismo nombre, completa un DNI distinto en Datos opcionales.",
                            )
                            return render_dashboard_response(
                                request,
                                today=today,
                                quick_form=quick_form,
                                import_form=import_form,
                                physician_form=physician_form,
                                today_encounters=today_encounters,
                                status_cards=status_cards,
                                operation_alerts=operation_alerts,
                                quick_duplicate_candidates=duplicate_candidates,
                            )
                        force_new_patient = True
                try:
                    encounter = save_quick_encounter(
                        quick_form,
                        request.user,
                        selected_patient=selected_patient,
                        force_new_patient=force_new_patient,
                    )
                except ValueError as error:
                    quick_form.add_error("patient_dni", str(error))
                else:
                    messages.success(request, f"Paciente agendado: {encounter.patient.full_name}")
                    return redirect("clinic:dashboard")
    else:
        quick_form = QuickEncounterForm(initial=quick_initial)
        import_form = DrappImportForm()
        physician_form = ReferringPhysicianForm(initial={"active": True})

    return render_dashboard_response(
        request,
        today=today,
        quick_form=quick_form,
        import_form=import_form,
        physician_form=physician_form,
        today_encounters=today_encounters,
        status_cards=status_cards,
        operation_alerts=operation_alerts,
    )


@login_required
@never_cache
def dashboard_rows_state(request):
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    today = timezone.localdate()
    # Row state exposes the latest report of each type, not report history.
    latest_reports = (
        GeneratedReport.objects.select_related("attachment")
        .only("encounter_id", "report_type", "attachment__original_name")
        .annotate(
            latest_rank=Window(
                RowNumber(),
                partition_by=[F("encounter_id"), F("report_type")],
                order_by=[F("created_at").desc(), F("pk").desc()],
            )
        )
        .filter(latest_rank=1)
        .order_by("-created_at", "-pk")
    )
    encounters = (
        Encounter.objects.filter(encounter_date=today)
        .select_related("patient", "referring_physician", "vital_signs", "spirometry_result", "walk_test")
        .only(
            "encounter_date", "encounter_time", "study_type", "status", "coverage_type",
            "attended", "attended_at", "no_show", "waiting_started_at",
            "bronchodilator_administered_at", "medical_control_today",
            "patient__full_name", "patient__dni", "patient__patient_code", "patient__birth_date",
            "referring_physician__full_name",
            "vital_signs__so2_rest", "vital_signs__fc_rest",
            "vital_signs__so2_post", "vital_signs__fc_post",
            "spirometry_result__respiratory_pattern", "spirometry_result__obstruction_grade",
            "spirometry_result__restriction_grade", "walk_test__id",
        )
        .annotate(review_has_result_attachment=Exists(review_result_attachments()))
        .prefetch_related(Prefetch("generated_reports", queryset=latest_reports))
        .order_by("created_at")
    )
    encounters = unique_encounters_by_patient_day(encounters)
    rows = get_row_state_payloads(encounters)
    return JsonResponse(
        {
            "ok": True,
            "date": today.isoformat(),
            "rows": rows,
            "checked_at": timezone.now().isoformat(),
        }
    )


@login_required
def calendar_view(request):
    purge_expired_recycle_bin()
    require_any_clinic_permission(request, "clinic.manage_agenda")
    if request.method == "POST":
        require_any_clinic_permission(request, "clinic.manage_agenda")
    today = timezone.localdate()
    default_off_weekdays = {0, 2, 5, 6}
    month_param = (request.GET.get("month") or "").strip()
    date_param = (request.GET.get("date") or "").strip()

    try:
        if month_param:
            current_month = datetime.strptime(month_param, "%Y-%m").date().replace(day=1)
        else:
            current_month = today.replace(day=1)
    except ValueError:
        current_month = today.replace(day=1)

    try:
        selected_date = datetime.strptime(date_param, "%Y-%m-%d").date() if date_param else today
    except ValueError:
        selected_date = today

    if request.method == "POST":
        action = request.POST.get("action")
        redirect_month = request.POST.get("month") or selected_date.strftime("%Y-%m")
        redirect_date = request.POST.get("date") or selected_date.isoformat()
        if action == "delete_encounter":
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient").prefetch_related("attachments", "generated_reports"),
                pk=request.POST.get("encounter_id"),
            )
            patient_name = encounter.patient.full_name
            soft_delete_encounter(encounter, actor=request.user, reason=f"Se elimino la atencion de {patient_name}.")
            messages.success(request, f"Se envio a papelera {patient_name}.")
            return redirect(f"{reverse('clinic:calendar')}?month={redirect_month}&date={redirect_date}")
        if action == "update_encounter_field":
            encounter = get_object_or_404(
                Encounter.objects.select_related("patient"),
                pk=request.POST.get("encounter_id"),
            )
            field_name = (request.POST.get("field_name") or "").strip()
            raw_value = (request.POST.get("value") or "").strip()
            if field_name == "coverage_type" and raw_value in dict(CoverageType.choices):
                encounter.coverage_type = raw_value
                encounter.save(update_fields=["coverage_type", "updated_at"])
                messages.success(request, f"Cobertura actualizada para {encounter.patient.full_name}.")
            elif field_name == "study_type" and raw_value in dict(StudyType.choices):
                encounter.study_type = raw_value
                encounter.save(update_fields=["study_type", "updated_at"])
                messages.success(request, f"Estudio actualizado para {encounter.patient.full_name}.")
            else:
                messages.error(request, "No pude actualizar ese dato de la agenda.")
            return redirect(f"{reverse('clinic:calendar')}?month={redirect_month}&date={redirect_date}")

    previous_month = (current_month - timedelta(days=1)).replace(day=1)
    next_month = (current_month + timedelta(days=32)).replace(day=1)

    calendar_weeks = month_calendar.Calendar(firstweekday=0).monthdatescalendar(
        current_month.year,
        current_month.month,
    )
    range_start = calendar_weeks[0][0]
    range_end = calendar_weeks[-1][-1]

    calendar_encounters = (
        Encounter.objects.select_related("patient", "vital_signs", "spirometry_result")
        .filter(encounter_date__range=(range_start, range_end))
        .order_by("encounter_date", "encounter_time", "created_at")
    )
    calendar_encounters = unique_encounters_by_patient_day(calendar_encounters)

    encounters_by_date = {}
    for encounter in calendar_encounters:
        day_bucket = encounters_by_date.setdefault(
            encounter.encounter_date,
            {"encounters": [], "total": 0, "attended": 0, "no_show": 0, "mutual": 0},
        )
        day_bucket["encounters"].append(encounter)
        day_bucket["total"] += 1
        if encounter.attended:
            day_bucket["attended"] += 1
        if encounter.no_show:
            day_bucket["no_show"] += 1
        if encounter.coverage_type == "Mutual":
            day_bucket["mutual"] = day_bucket.get("mutual", 0) + 1

    weeks = []
    for week in calendar_weeks:
        week_days = []
        for day_value in week:
            info = encounters_by_date.get(
                day_value,
                {"encounters": [], "total": 0, "attended": 0, "no_show": 0, "mutual": 0},
            )
            pending_total = max(info["total"] - info["attended"] - info["no_show"], 0)
            week_days.append(
                {
                    "date": day_value,
                    "day_number": day_value.day,
                    "iso": day_value.isoformat(),
                    "month_param": day_value.strftime("%Y-%m"),
                    "in_month": day_value.month == current_month.month,
                    "is_today": day_value == today,
                    "is_selected": day_value == selected_date,
                    "is_default_offday": day_value.weekday() in default_off_weekdays,
                    "total": info["total"],
                    "attended": info["attended"],
                    "no_show": info["no_show"],
                    "mutual": info["mutual"],
                    "pending": pending_total,
                    "all_attended": info["total"] > 0 and info["attended"] == info["total"],
                }
            )
        weeks.append(week_days)

    if range_start <= selected_date <= range_end:
        selected_encounters = list(encounters_by_date.get(selected_date, {}).get("encounters", []))
    else:
        selected_encounters = unique_encounters_by_patient_day(
            Encounter.objects.select_related("patient", "vital_signs", "spirometry_result")
            .filter(encounter_date=selected_date)
            .order_by("encounter_time", "created_at")
        )
    for encounter in selected_encounters:
        encounter.result_label = get_result_label_from_encounter(encounter)
        encounter.attendance_label = get_attendance_label(encounter)

    selected_summary = summarize_encounter_list(selected_encounters)
    selected_summary["pending"] = max(
        selected_summary["total"] - selected_summary["attended"] - selected_summary["no_show"],
        0,
    )
    selected_summary["is_default_offday"] = selected_date.weekday() in default_off_weekdays

    context = {
        "today": today,
        "current_month": current_month,
        "current_month_label": format_month_label(current_month),
        "current_month_param": current_month.strftime("%Y-%m"),
        "previous_month_param": previous_month.strftime("%Y-%m"),
        "next_month_param": next_month.strftime("%Y-%m"),
        "selected_date": selected_date,
        "selected_date_label": format_day_label(selected_date),
        "weekday_labels": SPANISH_WEEKDAYS,
        "calendar_weeks": weeks,
        "selected_encounters": selected_encounters,
        "selected_summary": selected_summary,
        "default_offday_labels": ["Lunes", "Miercoles", "Sabado", "Domingo"],
        "coverage_choices": CoverageType.choices,
        "study_choices": StudyType.choices,
    }
    return render(request, "clinic/calendar.html", context)


@login_required
@permission_required("clinic.view_clinical_statistics", raise_exception=True)
def statistics_view(request):
    purge_expired_recycle_bin()
    today = timezone.localdate()
    month_param = (request.GET.get("month") or "").strip()
    current_month_start = today.replace(day=1)

    try:
        selected_month_start = (
            datetime.strptime(month_param, "%Y-%m").date().replace(day=1)
            if month_param
            else current_month_start
        )
    except ValueError:
        selected_month_start = current_month_start

    if selected_month_start > current_month_start:
        selected_month_start = current_month_start

    next_month_start = (selected_month_start + timedelta(days=32)).replace(day=1)
    selected_month_last_day = next_month_start - timedelta(days=1)
    selected_month_end = min(selected_month_last_day, today)
    previous_month_start = (selected_month_start - timedelta(days=1)).replace(day=1)
    can_go_next_month = selected_month_start < current_month_start

    last_week_start = today - timedelta(days=6)
    last_week_encounters = unique_encounters_by_patient_day(
        Encounter.objects.select_related("patient", "spirometry_result", "vital_signs")
        .filter(encounter_date__range=(last_week_start, today))
    )
    encounters_by_day = {}
    for encounter in last_week_encounters:
        encounters_by_day.setdefault(encounter.encounter_date, []).append(encounter)

    last_7_days = []
    for offset in range(6, -1, -1):
        day_value = today - timedelta(days=offset)
        summary = summarize_encounter_list(encounters_by_day.get(day_value, []))
        summary.update(
            {
                "date": day_value,
                "label": format_day_label(day_value),
            }
        )
        last_7_days.append(summary)

    selected_month_qs = Encounter.objects.filter(encounter_date__range=(selected_month_start, selected_month_end))
    selected_month_encounters = unique_encounters_by_patient_day(
        selected_month_qs.select_related("patient", "spirometry_result", "vital_signs", "walk_test").prefetch_related(
            "attachments",
            "generated_reports",
            Prefetch(
                "events",
                queryset=EncounterEvent.objects.filter(event_type=EncounterEventType.IMPORT).only(
                    "id", "encounter_id", "event_type", "metadata"
                ),
            )
        )
    )
    current_month_summary = summarize_encounter_list(selected_month_encounters)
    current_month_alerts = build_operational_alerts(selected_month_encounters)
    status_counts = Counter(encounter.status for encounter in selected_month_encounters)
    status_rows = [
        {"label": label, "total": status_counts[value]}
        for value, label in EncounterStatus.choices
    ]

    profiled_patients = [
        patient
        for patient in Patient.objects.only(
            "id", "patient_code", "full_name", "last_name", "first_name", "dni", "birth_date", "age_reported",
            "gender", "ethnicity", "smoking_status", "patient_group", "height_cm", "weight_kg", "bmi",
            "pack_years", "updated_at"
        ).order_by("-updated_at")
        if looks_like_profile_data(patient)
    ]
    latest_coded_encounters = get_latest_coded_encounters_for_statistics()
    month_patient_ids = {encounter.patient_id for encounter in selected_month_encounters}
    current_month_profiled_patients = [patient for patient in profiled_patients if patient.id in month_patient_ids]
    profile_summary = build_patient_profile_summary(profiled_patients)
    month_profile_summary = build_patient_profile_summary(current_month_profiled_patients)
    cohort_rows, diagnosis_rows = build_cohort_statistics_from_latest_encounters(latest_coded_encounters)
    mutual_coverage_rows = build_mutual_coverage_rows(selected_month_encounters)
    month_clinical_summary = build_month_clinical_summary(selected_month_encounters)
    month_diagnosis_rows = build_diagnosis_distribution(
        [encounter for encounter in selected_month_encounters if get_result_code_from_encounter(encounter)]
    )
    operational_time_summary = build_operational_time_summary(selected_month_encounters)

    context = {
        "today": today,
        "last_7_days": last_7_days,
        "month_label": format_month_label(selected_month_start),
        "selected_month_param": selected_month_start.strftime("%Y-%m"),
        "previous_month_param": previous_month_start.strftime("%Y-%m"),
        "next_month_param": next_month_start.strftime("%Y-%m"),
        "can_go_next_month": can_go_next_month,
        "selected_month_range_label": f"{selected_month_start:%d/%m/%Y} al {selected_month_end:%d/%m/%Y}",
        "is_current_month": selected_month_start == current_month_start,
        "current_month_summary": current_month_summary,
        "current_month_alerts": current_month_alerts,
        "status_rows": status_rows,
        "mutual_coverage_rows": mutual_coverage_rows,
        "month_clinical_summary": month_clinical_summary,
        "month_diagnosis_rows": month_diagnosis_rows,
        "operational_time_summary": operational_time_summary,
        "profile_summary": profile_summary,
        "month_profile_summary": month_profile_summary,
        "latest_profiled_patients": profiled_patients[:10],
        "cohort_rows": cohort_rows,
        "diagnosis_rows": diagnosis_rows,
    }
    return render(request, "clinic/statistics.html", context)


@login_required
def calendar_month_api(request):
    """Read-only month payload used by the incremental Next.js calendar."""
    require_any_clinic_permission(request, "clinic.manage_agenda")
    today = timezone.localdate()
    month_param = (request.GET.get("month") or "").strip()
    date_param = (request.GET.get("date") or "").strip()

    try:
        current_month = (
            datetime.strptime(month_param, "%Y-%m").date().replace(day=1)
            if month_param
            else today.replace(day=1)
        )
    except ValueError:
        current_month = today.replace(day=1)

    try:
        selected_date = datetime.strptime(date_param, "%Y-%m-%d").date() if date_param else today
    except ValueError:
        selected_date = today

    calendar_weeks = month_calendar.Calendar(firstweekday=0).monthdatescalendar(
        current_month.year,
        current_month.month,
    )
    range_start = calendar_weeks[0][0]
    range_end = calendar_weeks[-1][-1]
    encounters = unique_encounters_by_patient_day(
        Encounter.objects.select_related("patient", "referring_physician", "spirometry_result", "vital_signs", "walk_test")
        .prefetch_related("attachments", "generated_reports__attachment")
        .filter(encounter_date__range=(range_start, range_end))
        .order_by("encounter_date", "encounter_time", "created_at")
    )

    encounters_by_date = {}
    for encounter in encounters:
        info = encounters_by_date.setdefault(
            encounter.encounter_date,
            {"encounters": [], "total": 0, "attended": 0, "no_show": 0, "mutual": 0},
        )
        info["encounters"].append(encounter)
        info["total"] += 1
        info["attended"] += int(bool(encounter.attended))
        info["no_show"] += int(bool(encounter.no_show))
        info["mutual"] += int(encounter.coverage_type == CoverageType.MUTUAL)

    weeks = []
    for week in calendar_weeks:
        api_week = []
        for day_value in week:
            info = encounters_by_date.get(
                day_value,
                {"total": 0, "attended": 0, "no_show": 0, "mutual": 0},
            )
            total = info["total"]
            attended = info["attended"]
            no_show = info["no_show"]
            api_week.append(
                {
                    "date": day_value.isoformat(),
                    "day_number": day_value.day,
                    "in_month": day_value.month == current_month.month,
                    "today": day_value == today,
                    "selected": day_value == selected_date,
                    "total": total,
                    "attended": attended,
                    "no_show": no_show,
                    "mutual": info["mutual"],
                    "pending": max(total - attended - no_show, 0),
                    "all_attended": total > 0 and attended == total,
                }
            )
        weeks.append(api_week)

    selected_encounters = list(encounters_by_date.get(selected_date, {}).get("encounters", []))
    if not selected_encounters and not (range_start <= selected_date <= range_end):
        selected_encounters = unique_encounters_by_patient_day(
            Encounter.objects.select_related("patient", "referring_physician", "spirometry_result", "vital_signs", "walk_test")
            .prefetch_related("attachments", "generated_reports__attachment")
            .filter(encounter_date=selected_date)
            .order_by("encounter_time", "created_at")
        )
    selected_encounters = list(selected_encounters)
    summary = summarize_encounter_list(selected_encounters)
    return JsonResponse(
        {
            "ok": True,
            "month": current_month.strftime("%Y-%m"),
            "month_label": format_month_label(current_month),
            "previous_month": (current_month - timedelta(days=1)).replace(day=1).strftime("%Y-%m"),
            "next_month": (current_month + timedelta(days=32)).replace(day=1).strftime("%Y-%m"),
            "selected_date": selected_date.isoformat(),
            "selected_date_label": format_day_label(selected_date),
            "weekdays": SPANISH_WEEKDAYS,
            "weeks": weeks,
            "summary": summary,
            "rows": get_row_state_payloads(selected_encounters),
        }
    )


@login_required
@permission_required("clinic.view_clinical_statistics", raise_exception=True)
def month_statistics_api(request):
    """Fast monthly dashboard payload for Next; detailed legacy tables remain available in Django."""
    today = timezone.localdate()
    month_param = (request.GET.get("month") or "").strip()
    current_month_start = today.replace(day=1)
    try:
        selected_month_start = (
            datetime.strptime(month_param, "%Y-%m").date().replace(day=1)
            if month_param
            else current_month_start
        )
    except ValueError:
        selected_month_start = current_month_start
    if selected_month_start > current_month_start:
        selected_month_start = current_month_start

    next_month_start = (selected_month_start + timedelta(days=32)).replace(day=1)
    selected_month_end = min(next_month_start - timedelta(days=1), today)
    selected_encounters = list(
        unique_encounters_by_patient_day(
            Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test")
            .prefetch_related(
                Prefetch(
                    "events",
                    queryset=EncounterEvent.objects.filter(event_type=EncounterEventType.IMPORT).only(
                        "id", "encounter_id", "event_type", "metadata"
                    ),
                )
            )
            .filter(encounter_date__range=(selected_month_start, selected_month_end))
            .order_by("encounter_date", "encounter_time", "created_at")
        )
    )
    summary = summarize_encounter_list(selected_encounters)
    clinical = build_month_clinical_summary(selected_encounters)
    operational = build_operational_time_summary(selected_encounters)
    mutuals = build_mutual_coverage_rows(selected_encounters)
    diagnoses = build_diagnosis_distribution(
        [encounter for encounter in selected_encounters if get_result_code_from_encounter(encounter)]
    )
    daily = []
    for day_offset in range((selected_month_end - selected_month_start).days + 1):
        day_value = selected_month_start + timedelta(days=day_offset)
        day_encounters = [encounter for encounter in selected_encounters if encounter.encounter_date == day_value]
        day_summary = summarize_encounter_list(day_encounters)
        daily.append({"date": day_value.isoformat(), "label": format_day_label(day_value), **day_summary})

    return JsonResponse(
        {
            "ok": True,
            "month": selected_month_start.strftime("%Y-%m"),
            "month_label": format_month_label(selected_month_start),
            "range_label": f"{selected_month_start:%d/%m/%Y} al {selected_month_end:%d/%m/%Y}",
            "previous_month": (selected_month_start - timedelta(days=1)).replace(day=1).strftime("%Y-%m"),
            "next_month": next_month_start.strftime("%Y-%m"),
            "can_go_next": selected_month_start < current_month_start,
            "summary": summary,
            "clinical": clinical,
            "operational": operational,
            "mutuals": mutuals,
            "diagnoses": diagnoses,
            "daily": daily,
        }
    )


@login_required
def agenda_today_api(request):
    """Stable read API for the gradual Next.js agenda migration."""
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    today = timezone.localdate()
    encounters = (
        Encounter.objects.select_related("patient", "referring_physician", "spirometry_result", "vital_signs", "walk_test")
        .prefetch_related("attachments", "generated_reports__attachment")
        .filter(encounter_date=today)
        .order_by("encounter_time", "created_at")
    )
    encounters = sort_dashboard_encounters(unique_encounters_by_patient_day(encounters))
    rows = get_row_state_payloads(encounters)
    summary = {
        "total": len(rows),
        "attended": sum(1 for row in rows if row["attended"]),
        "no_show": sum(1 for row in rows if row["no_show"]),
    }
    summary["waiting"] = summary["total"] - summary["attended"] - summary["no_show"]
    return JsonResponse(
        {
            "ok": True,
            "date": today.isoformat(),
            "work_mode": get_work_mode(request),
            "summary": summary,
            "rows": rows,
            "checked_at": timezone.now().isoformat(),
        }
    )


def get_agenda_api_payload(request):
    """Read JSON or form data for the versioned agenda API."""
    if request.content_type and request.content_type.startswith("application/json"):
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("El cuerpo JSON de la agenda no es valido.") from error
        if not isinstance(payload, dict):
            raise ValueError("La agenda espera un objeto JSON.")
        return payload
    return request.POST


def serialize_duplicate_candidates(candidates):
    return [
        {
            "patient_id": candidate["patient"].pk,
            "patient_name": candidate["patient"].full_name,
            "dni_display": formatear_dni(candidate["patient"].dni) if candidate["patient"].dni else "Sin DNI",
            "match_summary": candidate["match_summary"],
            "coverage_hint": candidate["coverage_hint"],
            "can_use": candidate["can_use"],
        }
        for candidate in candidates
    ]


def agenda_api_row_response(encounter, *, status=200, message=""):
    payload = {"ok": True, "message": message}
    payload.update(get_row_state_payload(encounter))
    return JsonResponse(payload, status=status)


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def agenda_quick_add_api(request):
    """Create an encounter through the same validated service as the Django form."""
    try:
        payload = get_agenda_api_payload(request)
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)

    quick_data = {
        "patient_name": payload.get("patient_name", ""),
        "patient_dni": payload.get("patient_dni", ""),
        "encounter_time": payload.get("encounter_time", ""),
        "study_type": payload.get("study_type", StudyType.CICLOMETRIA),
        "coverage_type": payload.get("coverage_type", CoverageType.PARTICULAR),
        "referring_physician": payload.get("referring_physician", ""),
        "distance_meters": payload.get("distance_meters", 200),
        "completed": payload.get("completed", True),
        "borg_final": payload.get("borg_final", 1),
        "medical_control_today": payload.get("medical_control_today", False),
        "no_show": True,
    }
    form = QuickEncounterForm(quick_data)
    if not form.is_valid():
        return JsonResponse(
            {"ok": False, "message": "Revisa los datos del paciente.", "errors": form.errors.get_json_data()},
            status=400,
        )

    candidates = find_possible_patient_duplicates(
        form.cleaned_data["patient_name"],
        form.cleaned_data.get("patient_dni", ""),
    )
    duplicate_action = str(payload.get("duplicate_action", "") or "")
    selected_patient = None
    force_new_patient = False
    if candidates and not duplicate_action:
        return JsonResponse(
            {
                "ok": False,
                "needs_duplicate_choice": True,
                "message": "Encontramos una posible historia existente. Elegi antes de agendar.",
                "candidates": serialize_duplicate_candidates(candidates),
            },
            status=409,
        )
    if duplicate_action == "use_existing":
        try:
            selected_patient_id = int(payload.get("patient_id"))
        except (TypeError, ValueError):
            selected_patient_id = None
        selected_match = next(
            (
                candidate
                for candidate in candidates
                if candidate["patient"].pk == selected_patient_id and candidate["can_use"]
            ),
            None,
        )
        if selected_match is None:
            return JsonResponse({"ok": False, "message": "La historia elegida ya no coincide con los datos."}, status=400)
        selected_patient = selected_match["patient"]
    elif duplicate_action == "create_new":
        if any(candidate["same_dni"] for candidate in candidates):
            return JsonResponse({"ok": False, "message": "Ese DNI ya pertenece a una historia existente."}, status=400)
        if any(candidate["same_name"] for candidate in candidates) and not form.cleaned_data.get("patient_dni"):
            return JsonResponse(
                {"ok": False, "message": "Para crear una historia nueva con ese nombre, completa un DNI distinto."},
                status=400,
            )
        force_new_patient = True

    try:
        encounter = save_quick_encounter(
            form,
            request.user,
            selected_patient=selected_patient,
            force_new_patient=force_new_patient,
        )
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)
    return agenda_api_row_response(encounter, status=201, message=f"Paciente agendado: {encounter.patient.full_name}")


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def agenda_attendance_api(request, pk):
    encounter = get_object_or_404(Encounter.objects.select_related("patient"), pk=pk)
    cycle_attendance(encounter, request.user)
    return agenda_api_row_response(encounter, message="Asistencia actualizada.")


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def agenda_vitals_api(request, pk):
    try:
        payload = get_agenda_api_payload(request)
        encounter = save_vitals_group_values(
            encounter_id=pk,
            group_name=str(payload.get("group", "") or ""),
            so2_raw=str(payload.get("so2", "") or ""),
            fc_raw=str(payload.get("fc", "") or ""),
            request_user=request.user,
        )
    except (Encounter.DoesNotExist, ValueError) as error:
        return JsonResponse({"ok": False, "message": str(error) or "No se pudieron guardar los signos vitales."}, status=400)
    return agenda_api_row_response(encounter, message="Signos vitales guardados.")


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def agenda_inline_field_api(request, pk):
    try:
        payload = get_agenda_api_payload(request)
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)
    field_name = str(payload.get("field_name", "") or "").strip()
    allowed_fields = {
        "patient_name",
        "patient_dni",
        "encounter_time",
        "study_type",
        "coverage_type",
        "referring_physician",
        "respiratory_result",
    }
    if field_name not in allowed_fields:
        return JsonResponse({"ok": False, "message": "Ese campo no se puede actualizar desde la agenda."}, status=400)
    encounter = get_object_or_404(Encounter.objects.select_related("patient"), pk=pk)
    try:
        update_inline_field(
            encounter=encounter,
            field_name=field_name,
            raw_value=str(payload.get("value", "") or ""),
            request_user=request.user,
            manual_save=True,
        )
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)
    encounter.refresh_from_db()
    return agenda_api_row_response(encounter, message="Dato actualizado.")


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def agenda_medical_control_api(request, pk):
    encounter = get_object_or_404(Encounter.objects.select_related("patient"), pk=pk)
    encounter.medical_control_today = not encounter.medical_control_today
    encounter.updated_by = request.user
    encounter.save(update_fields=["medical_control_today", "updated_by", "updated_at"])
    record_encounter_event(
        encounter,
        EncounterEventType.UPDATED,
        "Control medico actualizado",
        actor=request.user,
        details=f"Control medico hoy: {'si' if encounter.medical_control_today else 'no'}.",
    )
    return agenda_api_row_response(encounter, message="Control medico actualizado.")
