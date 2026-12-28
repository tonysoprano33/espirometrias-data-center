from .common import (
    Attachment,
    AttachmentKind,
    Count,
    CoverageType,
    Encounter,
    EncounterEvent,
    EncounterEventType,
    EncounterStatus,
    GeneratedReport,
    JsonResponse,
    Max,
    Paginator,
    Patient,
    PatientDocumentUploadForm,
    PatientForm,
    PermissionDenied,
    Q,
    QuickEncounterForm,
    RESULT_CODE_SUGGESTIONS,
    ReferringPhysician,
    StudyType,
    attachment_access_url,
    build_report_artifacts_for_scope,
    build_stored_suggestion_context,
    build_walk_test_assessment,
    datetime,
    formatear_dni,
    get_attendance_label,
    get_encounter_inconsistencies,
    get_latest_report_info,
    get_latest_result_attachment,
    get_object_or_404,
    get_print_readiness,
    get_recycle_bin_retention_days,
    get_report_readiness,
    get_result_code_from_encounter,
    get_result_file_status,
    get_result_label_from_encounter,
    login_required,
    messages,
    mimetypes,
    normalize_document_number,
    normalize_for_match,
    parse_result_code,
    permission_required,
    purge_expired_recycle_bin,
    record_encounter_event,
    redirect,
    render,
    require_POST,
    require_any_clinic_permission,
    restore_deleted_encounter,
    restore_deleted_patient,
    reverse,
    save_generated_report_artifacts,
    settings,
    soft_delete_encounter,
    soft_delete_patient,
    sync_attendance_status,
    timezone,
    url_has_allowed_host_and_scheme,
)

from .drapp import find_possible_patient_duplicates
from .statistics import (
    build_inconsistency_message,
    build_longitudinal_comparison,
    describe_progression,
)
from .agenda import get_agenda_api_payload, save_quick_encounter
from ..telegram_bot import auto_send_result_to_telegram

