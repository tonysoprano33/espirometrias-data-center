from .common import (
    Attachment,
    AttachmentAnalysisStatus,
    AttachmentKind,
    DoctorReviewForm,
    Encounter,
    EncounterEventType,
    EncounterStatus,
    Exists,
    GeneratedReport,
    JsonResponse,
    OuterRef,
    Paginator,
    Q,
    RESULT_CODE_SUGGESTIONS,
    SPIROMETRY_ANALYSIS_VERSION,
    analyze_result_attachment,
    apply_result_code_to_spirometry,
    attachment_access_url,
    build_doctor_review_queue,
    build_result_preview_images,
    build_review_vitals_context,
    build_spirometry_suggestion_from_pdf,
    build_stored_suggestion_context,
    classify_result_upload,
    datetime,
    encounter_has_review_pdf,
    formatear_dni,
    get_attendance_label,
    get_doctor_review_done_statuses,
    get_encounter_inconsistencies,
    get_latest_result_attachment,
    get_object_or_404,
    get_print_readiness,
    get_result_code_from_encounter,
    get_result_file_status,
    get_result_label_from_encounter,
    get_work_mode,
    is_result_image_attachment,
    local_field_file_path,
    login_required,
    looks_like_profile_data,
    mark_encounter_attended,
    messages,
    never_cache,
    parse_result_code,
    permission_required,
    purge_expired_recycle_bin,
    record_encounter_event,
    redirect,
    render,
    require_POST,
    reverse,
    review_result_attachments,
    save_attachment_analysis_status,
    store_spirometry_analysis,
    timezone,
    unique_encounters_by_patient_day,
)

from .statistics import format_day_label
from .agenda import get_agenda_api_payload
from ..analysis_queue import analysis_queue_enabled, enqueue_attachment_analysis
from ..telegram_bot import (
    auto_send_result_to_telegram,
    has_active_doctor_links,
    telegram_is_configured,
)

