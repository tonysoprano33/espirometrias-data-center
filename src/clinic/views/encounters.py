from .common import (
    Encounter,
    EncounterEventType,
    EncounterStatus,
    JsonResponse,
    attachment_access_url,
    build_reports_for_encounter,
    datetime_time,
    get_encounter_inconsistencies,
    get_object_or_404,
    get_print_readiness,
    get_report_readiness,
    get_row_state_payload,
    get_work_mode,
    is_ajax_request,
    login_required,
    messages,
    permission_required,
    record_encounter_event,
    redirect,
    render,
    require_POST,
    require_any_clinic_permission,
    save_generated_report_artifacts,
    sync_attendance_status,
    timezone,
    unique_encounters_by_patient_day,
    url_has_allowed_host_and_scheme,
)

from .statistics import build_print_context_for_encounter

@login_required
def encounter_detail(request, pk):
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    encounter = get_object_or_404(
        Encounter.objects.select_related(
            "patient",
            "referring_physician",
            "vital_signs",
            "walk_test",
            "spirometry_result",
        ).prefetch_related("attachments", "generated_reports__attachment", "events__actor"),
        pk=pk,
    )
    for attachment in encounter.attachments.all():
        attachment.safe_url = attachment_access_url(attachment)
    for report in encounter.generated_reports.all():
        report.attachment_url = attachment_access_url(report.attachment)
    can_generate_report, report_block_reason = get_report_readiness(encounter, ignore_attendance=True)
    can_print_result, print_block_reason = get_print_readiness(encounter, ignore_attendance=True)
    return render(
        request,
        "clinic/encounter_detail.html",
        {
            "encounter": encounter,
            "inconsistency_flags": get_encounter_inconsistencies(encounter),
            "can_generate_report": can_generate_report,
            "report_block_reason": report_block_reason,
            "can_print_result": can_print_result,
            "print_block_reason": print_block_reason,
        },
    )


@login_required
@permission_required("clinic.manage_agenda", raise_exception=True)
@require_POST
def encounter_technician_notes(request, pk):
    encounter = get_object_or_404(Encounter, pk=pk)
    if get_work_mode(request) != "espirometrista":
        messages.error(request, "Las notas para el medico solo se modifican en modo Espirometrista.")
        return redirect("clinic:doctor_review_detail", pk=encounter.pk)
    notes = str(request.POST.get("technician_notes", "") or "").strip()
    medical_control_today = request.POST.get("medical_control_today") == "on"
    if len(notes) > 280:
        messages.error(request, "La nota breve puede tener hasta 280 caracteres.")
        return redirect("clinic:doctor_review_detail", pk=encounter.pk)

    encounter.technician_notes = notes
    encounter.medical_control_today = medical_control_today
    encounter.updated_by = request.user
    encounter.save(update_fields=["technician_notes", "medical_control_today", "updated_by", "updated_at"])
    record_encounter_event(
        encounter,
        EncounterEventType.UPDATED,
        "Nota o aviso del espirometrista actualizado",
        actor=request.user,
        details=(
            "Se actualizo la nota visible para la revision medica. "
            f"Control medico hoy: {'si' if medical_control_today else 'no'}."
        ),
    )
    messages.success(request, "Nota para el medico guardada.")
    return redirect("clinic:doctor_review_detail", pk=encounter.pk)


@login_required
def encounter_print_view(request, pk):
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    encounter = get_object_or_404(
        Encounter.objects.select_related(
            "patient",
            "referring_physician",
            "vital_signs",
            "walk_test",
            "spirometry_result",
        ).prefetch_related("attachments"),
        pk=pk,
    )
    can_print, block_reason = get_print_readiness(encounter, ignore_attendance=True)
    if not can_print:
        messages.error(request, f"No se puede imprimir esta atencion. {block_reason}.")
        return redirect("clinic:encounter_detail", pk=encounter.pk)
    context = build_print_context_for_encounter(encounter)
    return render(request, "clinic/encounter_print.html", context)