@login_required
def patient_list(request):
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    purge_expired_recycle_bin()
    query = request.GET.get("q", "").strip()
    date_filter = (request.GET.get("date") or "").strip()
    coverage_filter = (request.GET.get("coverage") or "").strip()
    diagnosis_filter = (request.GET.get("diagnosis") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    physician_filter = (request.GET.get("physician") or "").strip()
    patients = Patient.objects.annotate(
        encounter_count=Count(
            "encounters",
            filter=Q(encounters__deleted_at__isnull=True),
            distinct=True,
        ),
        last_encounter_date=Max(
            "encounters__encounter_date",
            filter=Q(encounters__deleted_at__isnull=True),
        ),
    )
    if query:
        normalized_document = normalize_document_number(query)
        identity_match = (
            Q(full_name__icontains=query)
            | Q(dni__icontains=query)
            | Q(patient_code__icontains=query)
        )
        if normalized_document and normalized_document != query:
            identity_match |= Q(dni__icontains=normalized_document) | Q(patient_code__icontains=normalized_document)

        encounter_match = (
            Q(encounters__coverage_name__icontains=query)
            | Q(encounters__coverage_type__icontains=query)
            | Q(encounters__spirometry_result__respiratory_pattern__icontains=query)
            | Q(encounters__spirometry_result__obstruction_grade__icontains=query)
            | Q(encounters__spirometry_result__restriction_grade__icontains=query)
        )
        parsed_result = parse_result_code(query)
        if parsed_result:
            result_match = Q(encounters__spirometry_result__respiratory_pattern=parsed_result["pattern"])
            if parsed_result["obstruction_grade"]:
                result_match &= Q(
                    encounters__spirometry_result__obstruction_grade=parsed_result["obstruction_grade"]
                )
            if parsed_result["restriction_grade"]:
                result_match &= Q(
                    encounters__spirometry_result__restriction_grade=parsed_result["restriction_grade"]
                )
            encounter_match |= result_match

        parsed_search_date = None
        for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                parsed_search_date = datetime.strptime(query, date_format).date()
                break
            except ValueError:
                continue
        if parsed_search_date:
            encounter_match |= Q(encounters__encounter_date=parsed_search_date)

        encounter_match &= Q(encounters__deleted_at__isnull=True)
        historical_import_match = Q(
            events__event_type=EncounterEventType.IMPORT,
            events__encounter__deleted_at__isnull=True,
            events__metadata__coverage_raw__icontains=query,
        )
        patients = patients.filter(identity_match | encounter_match | historical_import_match)
    if date_filter:
        try:
            parsed_date = datetime.strptime(date_filter, "%Y-%m-%d").date()
            patients = patients.filter(
                encounters__encounter_date=parsed_date,
                encounters__deleted_at__isnull=True,
            )
        except ValueError:
            pass
    if coverage_filter:
        patients = patients.filter(
            encounters__coverage_type=coverage_filter,
            encounters__deleted_at__isnull=True,
        )
    if status_filter:
        patients = patients.filter(
            encounters__status=status_filter,
            encounters__deleted_at__isnull=True,
        )
    if physician_filter:
        patients = patients.filter(
            encounters__referring_physician_id=physician_filter,
            encounters__deleted_at__isnull=True,
        )
    if diagnosis_filter:
        parsed = parse_result_code(diagnosis_filter)
        if parsed:
            pattern = parsed["pattern"]
            patients = patients.filter(
                encounters__deleted_at__isnull=True,
                encounters__spirometry_result__respiratory_pattern=pattern,
            )
            if parsed["obstruction_grade"]:
                patients = patients.filter(
                    encounters__deleted_at__isnull=True,
                    encounters__spirometry_result__obstruction_grade=parsed["obstruction_grade"],
                )
            if parsed["restriction_grade"]:
                patients = patients.filter(
                    encounters__deleted_at__isnull=True,
                    encounters__spirometry_result__restriction_grade=parsed["restriction_grade"],
                )
        else:
            normalized = normalize_for_match(diagnosis_filter)
            if normalized:
                patients = patients.filter(
                    Q(encounters__deleted_at__isnull=True)
                    & (
                        Q(encounters__spirometry_result__respiratory_pattern__icontains=diagnosis_filter)
                        | Q(encounters__spirometry_result__obstruction_grade__icontains=diagnosis_filter)
                        | Q(encounters__spirometry_result__restriction_grade__icontains=diagnosis_filter)
                    )
                )
    patients = patients.distinct().order_by("full_name")
    paginator = Paginator(patients, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    pagination_params = request.GET.copy()
    pagination_params.pop("page", None)
    return render(
        request,
        "clinic/patient_list.html",
        {
            "patients": page_obj.object_list,
            "page_obj": page_obj,
            "patients_total": paginator.count,
            "pagination_query": pagination_params.urlencode(),
            "query": query,
            "filters": {
                "date": date_filter,
                "coverage": coverage_filter,
                "diagnosis": diagnosis_filter,
                "status": status_filter,
                "physician": physician_filter,
            },
            "coverage_choices": CoverageType.choices,
            "status_choices": EncounterStatus.choices,
            "physician_choices": ReferringPhysician.objects.filter(active=True).order_by("full_name"),
        },
    )


@login_required
def patient_search_api(request):
    """Read-only, paginated patient search for the incremental Next application."""
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    query = (request.GET.get("q") or "").strip()
    try:
        page_number = max(int(request.GET.get("page", "1")), 1)
    except (TypeError, ValueError):
        page_number = 1

    patients = Patient.objects.annotate(
        encounter_count=Count("encounters", filter=Q(encounters__deleted_at__isnull=True), distinct=True),
        last_encounter_date=Max("encounters__encounter_date", filter=Q(encounters__deleted_at__isnull=True)),
    )
    if query:
        normalized_document = normalize_document_number(query)
        identity_match = Q(full_name__icontains=query) | Q(dni__icontains=query) | Q(patient_code__icontains=query)
        if normalized_document and normalized_document != query:
            identity_match |= Q(dni__icontains=normalized_document) | Q(patient_code__icontains=normalized_document)

        encounter_match = (
            Q(encounters__coverage_name__icontains=query)
            | Q(encounters__coverage_type__icontains=query)
            | Q(encounters__spirometry_result__respiratory_pattern__icontains=query)
            | Q(encounters__spirometry_result__obstruction_grade__icontains=query)
            | Q(encounters__spirometry_result__restriction_grade__icontains=query)
        )
        parsed_result = parse_result_code(query)
        if parsed_result:
            result_match = Q(encounters__spirometry_result__respiratory_pattern=parsed_result["pattern"])
            if parsed_result["obstruction_grade"]:
                result_match &= Q(encounters__spirometry_result__obstruction_grade=parsed_result["obstruction_grade"])
            if parsed_result["restriction_grade"]:
                result_match &= Q(encounters__spirometry_result__restriction_grade=parsed_result["restriction_grade"])
            encounter_match |= result_match

        for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                encounter_match |= Q(encounters__encounter_date=datetime.strptime(query, date_format).date())
                break
            except ValueError:
                continue
        encounter_match &= Q(encounters__deleted_at__isnull=True)
        historical_import_match = Q(
            events__event_type=EncounterEventType.IMPORT,
            events__encounter__deleted_at__isnull=True,
            events__metadata__coverage_raw__icontains=query,
        )
        patients = patients.filter(identity_match | encounter_match | historical_import_match)

    page_obj = Paginator(patients.distinct().order_by("full_name"), 20).get_page(page_number)
    can_manage = request.user.has_perm("clinic.manage_agenda")
    return JsonResponse(
        {
            "ok": True,
            "query": query,
            "total": page_obj.paginator.count,
            "page": page_obj.number,
            "pages": page_obj.paginator.num_pages,
            "has_previous": page_obj.has_previous(),
            "has_next": page_obj.has_next(),
            "rows": [
                {
                    "patient_id": patient.pk,
                    "full_name": patient.full_name,
                    "dni": formatear_dni(patient.dni) if patient.dni else "-",
                    "phone": patient.phone or "-",
                    "patient_code": patient.patient_code or "-",
                    "encounter_count": patient.encounter_count,
                    "last_encounter_date": patient.last_encounter_date.strftime("%d/%m/%Y") if patient.last_encounter_date else "-",
                    "detail_url": reverse("clinic:patient_detail", args=[patient.pk]),
                    "edit_url": reverse("clinic:patient_edit", args=[patient.pk]),
                    "can_manage": can_manage,
                }
                for patient in page_obj.object_list
            ],
        }
    )


def get_recycle_bin_payload(request):
    """Serialize the recoverable clinical records without exposing file storage paths."""
    purge_expired_recycle_bin()
    now = timezone.now()
    deleted_patients = Patient.all_objects.filter(deleted_at__isnull=False).order_by("-deleted_at")
    deleted_encounters = (
        Encounter.all_objects.select_related("patient")
        .filter(deleted_at__isnull=False)
        .order_by("-deleted_at")
    )

    def days_remaining(deleted_at):
        if not deleted_at:
            return 0
        elapsed_days = max((now - deleted_at).days, 0)
        return max(get_recycle_bin_retention_days() - elapsed_days, 0)

    return {
        "ok": True,
        "retention_days": get_recycle_bin_retention_days(),
        "can_purge": request.user.has_perm("clinic.purge_clinical_data"),
        "patients": [
            {
                "patient_id": patient.pk,
                "name": patient.full_name,
                "dni": formatear_dni(patient.dni) if patient.dni else "Sin DNI",
                "deleted_at": timezone.localtime(patient.deleted_at).strftime("%d/%m/%Y %H:%M"),
                "days_remaining": days_remaining(patient.deleted_at),
                "encounter_count": Encounter.all_objects.filter(patient=patient, deleted_at__isnull=False).count(),
            }
            for patient in deleted_patients
        ],
        "encounters": [
            {
                "encounter_id": encounter.pk,
                "patient_name": encounter.patient.full_name,
                "patient_id": encounter.patient_id,
                "date": encounter.encounter_date.strftime("%d/%m/%Y"),
                "study_type": encounter.study_type,
                "deleted_at": timezone.localtime(encounter.deleted_at).strftime("%d/%m/%Y %H:%M"),
                "days_remaining": days_remaining(encounter.deleted_at),
                "patient_deleted": bool(encounter.patient.deleted_at),
            }
            for encounter in deleted_encounters
        ],
    }


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
def recycle_bin_api(request):
    """Read-only Next payload for the 30-day clinical recycle bin."""
    if request.method != "GET":
        return JsonResponse({"ok": False, "message": "Metodo no permitido."}, status=405)
    return JsonResponse(get_recycle_bin_payload(request))


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def recycle_bin_action_api(request):
    """Restore is safe by default; permanent deletion keeps its separate permission."""
    try:
        payload = get_agenda_api_payload(request)
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)

    action = str(payload.get("action", "") or "").strip()
    try:
        record_id = int(payload.get("id"))
    except (TypeError, ValueError):
        record_id = None

    if action not in {"restore_patient", "restore_encounter", "purge_patient", "purge_encounter"} or not record_id:
        return JsonResponse({"ok": False, "message": "Accion de papelera no valida."}, status=400)

    is_patient = action.endswith("patient")
    permanently_delete = action.startswith("purge")
    if permanently_delete and not request.user.has_perm("clinic.purge_clinical_data"):
        return JsonResponse({"ok": False, "message": "No tenes permiso para eliminar datos definitivamente."}, status=403)

    if is_patient:
        patient = get_object_or_404(Patient.all_objects, pk=record_id, deleted_at__isnull=False)
        patient_name = patient.full_name
        if permanently_delete:
            patient.delete()
            message = f"Se elimino definitivamente a {patient_name}."
        else:
            restore_deleted_patient(patient)
            message = f"Se restauro a {patient_name} con sus atenciones vinculadas."
    else:
        encounter = get_object_or_404(
            Encounter.all_objects.select_related("patient"),
            pk=record_id,
            deleted_at__isnull=False,
        )
        patient_name = encounter.patient.full_name
        if permanently_delete:
            encounter.delete()
            message = f"Se elimino definitivamente la atencion de {patient_name}."
        else:
            restore_deleted_encounter(encounter)
            message = f"Se restauro la atencion de {patient_name}."

    response = get_recycle_bin_payload(request)
    response["message"] = message
    return JsonResponse(response)


@login_required
def patient_detail_api(request, pk):
    """Read-only longitudinal patient history for the Next patient card."""
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    patient = get_object_or_404(Patient, pk=pk)
    encounters = list(
        patient.encounters.select_related("vital_signs", "walk_test", "spirometry_result", "referring_physician")
        .prefetch_related("attachments", "generated_reports__attachment")
        .order_by("encounter_date", "encounter_time", "created_at")
    )
    rows = []
    previous_encounter = None
    for encounter in encounters:
        progression = describe_progression(previous_encounter, encounter) if previous_encounter else {
            "label": "Base",
            "tone": "muted",
            "detail": "Primer estudio disponible para comparar.",
        }
        latest_attachment = get_latest_result_attachment(encounter)
        report_info = get_latest_report_info(encounter)
        vital = getattr(encounter, "vital_signs", None)
        rows.append(
            {
                "encounter_id": encounter.pk,
                "date": encounter.encounter_date.strftime("%d/%m/%Y"),
                "time": encounter.encounter_time.strftime("%H:%M") if encounter.encounter_time else "Sin hora",
                "study_type": encounter.study_type,
                "coverage": encounter.coverage_name or encounter.coverage_type,
                "result_code": get_result_code_from_encounter(encounter) or "-",
                "attendance": get_attendance_label(encounter),
                "progression": progression,
                "vitals": {
                    "so2_rest": getattr(vital, "so2_rest", None),
                    "fc_rest": getattr(vital, "fc_rest", None),
                    "so2_post": getattr(vital, "so2_post", None),
                    "fc_post": getattr(vital, "fc_post", None),
                },
                "file": {
                    "present": bool(latest_attachment),
                    "url": attachment_access_url(latest_attachment) if latest_attachment else "",
                    "name": latest_attachment.original_name if latest_attachment else "",
                    "status": get_result_file_status(encounter, latest_attachment)["label"],
                },
                "reports": {
                    "complete_url": report_info["complete_report_url"],
                    "mutual_url": report_info["mutual_report_url"],
                },
                "review_url": reverse("clinic:doctor_review_detail", args=[encounter.pk]),
                "print_url": reverse("clinic:encounter_print", args=[encounter.pk]) + "?auto=1",
                "can_print": get_print_readiness(encounter, ignore_attendance=True)[0],
                "can_generate_report": get_report_readiness(encounter, ignore_attendance=True)[0],
            }
        )
        previous_encounter = encounter

    rows.reverse()
    return JsonResponse(
        {
            "ok": True,
            "patient": {
                "id": patient.pk,
                "name": patient.full_name,
                "dni": formatear_dni(patient.dni) if patient.dni else "-",
                "phone": patient.phone or "-",
                "birth_date": patient.birth_date.strftime("%d/%m/%Y") if patient.birth_date else "-",
                "gender": patient.gender or "-",
                "bmi": patient.bmi if patient.bmi is not None else "-",
            },
            "encounters": rows,
            "can_manage": request.user.has_perm("clinic.manage_agenda"),
            "legacy_url": reverse("clinic:patient_detail", args=[patient.pk]),
        }
    )


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def patient_report_generate_api(request, pk, encounter_id):
    """Generate the existing validated documents from the Next patient history."""
    try:
        payload = get_agenda_api_payload(request)
    except ValueError as error:
        return JsonResponse({"ok": False, "message": str(error)}, status=400)
    scope = str(payload.get("scope", "complete") or "complete")
    if scope not in {"complete", "mutual"}:
        return JsonResponse({"ok": False, "message": "Tipo de informe no valido."}, status=400)

    patient = get_object_or_404(Patient, pk=pk)
    encounter = get_object_or_404(
        patient.encounters.select_related("patient", "referring_physician", "vital_signs", "walk_test", "spirometry_result"),
        pk=encounter_id,
    )
    can_generate, block_reason = get_report_readiness(encounter, ignore_attendance=True)
    if not can_generate:
        return JsonResponse({"ok": False, "message": f"No se puede generar el informe. {block_reason}."}, status=409)

    flags = get_encounter_inconsistencies(encounter)
    if flags and not bool(payload.get("confirm_inconsistencies")):
        return JsonResponse(
            {"ok": False, "message": "Revisa las advertencias antes de generar.", "flags": flags, "requires_confirmation": True},
            status=409,
        )
    try:
        artifacts = build_report_artifacts_for_scope(encounter, scope)
        if not artifacts:
            return JsonResponse({"ok": False, "message": "No hay informe de mutual disponible para esta atencion."}, status=409)
        generated_count = save_generated_report_artifacts(encounter, artifacts, request.user)
    except Exception as error:
        return JsonResponse({"ok": False, "message": f"No se pudo generar el informe: {error}"}, status=500)

    if not encounter.attended:
        encounter.attended = True
        encounter.no_show = False
        sync_attendance_status(encounter)
    encounter.status = EncounterStatus.INFORME_GENERADO
    encounter.updated_by = request.user
    encounter.save(update_fields=["attended", "no_show", "status", "updated_by", "updated_at"])
    record_encounter_event(
        encounter,
        EncounterEventType.REPORT,
        "Informe mutual generado" if scope == "mutual" else "Informe completo generado",
        actor=request.user,
        details=f"Se generaron {generated_count} archivo(s) desde la ficha Next.",
        metadata={"generated_count": generated_count, "scope": scope},
    )
    return JsonResponse({"ok": True, "message": "Informe generado correctamente.", "generated_count": generated_count})


@login_required
def patient_detail(request, pk):
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    purge_expired_recycle_bin()
    if request.method == "POST":
        require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    patient = get_object_or_404(Patient, pk=pk)
    document_form = PatientDocumentUploadForm(request.POST or None, request.FILES or None, patient=patient)

    if request.method == "POST" and request.POST.get("action") == "generate_patient_report":
        scope = request.POST.get("report_scope", "complete")
        encounter_id = request.POST.get("encounter_id")
        encounter = get_object_or_404(
            patient.encounters.select_related(
                "patient",
                "referring_physician",
                "vital_signs",
                "walk_test",
                "spirometry_result",
            ),
            pk=encounter_id,
        )
        if scope not in {"complete", "mutual"}:
            messages.error(request, "Tipo de informe no valido.")
            return redirect("clinic:patient_detail", pk=patient.pk)

        can_generate_report, report_block_reason = get_report_readiness(encounter, ignore_attendance=True)
        if not can_generate_report:
            messages.error(request, f"No se puede generar el informe. {report_block_reason}.")
            return redirect("clinic:patient_detail", pk=patient.pk)

        inconsistency_flags = get_encounter_inconsistencies(encounter)
        if inconsistency_flags and request.POST.get("confirm_inconsistencies") != "1":
            messages.warning(
                request,
                "Revisa estas inconsistencias antes de generar: " + " | ".join(inconsistency_flags),
            )
            return redirect("clinic:patient_detail", pk=patient.pk)

        try:
            artifacts = build_report_artifacts_for_scope(encounter, scope)
        except Exception as error:
            messages.error(request, f"No se pudo generar el informe: {error}")
            return redirect("clinic:patient_detail", pk=patient.pk)

        if not artifacts:
            messages.error(request, "No hay informe de mutual para esta atencion. Revisar cobertura y datos de caminata.")
            return redirect("clinic:patient_detail", pk=patient.pk)

        try:
            generated_count = save_generated_report_artifacts(encounter, artifacts, request.user)
        except Exception as error:
            messages.error(request, f"No se pudo guardar el informe: {error}")
            return redirect("clinic:patient_detail", pk=patient.pk)

        if not encounter.attended:
            encounter.attended = True
            encounter.no_show = False
            sync_attendance_status(encounter)
            encounter.updated_by = request.user
            encounter.save(update_fields=["attended", "no_show", "status", "updated_by", "updated_at"])
            record_encounter_event(
                encounter,
                EncounterEventType.ATTENDANCE,
                "Asistencia actualizada automaticamente",
                actor=request.user,
                details="Se marco como atendido despues de guardar el informe desde historia clinica.",
            )

        encounter.status = EncounterStatus.INFORME_GENERADO
        encounter.updated_by = request.user
        encounter.save(update_fields=["status", "updated_by", "updated_at"])
        report_label = "Informe mutual" if scope == "mutual" else "Informe completo"
        record_encounter_event(
            encounter,
            EncounterEventType.REPORT,
            f"{report_label} generado",
            actor=request.user,
            details=f"Se generaron {generated_count} archivo(s) desde historia clinica.",
            metadata={"generated_count": generated_count, "scope": scope},
        )
        messages.success(request, f"{report_label} generado correctamente.")
        return redirect("clinic:patient_detail", pk=patient.pk)

    if request.method == "POST" and request.POST.get("action") == "delete_encounter":
        encounter_id = request.POST.get("encounter_id")
        encounter = get_object_or_404(
            patient.encounters.select_related("patient").prefetch_related("attachments", "generated_reports"),
            pk=encounter_id,
        )
        patient_name = encounter.patient.full_name
        soft_delete_encounter(
            encounter,
            actor=request.user,
            reason=f"Se elimino la atencion desde historia clinica para {patient_name}.",
        )
        messages.success(request, f"Se envio a papelera la atencion de {patient_name}.")
        return redirect("clinic:patient_detail", pk=patient.pk)

    if request.method == "POST" and request.POST.get("action") == "upload_patient_document":
        if document_form.is_valid():
            encounter = document_form.cleaned_data["encounter"]
            uploaded = document_form.cleaned_data["file"]
            file_kind = document_form.cleaned_data["file_kind"]
            guessed_mime = str(getattr(uploaded, "content_type", "") or mimetypes.guess_type(uploaded.name)[0] or "")
            attachment = Attachment(
                encounter=encounter,
                file_kind=file_kind,
                original_name=str(getattr(uploaded, "name", "") or "archivo"),
                mime_type=guessed_mime,
                uploaded_by=request.user,
            )
            attachment.file.save(attachment.original_name, uploaded, save=True)
            record_encounter_event(
                encounter,
                EncounterEventType.DOCUMENT,
                "Documento agregado desde historia clinica",
                actor=request.user,
                details=f"Archivo: {attachment.original_name} | Tipo: {attachment.get_file_kind_display()}",
            )
            if file_kind in (AttachmentKind.PDF_RESULTADO, AttachmentKind.FOTO_RESULTADO):
                auto_send_result_to_telegram(encounter, actor=request.user)
            messages.success(request, "Documento agregado al paciente correctamente.")
            return redirect("clinic:patient_detail", pk=patient.pk)

    encounters = list(
        patient.encounters.select_related("vital_signs", "walk_test", "spirometry_result", "referring_physician")
        .prefetch_related("attachments", "generated_reports__attachment", "events")
        .order_by("-encounter_date", "-encounter_time", "-created_at")
    )
    ordered_for_progression = list(reversed(encounters))
    previous_encounter = None
    progression_map = {}
    for encounter in ordered_for_progression:
        progression_map[encounter.pk] = describe_progression(previous_encounter, encounter) if previous_encounter else {
            "label": "Base",
            "tone": "muted",
            "detail": "Primer estudio disponible para comparar.",
        }
        previous_encounter = encounter
    for encounter in encounters:
        encounter.result_code = get_result_code_from_encounter(encounter)
        encounter.result_label = get_result_label_from_encounter(encounter)
        encounter.attendance_label = get_attendance_label(encounter)
        encounter.pdf_attachment = get_latest_result_attachment(encounter)
        encounter.pdf_attachment_url = attachment_access_url(encounter.pdf_attachment)
        encounter.progression = progression_map.get(encounter.pk, {"label": "Sin base", "tone": "muted", "detail": ""})
        encounter.suggestion = build_stored_suggestion_context(getattr(encounter, "spirometry_result", None))
        encounter.can_print_result, encounter.print_block_reason = get_print_readiness(encounter, ignore_attendance=True)
        encounter.walk_assessment = build_walk_test_assessment(
            getattr(getattr(encounter, "vital_signs", None), "so2_rest", None),
            getattr(getattr(encounter, "vital_signs", None), "so2_post", None),
            completed=bool(getattr(getattr(encounter, "walk_test", None), "completed", True)),
            stopped=bool(getattr(getattr(encounter, "walk_test", None), "stopped", False)),
            symptoms=bool(getattr(getattr(encounter, "walk_test", None), "symptoms", False)),
        ) if encounter.study_type == StudyType.CICLOMETRIA else None
        latest_report_info = get_latest_report_info(encounter)
        encounter.latest_report_url = latest_report_info["latest_report_url"]
        encounter.latest_report_name = latest_report_info["latest_report_name"]
        encounter.complete_report_url = latest_report_info["complete_report_url"]
        encounter.complete_report_name = latest_report_info["complete_report_name"]
        encounter.mutual_report_url = latest_report_info["mutual_report_url"]
        encounter.mutual_report_name = latest_report_info["mutual_report_name"]
        encounter.detail_url = latest_report_info["detail_url"]
        encounter.can_generate_report, encounter.report_block_reason = get_report_readiness(
            encounter,
            ignore_attendance=True,
        )
        encounter.can_print_result, encounter.print_block_reason = get_print_readiness(
            encounter,
            ignore_attendance=True,
        )
        encounter.inconsistency_message = build_inconsistency_message(encounter)
        encounter.timeline_preview = list(encounter.events.all()[:3])

    patient_documents = list(
        Attachment.objects.filter(encounter__patient=patient)
        .select_related("encounter", "uploaded_by")
        .order_by("-created_at")
    )
    for attachment in patient_documents:
        attachment.safe_url = attachment_access_url(attachment)
    patient_events = (
        EncounterEvent.objects.filter(patient=patient)
        .select_related("actor", "encounter")
        .order_by("-created_at")[:25]
    )
    operational_summary = {
        "total_documents": len(patient_documents),
        "reports_generated": GeneratedReport.objects.filter(encounter__patient=patient).count(),
        "pending_encounters": patient.encounters.filter(status=EncounterStatus.PENDIENTE).count(),
        "reviewed_encounters": patient.encounters.filter(status=EncounterStatus.REVISADA).count(),
    }
    latest_comparison = progression_map.get(encounters[0].pk) if encounters else None
    longitudinal_comparison = build_longitudinal_comparison(encounters)

    profile_items = [
        ("DNI", patient.dni or "-"),
        ("Codigo paciente", patient.patient_code or "-"),
        ("Telefono", patient.phone or "-"),
        ("Fecha nacimiento", patient.birth_date.strftime("%d/%m/%Y") if patient.birth_date else "-"),
        ("Edad", patient.age_reported if patient.age_reported is not None else "-"),
        ("Genero", patient.gender or "-"),
        ("Altura", f"{patient.height_cm} cm" if patient.height_cm else "-"),
        ("Peso", f"{patient.weight_kg} kg" if patient.weight_kg else "-"),
        ("BMI", patient.bmi if patient.bmi is not None else "-"),
        ("Fuma", patient.smoking_status or "-"),
        ("Paquete anio", patient.pack_years if patient.pack_years is not None else "-"),
    ]
    return render(
        request,
        "clinic/patient_detail.html",
        {
            "patient": patient,
            "encounters": encounters,
            "profile_items": profile_items,
            "patient_documents": patient_documents,
            "patient_events": patient_events,
            "operational_summary": operational_summary,
            "latest_comparison": latest_comparison,
            "longitudinal_comparison": longitudinal_comparison,
            "document_form": document_form,
        },
    )


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
def patient_create(request):
    possible_duplicates = []
    if request.method == "POST":
        form = PatientForm(request.POST, confirm_duplicate_dni=True)
        if form.is_valid():
            possible_duplicates = find_possible_patient_duplicates(
                form.cleaned_data["full_name"],
                form.cleaned_data.get("dni", ""),
                phone=form.cleaned_data.get("phone", ""),
            )
            duplicate_action = request.POST.get("duplicate_action", "")
            if possible_duplicates and not duplicate_action:
                messages.warning(request, "Encontramos una historia que podria coincidir. Confirma antes de crear un paciente nuevo.")
            elif duplicate_action.startswith("open_existing:"):
                try:
                    selected_patient_id = int(duplicate_action.rsplit(":", 1)[1])
                except (TypeError, ValueError):
                    selected_patient_id = None
                selected_match = next(
                    (candidate for candidate in possible_duplicates if candidate["patient"].pk == selected_patient_id),
                    None,
                )
                if selected_match is None:
                    form.add_error("full_name", "La historia elegida ya no coincide con los datos ingresados.")
                else:
                    patient = selected_match["patient"]
                    if patient.deleted_at:
                        patient.restore(restore_batch=False)
                    messages.info(request, f"Se abrio la historia existente de {patient.full_name}.")
                    return redirect("clinic:patient_detail", pk=patient.pk)
            elif duplicate_action == "create_new":
                if any(candidate["same_dni"] for candidate in possible_duplicates):
                    form.add_error("dni", "Ese DNI ya pertenece a una historia existente. No se puede duplicar.")
                elif any(candidate["same_name"] for candidate in possible_duplicates) and not form.cleaned_data.get("dni"):
                    form.add_error("dni", "Para crear un paciente nuevo con el mismo nombre, completa un DNI distinto.")
                else:
                    patient = form.save()
                    messages.success(request, "Paciente creado correctamente.")
                    return redirect("clinic:patient_detail", pk=patient.pk)
            elif not possible_duplicates:
                patient = form.save()
                messages.success(request, "Paciente creado correctamente.")
                return redirect("clinic:patient_detail", pk=patient.pk)
    else:
        form = PatientForm()
    return render(
        request,
        "clinic/patient_form.html",
        {
            "form": form,
            "form_title": "Nuevo paciente",
            "form_pill": "Alta de paciente",
            "submit_label": "Guardar paciente",
            "possible_duplicates": possible_duplicates,
        },
    )


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
def patient_edit(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    if request.method == "POST":
        form = PatientForm(request.POST, instance=patient)
        if form.is_valid():
            form.save()
            messages.success(request, "Paciente actualizado correctamente.")
            return redirect("clinic:patient_detail", pk=patient.pk)
    else:
        form = PatientForm(instance=patient)

    return render(
        request,
        "clinic/patient_form.html",
        {
            "form": form,
            "patient": patient,
            "form_title": "Editar paciente",
            "form_pill": "Correccion de datos",
            "submit_label": "Guardar cambios",
        },
    )


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
def patient_delete(request, pk):
    patient = get_object_or_404(Patient, pk=pk)

    if request.method == "POST":
        patient_name = patient.full_name
        soft_delete_patient(patient, actor=request.user, reason=f"Se envio a papelera el paciente {patient_name}.")
        messages.success(request, f"Se envio a papelera {patient_name}.")
        return redirect("clinic:patient_list")

    return render(request, "clinic/patient_confirm_delete.html", {"patient": patient})


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
def recycle_bin_view(request):
    purge_expired_recycle_bin()

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        patient_id = request.POST.get("patient_id")
        encounter_id = request.POST.get("encounter_id")

        if action == "restore_patient" and patient_id:
            patient = get_object_or_404(Patient.all_objects, pk=patient_id, deleted_at__isnull=False)
            restore_deleted_patient(patient)
            messages.success(request, f"Se restauró {patient.full_name}.")
        elif action == "restore_encounter" and encounter_id:
            encounter = get_object_or_404(
                Encounter.all_objects.select_related("patient"),
                pk=encounter_id,
                deleted_at__isnull=False,
            )
            restore_deleted_encounter(encounter)
            messages.success(request, f"Se restauró la atención de {encounter.patient.full_name}.")
        elif action == "purge_patient" and patient_id:
            if not request.user.has_perm("clinic.purge_clinical_data"):
                raise PermissionDenied("No tenes permiso para eliminar datos clinicos definitivamente.")
            patient = get_object_or_404(Patient.all_objects, pk=patient_id, deleted_at__isnull=False)
            patient_name = patient.full_name
            patient.delete()
            messages.success(request, f"Se eliminó definitivamente a {patient_name}.")
        elif action == "purge_encounter" and encounter_id:
            if not request.user.has_perm("clinic.purge_clinical_data"):
                raise PermissionDenied("No tenes permiso para eliminar datos clinicos definitivamente.")
            encounter = get_object_or_404(
                Encounter.all_objects.select_related("patient"),
                pk=encounter_id,
                deleted_at__isnull=False,
            )
            patient_name = encounter.patient.full_name
            encounter.delete()
            messages.success(request, f"Se eliminó definitivamente la atención de {patient_name}.")
        elif action == "empty_trash":
            if not request.user.has_perm("clinic.purge_clinical_data"):
                raise PermissionDenied("No tenes permiso para vaciar la papelera.")
            Encounter.all_objects.filter(deleted_at__isnull=False).delete()
            Patient.all_objects.filter(deleted_at__isnull=False).delete()
            messages.success(request, "Se vació la papelera.")
        else:
            messages.error(request, "No entendí la acción de papelera.")
        return redirect("clinic:recycle_bin")

    deleted_patients = Patient.all_objects.filter(deleted_at__isnull=False).order_by("-deleted_at")
    deleted_encounters = Encounter.all_objects.select_related("patient").filter(deleted_at__isnull=False).order_by("-deleted_at")

    return render(
        request,
        "clinic/recycle_bin.html",
        {
            "deleted_patients": deleted_patients,
            "deleted_encounters": deleted_encounters,
            "deleted_patients_count": deleted_patients.count(),
            "deleted_encounters_count": deleted_encounters.count(),
            "trash_is_empty": not deleted_patients.exists() and not deleted_encounters.exists(),
            "retention_days": get_recycle_bin_retention_days(),
            "auto_purge_enabled": bool(getattr(settings, "AUTO_PURGE_RECYCLE_BIN", False)),
        },
    )


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
def encounter_create(request):
    if request.method == "POST":
        form = QuickEncounterForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                encounter = save_quick_encounter(form, request.user)
            except ValueError as error:
                form.add_error("patient_dni", str(error))
            else:
                messages.success(request, "Atencion creada correctamente.")
                return redirect("clinic:encounter_detail", pk=encounter.pk)
    else:
        form = QuickEncounterForm(
            initial={
                "encounter_date": timezone.localdate(),
                "study_type": "Ciclometria",
                "coverage_type": "Particular",
                "distance_meters": 200,
                "completed": True,
                "stopped": False,
                "symptoms": False,
                "borg_final": 1,
                "medical_control_today": False,
                "attended": False,
                "no_show": True,
            }
        )

    return render(
        request,
        "clinic/encounter_form.html",
        {"form": form, "result_code_suggestions": RESULT_CODE_SUGGESTIONS},
    )


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
def encounter_edit(request, pk):
    encounter = get_object_or_404(
        Encounter.objects.select_related("patient", "vital_signs", "walk_test", "spirometry_result"),
        pk=pk,
    )
    patient = encounter.patient
    vital = getattr(encounter, "vital_signs", None)
    walk = getattr(encounter, "walk_test", None)
    spirometry = getattr(encounter, "spirometry_result", None)

    current_result = get_result_code_from_encounter(encounter)

    if request.method == "POST":
        form = QuickEncounterForm(
            request.POST,
            initial={
                "bronchodilator_positive": bool(getattr(spirometry, "bronchodilator_positive", False)),
                "bronchodilator_negative": bool(getattr(spirometry, "bronchodilator_negative", False)),
            },
        )
        if form.is_valid():
            try:
                save_quick_encounter(form, request.user, encounter=encounter)
            except ValueError as error:
                form.add_error("patient_dni", str(error))
            else:
                messages.success(request, "Atencion actualizada correctamente.")
                return_to = request.POST.get("return_to", "").strip()
                if return_to and url_has_allowed_host_and_scheme(return_to, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                    return redirect(return_to)
                return redirect("clinic:dashboard")
    else:
        form = QuickEncounterForm(
            initial={
                "patient_name": patient.full_name,
                "patient_dni": patient.dni or "",
                "encounter_time": encounter.encounter_time,
                "study_type": encounter.study_type,
                "coverage_type": encounter.coverage_type,
                "so2_rest": getattr(vital, "so2_rest", None),
                "fc_rest": getattr(vital, "fc_rest", None),
                "so2_post": getattr(vital, "so2_post", None),
                "fc_post": getattr(vital, "fc_post", None),
                "distance_meters": getattr(walk, "distance_meters", 200),
                "completed": getattr(walk, "completed", True),
                "stopped": getattr(walk, "stopped", False),
                "symptoms": getattr(walk, "symptoms", False),
                "borg_final": getattr(walk, "borg_final", 1),
                "respiratory_result": current_result,
                "bronchodilator_positive": bool(getattr(spirometry, "bronchodilator_positive", False)),
                "bronchodilator_negative": bool(getattr(spirometry, "bronchodilator_negative", False)),
                "dx_epoc": bool(getattr(spirometry, "dx_epoc", False)),
                "dx_asma_bronquial": bool(getattr(spirometry, "dx_asma_bronquial", False)),
                "medical_control_today": encounter.medical_control_today,
                "attended": encounter.attended,
                "no_show": encounter.no_show,
            }
        )

    return render(
        request,
        "clinic/encounter_form.html",
        {
            "form": form,
            "edit_mode": True,
            "encounter": encounter,
            "result_code_suggestions": RESULT_CODE_SUGGESTIONS,
            "return_to": request.GET.get("next", "").strip(),
        },
    )