@login_required
@permission_required("clinic.review_medically", raise_exception=True)
def doctor_review_list(request):
    purge_expired_recycle_bin()
    search_query = request.GET.get("q", "").strip()
    date_str = request.GET.get("date", "").strip()
    # Keep the doctor's queue on the same local calendar day as Inicio/Calendario.
    today = timezone.localdate()

    selected_date = today
    if date_str:
        try:
            selected_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            selected_date = today

    encounters_qs = (
        Encounter.objects.select_related("patient", "spirometry_result")
        .prefetch_related("attachments")
    )

    if search_query:
        # If searching, we search across all dates to find the patient
        encounters_qs = encounters_qs.filter(
            Q(patient__full_name__icontains=search_query) | Q(patient__dni__icontains=search_query)
        )
    else:
        # Default view: only selected date
        encounters_qs = encounters_qs.filter(encounter_date=selected_date)
    encounters = list(unique_encounters_by_patient_day(encounters_qs.order_by("-encounter_date", "-created_at")))

    review_cards = []
    counters = {"pending": 0, "missing_pdf": 0, "done": 0}
    done_statuses = get_doctor_review_done_statuses()

    # Search results show system-wide counters; otherwise reuse the selected-day rows.
    counter_encounters = encounters
    if search_query:
        counter_encounters = unique_encounters_by_patient_day(
            Encounter.objects.select_related("patient", "spirometry_result", "vital_signs")
            .only(
                "encounter_date", "attended", "no_show", "status", "study_type",
                "patient__dni", "patient__full_name",
                "spirometry_result__respiratory_pattern", "spirometry_result__obstruction_grade",
                "spirometry_result__restriction_grade",
                "vital_signs__so2_rest", "vital_signs__fc_rest",
                "vital_signs__so2_post", "vital_signs__fc_post",
            )
            .annotate(
                review_has_result_attachment=Exists(review_result_attachments()),
                dedupe_has_generated_report=Exists(GeneratedReport.objects.filter(encounter_id=OuterRef("pk"))),
            )
            .order_by("-encounter_date", "-created_at")
        )

    for enc in counter_encounters:
        has_pdf = encounter_has_review_pdf(enc)
        is_done = enc.status in done_statuses
        if is_done:
            counters["done"] += 1
        elif enc.attended and has_pdf:
            counters["pending"] += 1
        else:
            counters["missing_pdf"] += 1

    for encounter in encounters:
        pdf_attachment = get_latest_result_attachment(encounter)
        file_status = get_result_file_status(encounter, pdf_attachment)
        result_code = get_result_code_from_encounter(encounter)
        has_pdf = bool(pdf_attachment)
        is_done = encounter.status in done_statuses

        if is_done:
            review_state = "done"
            state_label = "Resultado listo"
            state_help = f"Resultado cargado: {result_code or 'N/A'}."
            action_label = "Ver revision"
            priority = 3
        elif encounter.attended and has_pdf:
            review_state = "pending"
            state_label = "Revisar ahora"
            state_help = "Paciente atendido con PDF cargado. Falta que el medico marque el resultado."
            action_label = "Revisar PDF"
            priority = 1
        else:
            review_state = "missing_pdf"
            state_label = "Sin PDF / no atendido"
            state_help = "Todavia no esta listo para revision medica."
            action_label = "Abrir ficha"
            priority = 2

        review_cards.append(
            {
                "encounter": encounter,
                "pdf_attachment": pdf_attachment,
                "file_status": file_status,
                "result_code": result_code,
                "review_state": review_state,
                "state_label": state_label,
                "state_help": state_help,
                "action_label": action_label,
                "priority": priority,
            }
        )

    # Sort: pending with PDF first, then missing PDF, then done.
    review_cards.sort(
        key=lambda card: (
            card["priority"],
            -card["encounter"].encounter_date.toordinal(),
            -(card["encounter"].encounter_time.hour * 60 + card["encounter"].encounter_time.minute) if card["encounter"].encounter_time else 0,
        )
    )

    paginator = Paginator(review_cards, 20) # More per page if filtered
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    return render(
        request,
        "clinic/doctor_review_list.html",
        {
            "page_obj": page_obj,
            "review_counters": counters,
            "search_query": search_query,
            "selected_date": selected_date.strftime("%Y-%m-%d"),
            "display_date": selected_date,
            "today": today,
        },
    )


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
def doctor_review_queue_api(request):
    """Read-only review queue for Next; the diagnostic form remains in Django until parity is verified."""
    search_query = (request.GET.get("q") or "").strip()
    date_param = (request.GET.get("date") or "").strip()
    today = timezone.localdate()
    try:
        selected_date = datetime.strptime(date_param, "%Y-%m-%d").date() if date_param else today
    except ValueError:
        selected_date = today
    try:
        page_number = max(int(request.GET.get("page", "1")), 1)
    except (TypeError, ValueError):
        page_number = 1

    encounters_qs = Encounter.objects.select_related("patient", "spirometry_result").prefetch_related("attachments")
    if search_query:
        encounter_filter = Q(patient__full_name__icontains=search_query) | Q(patient__dni__icontains=search_query)
        encounters_qs = encounters_qs.filter(encounter_filter)
    else:
        encounters_qs = encounters_qs.filter(encounter_date=selected_date)
    encounters = list(unique_encounters_by_patient_day(encounters_qs.order_by("-encounter_date", "-created_at")))
    done_statuses = get_doctor_review_done_statuses()
    counters = {"pending": 0, "missing_pdf": 0, "done": 0}
    for encounter in encounters:
        if encounter.status in done_statuses:
            counters["done"] += 1
        elif encounter.attended and encounter_has_review_pdf(encounter):
            counters["pending"] += 1
        else:
            counters["missing_pdf"] += 1

    queue_rows = []
    for encounter in encounters:
        has_pdf = encounter_has_review_pdf(encounter)
        is_done = encounter.status in done_statuses
        if is_done:
            review_state, label, help_text, action_label, priority = (
                "done", "Resultado listo", f"Resultado cargado: {get_result_code_from_encounter(encounter) or 'N/A'}.", "Ver revision", 3
            )
        elif encounter.attended and has_pdf:
            review_state, label, help_text, action_label, priority = (
                "pending", "Revisar ahora", "Paciente atendido con PDF cargado. Falta que el medico marque el resultado.", "Revisar PDF", 1
            )
        else:
            review_state, label, help_text, action_label, priority = (
                "missing_pdf", "Sin PDF / no atendido", "Todavia no esta listo para revision medica.", "Abrir ficha", 2
            )
        file_status = get_result_file_status(encounter, get_latest_result_attachment(encounter))
        queue_rows.append(
            {
                "encounter_id": encounter.pk,
                "date": encounter.encounter_date.isoformat(),
                "date_short": encounter.encounter_date.strftime("%d/%m"),
                "time": encounter.encounter_time.strftime("%H:%M") if encounter.encounter_time else "Sin hora",
                "patient_name": encounter.patient.full_name,
                "dni": formatear_dni(encounter.patient.dni) if encounter.patient.dni else "Sin DNI",
                "study_type": encounter.study_type,
                "coverage_type": encounter.coverage_type,
                "medical_control_today": encounter.medical_control_today,
                "review_state": review_state,
                "state_label": label,
                "state_help": help_text,
                "file_status": file_status["label"],
                "file_status_key": file_status["key"],
                "action_label": action_label,
                "review_url": reverse("clinic:doctor_review_detail", args=[encounter.pk]),
                "priority": priority,
            }
        )
    queue_rows.sort(key=lambda row: (row["priority"], row["date"], row["time"]))
    page_obj = Paginator(queue_rows, 20).get_page(page_number)
    return JsonResponse(
        {
            "ok": True,
            "date": selected_date.isoformat(),
            "date_label": format_day_label(selected_date),
            "today": today.isoformat(),
            "query": search_query,
            "counters": counters,
            "page": page_obj.number,
            "pages": page_obj.paginator.num_pages,
            "has_previous": page_obj.has_previous(),
            "has_next": page_obj.has_next(),
            "rows": list(page_obj.object_list),
        }
    )


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
def doctor_review_detail_api(request, pk):
    """Clinical review data for Next without changing the established diagnostic workflow."""
    encounter = get_object_or_404(
        Encounter.objects.select_related("patient", "spirometry_result", "vital_signs", "walk_test").prefetch_related("attachments"),
        pk=pk,
    )
    attachment = get_latest_result_attachment(encounter)
    file_status = get_result_file_status(encounter, attachment)
    suggestion = build_stored_suggestion_context(getattr(encounter, "spirometry_result", None)) or {}
    queue_info = build_doctor_review_queue(encounter.encounter_date, encounter)
    previous_encounter = queue_info["previous_encounter"]
    next_encounter = queue_info["next_encounter"]
    can_print, print_block_reason = get_print_readiness(encounter, ignore_attendance=True)
    can_edit_file = (
        get_work_mode(request) == "espirometrista"
        and request.user.has_perm("clinic.manage_agenda")
    )
    return JsonResponse(
        {
            "ok": True,
            "encounter_id": encounter.pk,
            "patient_name": encounter.patient.full_name,
            "dni": formatear_dni(encounter.patient.dni) if encounter.patient.dni else "Sin DNI",
            "date": encounter.encounter_date.isoformat(),
            "date_label": format_day_label(encounter.encounter_date),
            "time": encounter.encounter_time.strftime("%H:%M") if encounter.encounter_time else "Sin hora",
            "study_type": encounter.study_type,
            "coverage_type": encounter.coverage_type,
            "result_code": get_result_code_from_encounter(encounter),
            "result_label": get_result_label_from_encounter(encounter),
            "medical_control_today": encounter.medical_control_today,
            "technician_notes": encounter.technician_notes or "",
            "bronchodilator_positive": bool(getattr(getattr(encounter, "spirometry_result", None), "bronchodilator_positive", False)),
            "can_edit_file": can_edit_file,
            "file": {
                "present": bool(attachment),
                "url": attachment_access_url(attachment) if attachment else "",
                "name": attachment.original_name if attachment else "",
                "is_image": bool(attachment and is_result_image_attachment(attachment)),
                "status": file_status,
            },
            "suggestion": suggestion,
            "vitals": build_review_vitals_context(encounter),
            "legacy_review_url": reverse("clinic:doctor_review_detail", args=[encounter.pk]),
            "print_url": reverse("clinic:encounter_print", args=[encounter.pk]) + "?auto=1",
            "can_print": can_print,
            "print_block_reason": print_block_reason,
            "result_code_options": [code for code, _label in RESULT_CODE_SUGGESTIONS],
            "previous": {"id": previous_encounter.pk, "name": previous_encounter.patient.full_name} if previous_encounter else None,
            "next": {"id": next_encounter.pk, "name": next_encounter.patient.full_name} if next_encounter else None,
            "pending_total": queue_info["pending_total"],
        }
    )


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
@require_POST
def doctor_review_preview_api(request, pk):
    """Load the large study preview after the clinical review screen is visible."""
    encounter = get_object_or_404(
        Encounter.objects.select_related("patient", "spirometry_result").prefetch_related("attachments"),
        pk=pk,
    )
    attachment = get_latest_result_attachment(encounter)
    preview_pages = []
    preview_error = ""
    analysis_queued = False
    suggestion = build_stored_suggestion_context(getattr(encounter, "spirometry_result", None))

    if attachment and is_result_image_attachment(attachment):
        try:
            preview_pages = build_result_preview_images(attachment)
        except Exception:
            preview_error = "No se pudo mostrar el archivo. Usa Abrir archivo grande para verlo aparte."
    elif attachment and attachment.file_kind == AttachmentKind.PDF_RESULTADO:
        spirometry_result = getattr(encounter, "spirometry_result", None)
        stored_values = getattr(spirometry_result, "measured_values", None) or {}
        needs_reanalysis = stored_values.get("_analysis_version") != SPIROMETRY_ANALYSIS_VERSION
        needs_analysis = needs_reanalysis or not suggestion

        if needs_analysis:
            suggestion = None
            if analysis_queue_enabled():
                try:
                    with local_field_file_path(attachment.file) as attachment_path:
                        try:
                            preview_pages = build_result_preview_images(
                                attachment,
                                local_pdf_path=attachment_path,
                            )
                        except Exception:
                            preview_error = "No se pudo mostrar el archivo. Usa Abrir archivo grande para verlo aparte."
                except Exception:
                    if not preview_error:
                        preview_error = "No se pudo mostrar el archivo. Usa Abrir archivo grande para verlo aparte."
                enqueue_attachment_analysis(attachment, analysis_payload_json="")
                analysis_queued = True
            else:
                try:
                    with local_field_file_path(attachment.file) as attachment_path:
                        try:
                            preview_pages = build_result_preview_images(
                                attachment,
                                local_pdf_path=attachment_path,
                            )
                        except Exception:
                            preview_error = "No se pudo mostrar el archivo. Usa Abrir archivo grande para verlo aparte."

                        generated_suggestion = build_spirometry_suggestion_from_pdf(
                            str(attachment_path),
                            attachment_id=attachment.pk,
                        )

                    if generated_suggestion.get("code"):
                        spirometry_result = store_spirometry_analysis(
                            encounter,
                            {**generated_suggestion, "source": "server-pdf-text"},
                        )
                        encounter.spirometry_result = spirometry_result
                        suggestion = build_stored_suggestion_context(spirometry_result)
                        save_attachment_analysis_status(attachment, AttachmentAnalysisStatus.DETECTED)
                except Exception:
                    save_attachment_analysis_status(
                        attachment,
                        AttachmentAnalysisStatus.FAILED,
                        "No se pudieron leer datos automáticamente. El archivo quedó guardado y podés reintentar.",
                    )
                    if not preview_error:
                        preview_error = "No se pudo completar la lectura automática del archivo."
        else:
            try:
                preview_pages = build_result_preview_images(attachment)
            except Exception:
                preview_error = "No se pudo mostrar el archivo. Usa Abrir archivo grande para verlo aparte."

    payload = {
        "ok": True,
        "pages": preview_pages,
        "is_image": bool(attachment and is_result_image_attachment(attachment)),
        "preview_error": preview_error,
        "file_status": get_result_file_status(encounter, attachment),
        "suggestion": suggestion,
        "analysis_queued": analysis_queued,
    }
    response = JsonResponse(payload)
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def doctor_review_upload_api(request, pk):
    """Upload and analyze an original study from Next without deciding the medical result."""
    if get_work_mode(request) != "espirometrista":
        return JsonResponse(
            {"ok": False, "message": "Solo la sesion Espirometro puede reemplazar el PDF o la foto."},
            status=403,
        )

    encounter = get_object_or_404(Encounter.objects.select_related("patient"), pk=pk)
    uploaded_file = request.FILES.get("pdf_file")
    if not uploaded_file:
        return JsonResponse({"ok": False, "message": "Elegi un PDF o una foto antes de subir."}, status=400)

    try:
        file_kind, mime_type = classify_result_upload(uploaded_file)
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)

    attachment = Attachment(
        encounter=encounter,
        file_kind=file_kind,
        original_name=uploaded_file.name,
        mime_type=mime_type,
        uploaded_by=request.user,
        analysis_status=AttachmentAnalysisStatus.UPLOADED,
    )
    attachment.file.save(uploaded_file.name, uploaded_file, save=True)
    analysis = {}
    snapshot = {}
    changed_fields = []
    patient_identity_mismatch = False
    reading_error = ""
    analysis_queued = False
    analysis_payload_json = str(request.POST.get("analysis_payload_json", "") or "")
    if analysis_queue_enabled():
        enqueue_attachment_analysis(attachment, analysis_payload_json=analysis_payload_json)
        analysis_queued = True
    else:
        analysis, snapshot, changed_fields, patient_identity_mismatch, reading_error = analyze_result_attachment(
            encounter,
            attachment,
            analysis_payload_json=analysis_payload_json,
        )
    event_metadata = {
        "analysis_source": analysis.get("source", "") if analysis else "",
        "suggested_code": analysis.get("code", "") if analysis else "",
    }
    if analysis_queued:
        event_metadata["analysis_queued"] = True
    record_encounter_event(
        encounter,
        EncounterEventType.DOCUMENT,
        "Resultado de espirometria cargado",
        actor=request.user,
        details=f"Archivo: {uploaded_file.name}",
        metadata=event_metadata,
    )
    mark_encounter_attended(
        encounter,
        request.user,
        details="Se marco como atendido al cargar el resultado de espirometria desde Next.",
    )
    auto_send_result_to_telegram(encounter, actor=request.user)

    if analysis_queued:
        message = "Archivo guardado. La lectura automatica quedo en cola y se actualizara en segundo plano."
    elif patient_identity_mismatch:
        message = "El archivo se guardo, pero sus datos no se aplicaron porque parecen corresponder a otro paciente."
    elif reading_error:
        message = "El archivo se guardo, pero no se pudieron leer datos automaticamente. Podes reintentar desde la ficha avanzada."
    elif snapshot:
        message = "Archivo leido y datos del paciente actualizados. El resultado final sigue pendiente del medico."
    elif analysis.get("code"):
        message = "Archivo leido y sugerencia preparada. El medico debe elegir el resultado final."
    else:
        message = "Archivo guardado correctamente."

    return JsonResponse(
        {
            "ok": True,
            "message": message,
            "file_status": get_result_file_status(encounter, attachment),
            "changed_fields": changed_fields,
            "analysis_queued": analysis_queued,
        }
    )


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
@require_POST
def doctor_review_result_api(request, pk):
    """Save the doctor's final code using the same clinical fields as the classic review form."""
    try:
        payload = get_agenda_api_payload(request)
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)
    raw_result = str(payload.get("respiratory_result", "") or "")
    parsed_result = parse_result_code(raw_result)
    if parsed_result is None or not parsed_result["canonical_code"]:
        return JsonResponse(
            {"ok": False, "message": "Usa un codigo valido: N, OL, OM, OMS, OS, RL, RM, RMS, RS o mixto."},
            status=400,
        )
    encounter = get_object_or_404(Encounter.objects.select_related("patient", "spirometry_result"), pk=pk)
    spirometry_result = apply_result_code_to_spirometry(encounter, parsed_result["canonical_code"])
    previous_attendance_label = get_attendance_label(encounter)
    encounter.attended = True
    if encounter.attended_at is None:
        encounter.attended_at = timezone.now()
    encounter.no_show = False
    encounter.status = EncounterStatus.REVISADA
    encounter.updated_by = request.user
    encounter.validated_by = request.user
    encounter.validated_at = timezone.now()
    encounter.save(update_fields=["attended", "attended_at", "no_show", "status", "updated_by", "validated_by", "validated_at", "updated_at"])
    if previous_attendance_label != get_attendance_label(encounter):
        record_encounter_event(encounter, EncounterEventType.ATTENDANCE, "Asistencia actualizada automaticamente", actor=request.user, details="Se marco como atendido al guardar la revision medica desde Next.")
    record_encounter_event(encounter, EncounterEventType.REVIEW, "Revision medica validada", actor=request.user, details=f"Resultado validado: {get_result_code_from_encounter(encounter) or '-'}")
    return JsonResponse({"ok": True, "message": "Resultado medico guardado.", "result_code": get_result_code_from_encounter(encounter), "result_label": get_result_label_from_encounter(encounter)})


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
def doctor_review_detail(request, pk):
    encounter = get_object_or_404(
        Encounter.objects.select_related(
            "patient",
            "spirometry_result",
            "vital_signs",
            "walk_test",
        ).prefetch_related("attachments"),
        pk=pk,
    )

    current_result = get_result_code_from_encounter(encounter)
    can_edit_bronchodilator = (
        get_work_mode(request) == "espirometrista"
        and request.user.has_perm("clinic.manage_agenda")
    )

    if request.method == "POST" and request.POST.get("action") == "retry_pdf_analysis":
        if not can_edit_bronchodilator:
            messages.error(request, "La relectura del archivo solo está disponible en modo Espirometrista.")
            return redirect("clinic:doctor_review_detail", pk=encounter.pk)
        pdf_attachment = get_latest_result_attachment(encounter)
        if not pdf_attachment:
            messages.error(request, "No hay un PDF o foto cargada para releer.")
            return redirect("clinic:doctor_review_detail", pk=encounter.pk)

        if analysis_queue_enabled():
            enqueue_attachment_analysis(pdf_attachment, analysis_payload_json="")
            messages.success(request, "Lectura automatica encolada. El resultado se actualizara en segundo plano.")
            return redirect("clinic:doctor_review_detail", pk=encounter.pk)
        analysis, snapshot, changed_fields, patient_identity_mismatch, reading_error = analyze_result_attachment(
            encounter,
            pdf_attachment,
        )
        if reading_error:
            messages.warning(request, reading_error)
        elif patient_identity_mismatch:
            messages.warning(
                request,
                "Se leyeron datos para sugerencia, pero no se actualizaron porque el archivo parece corresponder a otra persona.",
            )
        else:
            detail = "Lectura del archivo actualizada."
            if changed_fields:
                detail += f" Datos actualizados: {', '.join(changed_fields)}."
            messages.success(request, detail)
        return redirect("clinic:doctor_review_detail", pk=encounter.pk)

    if request.method == "POST":
        form = DoctorReviewForm(request.POST, request.FILES)
        if form.is_valid():
            pdf_file = form.cleaned_data.get("pdf_file")
            analysis_payload_json = form.cleaned_data.get("analysis_payload_json", "")
            extraction_message = ""
            analysis = {}
            snapshot = {}
            changed_fields = []
            patient_identity_mismatch = False
            reading_error = ""
            analysis_queued = False
            if pdf_file:
                file_kind, mime_type = classify_result_upload(pdf_file)
                attachment = Attachment(
                    encounter=encounter,
                    file_kind=file_kind,
                    original_name=pdf_file.name,
                    mime_type=mime_type,
                    uploaded_by=request.user,
                    analysis_status=AttachmentAnalysisStatus.UPLOADED,
                )
                attachment.file.save(pdf_file.name, pdf_file, save=True)
                if analysis_queue_enabled():
                    enqueue_attachment_analysis(attachment, analysis_payload_json=analysis_payload_json)
                    analysis_queued = True
                    extraction_message = " Archivo guardado; la lectura automatica quedo en cola."
                else:
                    analysis, snapshot, changed_fields, patient_identity_mismatch, reading_error = analyze_result_attachment(
                        encounter,
                        attachment,
                        analysis_payload_json=analysis_payload_json,
                    )
                    if reading_error:
                        messages.warning(request, reading_error)
                event_metadata = {
                    "analysis_source": analysis.get("source", "") if analysis else "",
                    "suggested_code": analysis.get("code", "") if analysis else "",
                }
                if analysis_queued:
                    event_metadata["analysis_queued"] = True
                record_encounter_event(
                    encounter,
                    EncounterEventType.DOCUMENT,
                    "Resultado de espirometria cargado",
                    actor=request.user,
                    details=f"Archivo: {pdf_file.name}",
                    metadata=event_metadata,
                )
                mark_encounter_attended(
                    encounter,
                    request.user,
                    details="Se marco como atendido al cargar el resultado de espirometria.",
                )
                auto_send_result_to_telegram(encounter, actor=request.user)
                if analysis_queued:
                    pass
                elif snapshot and patient_identity_mismatch:
                    extracted_name = snapshot.get("full_name") or "-"
                    extracted_code = snapshot.get("patient_code") or snapshot.get("dni") or "-"
                    mismatch_message = (
                        f" El PDF parece corresponder a otra persona ({extracted_name} / doc {extracted_code}). "
                        "Se leyo para sugerencia, pero no se actualizaron datos del paciente actual."
                    )
                    extraction_message = mismatch_message
                    messages.warning(request, mismatch_message.strip())
                elif snapshot:
                    extracted_name = snapshot.get("full_name") or encounter.patient.full_name
                    extracted_code = snapshot.get("patient_code") or snapshot.get("dni") or "-"
                    extraction_message = f" PDF leido: {extracted_name} / doc {extracted_code}."
                    if changed_fields:
                        extraction_message += f" Datos actualizados: {', '.join(changed_fields)}."
                elif analysis.get("code"):
                    extraction_message = f" Sugerencia automatica: {analysis.get('summary')}."
                elif file_kind == AttachmentKind.FOTO_RESULTADO:
                    extraction_message = " Foto cargada correctamente."
            else:
                pdf_attachment = get_latest_result_attachment(encounter)
                if pdf_attachment:
                    if analysis_queue_enabled():
                        if (
                            analysis_payload_json
                            or pdf_attachment.analysis_status
                            in {
                                AttachmentAnalysisStatus.UPLOADED,
                                AttachmentAnalysisStatus.QUEUED,
                                AttachmentAnalysisStatus.FAILED,
                            }
                        ):
                            enqueue_attachment_analysis(
                                pdf_attachment,
                                analysis_payload_json=analysis_payload_json,
                            )
                            analysis_queued = True
                            extraction_message = " Lectura automatica encolada."
                    else:
                        analysis, snapshot, changed_fields, patient_identity_mismatch, reading_error = analyze_result_attachment(
                            encounter,
                            pdf_attachment,
                            analysis_payload_json=analysis_payload_json,
                        )
                        if reading_error:
                            messages.warning(request, reading_error)
                        elif snapshot and not patient_identity_mismatch:
                            extracted_name = snapshot.get("full_name") or encounter.patient.full_name
                            extracted_code = snapshot.get("patient_code") or snapshot.get("dni") or "-"
                            extraction_message = f" PDF revisado: {extracted_name} / doc {extracted_code}."
                            if changed_fields:
                                extraction_message += f" Datos actualizados: {', '.join(changed_fields)}."

            result_code = form.cleaned_data.get("respiratory_result") or current_result or ""
            if not result_code:
                no_result_message = (
                    "Archivo cargado. La lectura automatica quedo en cola; cuando termine podes revisar la sugerencia y guardar el resultado medico."
                    if analysis_queued
                    else "Archivo cargado y sugerencia preparada. Elegi el resultado medico o usa el boton sugerido y guarda la revision."
                )
                messages.success(request, no_result_message)
                return redirect("clinic:doctor_review_detail", pk=encounter.pk)
            spirometry_result = apply_result_code_to_spirometry(encounter, result_code)
            if can_edit_bronchodilator:
                spirometry_result.bronchodilator_positive = bool(form.cleaned_data.get("bronchodilator_positive"))
                result_fields = ["bronchodilator_positive", "updated_at"]
                if spirometry_result.bronchodilator_positive:
                    spirometry_result.bronchodilator_negative = False
                    result_fields.append("bronchodilator_negative")
                spirometry_result.save(update_fields=result_fields)
            previous_attendance_label = get_attendance_label(encounter)
            encounter.attended = True
            if encounter.attended_at is None:
                encounter.attended_at = timezone.now()
            encounter.no_show = False
            encounter.status = EncounterStatus.REVISADA
            encounter.updated_by = request.user
            encounter.validated_by = request.user
            encounter.validated_at = timezone.now()
            encounter.save(
                update_fields=[
                    "attended",
                    "attended_at",
                    "no_show",
                    "status",
                    "updated_by",
                    "validated_by",
                    "validated_at",
                    "updated_at",
                ]
            )
            if previous_attendance_label != get_attendance_label(encounter):
                record_encounter_event(
                    encounter,
                    EncounterEventType.ATTENDANCE,
                    "Asistencia actualizada automaticamente",
                    actor=request.user,
                    details="Se marco como atendido al guardar la revision medica.",
                )
            record_encounter_event(
                encounter,
                EncounterEventType.REVIEW,
                "Revision medica validada",
                actor=request.user,
                details=f"Resultado validado: {get_result_code_from_encounter(encounter) or '-'}",
            )

            messages.success(request, "Revision medica guardada correctamente." + extraction_message)
            return redirect("clinic:doctor_review_detail", pk=encounter.pk)
    else:
        form = DoctorReviewForm(
            initial={
                "respiratory_result": current_result,
                "bronchodilator_positive": bool(
                    getattr(getattr(encounter, "spirometry_result", None), "bronchodilator_positive", False)
                ),
            }
        )

    pdf_attachment = get_latest_result_attachment(encounter)
    pdf_attachment_url = attachment_access_url(pdf_attachment)
    spirometry_result = getattr(encounter, "spirometry_result", None)
    stored_values = getattr(spirometry_result, "measured_values", None) or {}
    needs_reanalysis = stored_values.get("_analysis_version") != SPIROMETRY_ANALYSIS_VERSION
    spirometry_suggestion = build_stored_suggestion_context(spirometry_result)
    needs_auto_analysis = bool(
        pdf_attachment
        and pdf_attachment.file_kind == AttachmentKind.PDF_RESULTADO
        and (needs_reanalysis or not spirometry_suggestion)
    )
    if needs_auto_analysis:
        spirometry_suggestion = None
    review_queue = build_doctor_review_queue(encounter.encounter_date, encounter)
    next_review_encounter = review_queue["next_encounter"]
    inconsistency_flags = get_encounter_inconsistencies(encounter)
    file_status = get_result_file_status(encounter, pdf_attachment)
    review_vitals = build_review_vitals_context(encounter)
    return render(
        request,
        "clinic/doctor_review_detail.html",
        {
            "encounter": encounter,
            "form": form,
            "current_result": current_result,
            "can_edit_bronchodilator": can_edit_bronchodilator,
            "bronchodilator_positive": bool(
                getattr(getattr(encounter, "spirometry_result", None), "bronchodilator_positive", False)
            ),
            "pdf_attachment": pdf_attachment,
            "file_status": file_status,
            "pdf_attachment_url": pdf_attachment_url,
            "needs_auto_analysis": needs_auto_analysis,
            "result_attachment_is_image": bool(pdf_attachment and is_result_image_attachment(pdf_attachment)),
            "result_code_suggestions": RESULT_CODE_SUGGESTIONS,
            "patient_profile_available": looks_like_profile_data(encounter.patient),
            "spirometry_suggestion": spirometry_suggestion,
            "inconsistency_flags": inconsistency_flags,
            "review_vitals": review_vitals,
            "review_queue": review_queue,
            "previous_review_encounter": review_queue["previous_encounter"],
            "next_review_encounter": next_review_encounter,
            "telegram_configured": telegram_is_configured(),
            "telegram_has_recipients": has_active_doctor_links(),
        },
    )


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
@never_cache
def doctor_review_queue_state(request, pk):
    encounter = get_object_or_404(
        Encounter.objects.select_related("spirometry_result"),
        pk=pk,
    )
    queue_info = build_doctor_review_queue(encounter.encounter_date, encounter)
    previous_encounter = queue_info["previous_encounter"]
    next_encounter = queue_info["next_encounter"]
    previous_label = ""
    next_label = ""
    if previous_encounter:
        previous_label = previous_encounter.patient.full_name
        if previous_encounter.encounter_time:
            previous_label = f"{previous_encounter.encounter_time.strftime('%H:%M')} - {previous_label}"
    if next_encounter:
        next_label = next_encounter.patient.full_name
        if next_encounter.encounter_time:
            next_label = f"{next_encounter.encounter_time.strftime('%H:%M')} - {next_label}"
    return JsonResponse(
        {
            "ok": True,
            "pending_total": queue_info["pending_total"],
            "current_is_pending": queue_info["current_is_pending"],
            "remaining_after_current": queue_info["remaining_after_current"],
            "current_index": queue_info["current_index"] + 1 if queue_info["current_index"] is not None else None,
            "previous_encounter_id": previous_encounter.pk if previous_encounter else None,
            "previous_encounter_name": previous_encounter.patient.full_name if previous_encounter else "",
            "previous_encounter_label": previous_label,
            "previous_encounter_url": reverse("clinic:doctor_review_detail", args=[previous_encounter.pk]) if previous_encounter else "",
            "next_encounter_id": next_encounter.pk if next_encounter else None,
            "next_encounter_name": next_encounter.patient.full_name if next_encounter else "",
            "next_encounter_label": next_label,
            "next_encounter_url": reverse("clinic:doctor_review_detail", args=[next_encounter.pk]) if next_encounter else "",
            "queue_date_label": encounter.encounter_date.strftime("%d/%m/%Y"),
            "pending_ids": [item.pk for item in queue_info["pending_encounters"]],
            "current_result_code": get_result_code_from_encounter(encounter),
        }
    )