@login_required
def daily_print_view(request):
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    today = timezone.localdate()
    encounters = (
        Encounter.objects.select_related(
            "patient",
            "referring_physician",
            "vital_signs",
            "walk_test",
            "spirometry_result",
        )
        .prefetch_related("attachments")
        .filter(encounter_date=today)
        .order_by("encounter_time", "created_at")
    )
    encounters = unique_encounters_by_patient_day(encounters)
    encounters = sorted(
        encounters,
        key=lambda encounter: (
            encounter.encounter_time or datetime_time(23, 59),
            encounter.created_at,
            encounter.pk,
        ),
    )

    printable = []
    blocked = []
    for encounter in encounters:
        can_print, reason = get_print_readiness(encounter)
        if can_print:
            try:
                printable.append(build_print_context_for_encounter(encounter))
            except Exception as error:
                blocked.append({"encounter": encounter, "reason": f"No se pudo preparar: {error}"})
        else:
            blocked.append({"encounter": encounter, "reason": reason})

    context = {
        "today": today,
        "printable_packets": printable,
        "blocked_encounters": blocked,
    }
    return render(request, "clinic/daily_print.html", context)


@login_required
def encounter_generate_report(request, pk):
    encounter = get_object_or_404(
        Encounter.objects.select_related(
            "patient",
            "referring_physician",
            "vital_signs",
            "walk_test",
            "spirometry_result",
        ),
        pk=pk,
    )
    if request.method != "POST":
        return redirect("clinic:encounter_detail", pk=encounter.pk)

    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")

    can_generate_report, report_block_reason = get_report_readiness(encounter, ignore_attendance=True)
    inconsistency_flags = get_encounter_inconsistencies(encounter)
    confirm_inconsistencies = request.POST.get("confirm_inconsistencies") == "1"
    if not can_generate_report:
        if is_ajax_request(request):
            payload = {"ok": False, "message": f"No se puede generar el informe. {report_block_reason}."}
            payload.update(get_row_state_payload(encounter))
            return JsonResponse(payload, status=400)
        messages.error(request, f"No se puede generar el informe. {report_block_reason}.")
        next_url = request.POST.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect("clinic:encounter_detail", pk=encounter.pk)

    if inconsistency_flags and not confirm_inconsistencies:
        warning_message = "Hay inconsistencias para revisar antes de generar: " + " | ".join(inconsistency_flags)
        if is_ajax_request(request):
            payload = {
                "ok": False,
                "requires_confirmation": True,
                "message": warning_message,
            }
            payload.update(get_row_state_payload(encounter))
            return JsonResponse(payload, status=409)
        messages.warning(request, warning_message)
        return redirect("clinic:encounter_detail", pk=encounter.pk)

    try:
        artifacts = build_reports_for_encounter(encounter)
        generated_count = save_generated_report_artifacts(encounter, artifacts, request.user)
    except Exception as error:
        if is_ajax_request(request):
            payload = {"ok": False, "message": f"No se pudo generar el informe: {error}"}
            payload.update(get_row_state_payload(encounter))
            return JsonResponse(payload, status=500)
        messages.error(request, f"No se pudo generar el informe: {error}")
        return redirect("clinic:encounter_detail", pk=encounter.pk)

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
            details="Se marco como atendido despues de generar el informe correctamente.",
        )

    encounter.status = EncounterStatus.INFORME_GENERADO
    encounter.updated_by = request.user
    encounter.save(update_fields=["status", "updated_by", "updated_at"])
    record_encounter_event(
        encounter,
        EncounterEventType.REPORT,
        "Informe generado",
        actor=request.user,
        details=f"Se generaron {generated_count} archivo(s) de informe.",
        metadata={"generated_count": generated_count},
    )

    messages.success(request, f"Se generaron {generated_count} informe(s) correctamente.")
    if is_ajax_request(request):
        encounter.refresh_from_db()
        payload = {"ok": True, "message": f"Se generaron {generated_count} informe(s) correctamente."}
        payload.update(get_row_state_payload(encounter))
        return JsonResponse(payload)
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    return redirect("clinic:encounter_detail", pk=encounter.pk)
