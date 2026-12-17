from .common import (
    CoverageType,
    Encounter,
    EncounterEventType,
    EncounterStatus,
    NamedTemporaryFile,
    Path,
    Patient,
    Q,
    SPANISH_MONTHS,
    StudyType,
    collapse_spaces,
    date,
    datetime,
    get_default_physician,
    get_ocr_engine,
    json,
    normalize_document_number,
    normalize_for_match,
    normalize_imported_name,
    normalize_patient_identity_name,
    re,
    record_encounter_event,
    signing,
    timezone,
    unicodedata,
)


DRAPP_OCR_LETTER_TRANSLATION = str.maketrans(
    {
        "0": "O",
        "1": "I",
        "2": "Z",
        "5": "S",
        "6": "G",
        "8": "B",
    }
)

DRAPP_OCR_DIGIT_TRANSLATION = str.maketrans(
    {
        "O": "0",
        "o": "0",
        "Q": "0",
        "I": "1",
        "i": "1",
        "L": "1",
        "l": "1",
        "|": "1",
        "S": "5",
        "s": "5",
        "B": "8",
        "b": "8",
        "Z": "2",
        "z": "2",
        "G": "6",
        "g": "6",
    }
)


def detect_drapp_practice_raw(raw_value: str) -> str:
    normalized = normalize_for_match(raw_value or "")
    if not normalized:
        return ""
    letters = normalized.translate(DRAPP_OCR_LETTER_TRANSLATION)
    ciclo_like = (
        "CICLOESPIROMETR" in letters
        or "CICLOMETR" in letters
        or ("CICLO" in letters and "ESPIRO" in letters)
        or re.search(r"[CG]IC[IL]O", letters)
    )
    if ciclo_like:
        return "Cicloespirometria"
    if "ESPIROM" in letters or "SPIROM" in letters:
        return "Espirometria"
    if re.search(r"(?<!R)ESPIR", letters):
        return "Espirometria"
    return ""


def infer_coverage_type(raw_coverage: str) -> str:
    text = (raw_coverage or "").strip().lower()
    if text == "particular":
        return "Particular"
    return "Mutual"


def infer_study_type(raw_practice: str) -> str:
    detected_practice = detect_drapp_practice_raw(raw_practice)
    if detected_practice == "Cicloespirometria":
        return "Ciclometria"
    if detected_practice == "Espirometria":
        return "Espirometria"
    text = (raw_practice or "").strip().lower()
    if "ciclo" in text:
        return "Ciclometria"
    if "espiro" in text:
        return "Espirometria"
    return "Ciclometria"


DRAPP_ROW_SKIP_WORDS = {
    "RESERVADO",
    "RESERVADOS",
    "LINKDEPAGO",
    "ENESPERA",
    "ENCONSULTA",
    "ATENDIDOS",
    "AUSENTES",
    "CANCELADOS",
    "PENDIENTE",
    "CENTRORESPIRATORIOINTEGRAL",
}


DRAPP_PRACTICE_HINTS = ("CICLO", "ESPIRO")


DRAPP_WEEKDAY_NAMES = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO")


DRAPP_MONTH_MAP = {normalize_for_match(month): index + 1 for index, month in enumerate(SPANISH_MONTHS)}


DRAPP_COVERAGE_CANDIDATES = ["PARTICULAR", "PAMI", "DOSEP", "OSDE", "SWISS MEDICAL", "MEDIFE", "OSECAC", "IOSFA"]


DRAPP_NAME_NOISE_PATTERNS = [
    re.compile(r"\bHACE\s+\d+\s+(?:DIAS?|HORAS?|MINUTOS?)\b", re.IGNORECASE),
    re.compile(r"\bRESERVAD[OA]S?\b", re.IGNORECASE),
    re.compile(r"\bLINK\s+DE\s+PAGO\b", re.IGNORECASE),
    re.compile(r"\bCENTRO\s+RESPIRATORIO\s+INTEGRAL\b", re.IGNORECASE),
    re.compile(r"\bPIGUILLEM\s+GUSTAVO\b", re.IGNORECASE),
    re.compile(r"\bESPIROMETRIA\b", re.IGNORECASE),
    re.compile(r"\bCICLOESPIROMETRIA\b", re.IGNORECASE),
    re.compile(r"\bCICLO\s*ESPIROMETRIA\b", re.IGNORECASE),
    re.compile(r"\bCICLOMETRIA\b", re.IGNORECASE),
]


DRAPP_NAME_CUTOFF_TOKENS = (
    "ESPIRO",
    "SPIROM",
    "CICLO",
    "PIGUILLEM",
    "CENTRO",
    "RESPIRATORI",
    "INTEGRAL",
    "LINK",
    "PAGO",
    "PARTICULAR",
    "PAMI",
    "DOSEP",
    "OSDE",
    "SWISS",
    "MEDIFE",
    "OSECAC",
    "IOSFA",
)


DRAPP_INVALID_NAME_MARKERS = (
    "ESPIROMETRIA",
    "CICLOMETRIA",
    "CICLOESPIROMETRIA",
    "CENTRORESPIRATORIO",
    "PIGUILLEM",
    "LINKDEPAGO",
)


def normalize_identity_phone(raw_value: str) -> str:
    """Normalize a phone for identity checks without changing how it is displayed."""
    digits = re.sub(r"\D+", "", str(raw_value or ""))
    return digits if len(digits) >= 8 else ""


def find_possible_patient_duplicates(
    full_name: str,
    dni: str = "",
    *,
    phone: str = "",
    birth_date=None,
    coverage_name: str = "",
    exclude_pk=None,
    limit: int = 4,
):
    """Return identity hints while keeping DNI as the only automatic identifier."""
    normalized_dni = normalize_document_number(dni)
    normalized_phone = normalize_identity_phone(phone)
    name_key = normalize_patient_identity_name(full_name)
    normalized_coverage = normalize_for_match(collapse_spaces(coverage_name))
    base_queryset = Patient.all_objects.all()
    if exclude_pk:
        base_queryset = base_queryset.exclude(pk=exclude_pk)

    matches = []
    matches_by_id = {}

    def add_match(patient, reason, *, same_dni=False, same_name=False, same_phone=False, same_birth_date=False):
        match = matches_by_id.get(patient.pk)
        if match is not None:
            match["same_dni"] = match["same_dni"] or same_dni
            match["same_name"] = match["same_name"] or same_name
            match["same_phone"] = match["same_phone"] or same_phone
            match["same_birth_date"] = match["same_birth_date"] or same_birth_date
            return
        if len(matches) >= limit:
            return
        existing_dni = normalize_document_number(patient.dni or "")
        compatible_with_entered_dni = not normalized_dni or not existing_dni or existing_dni == normalized_dni
        match = {
            "patient": patient,
            "reason": reason,
            "same_dni": same_dni,
            "same_name": same_name,
            "same_phone": same_phone,
            "same_birth_date": same_birth_date,
            "can_use": compatible_with_entered_dni,
        }
        matches.append(match)
        matches_by_id[patient.pk] = match

    if normalized_dni:
        for patient in base_queryset.filter(dni=normalized_dni).order_by("full_name")[:limit]:
            add_match(patient, "Mismo DNI", same_dni=True)

    if normalized_phone:
        phone_candidates = base_queryset.exclude(phone="").only(
            "id", "full_name", "dni", "phone", "birth_date", "deleted_at"
        )[:500]
        for patient in phone_candidates:
            if normalize_identity_phone(patient.phone) == normalized_phone:
                add_match(patient, "Mismo telefono", same_phone=True)

    if birth_date:
        for patient in base_queryset.filter(birth_date=birth_date).order_by("full_name")[:limit]:
            add_match(patient, "Misma fecha de nacimiento", same_birth_date=True)

    def identity_tokens(value):
        normalized = unicodedata.normalize("NFKD", normalize_imported_name(value))
        ascii_value = normalized.encode("ascii", "ignore").decode("ascii").upper()
        return set(re.findall(r"[A-Z0-9]{3,}", ascii_value))

    if name_key:
        for patient in base_queryset.filter(full_name__iexact=full_name.strip()).order_by("full_name")[:limit]:
            add_match(patient, "Mismo nombre", same_name=True)

        name_tokens = identity_tokens(full_name)
        if len(name_tokens) >= 2 and len(matches) < limit:
            token_query = Q()
            for token in sorted(name_tokens)[:3]:
                token_query |= Q(full_name__icontains=token)
            possible_patients = Patient.objects.filter(token_query).only(
                "id", "full_name", "dni", "phone", "birth_date", "deleted_at"
            )[:40]
            input_token_set = set(name_tokens)
            for patient in possible_patients:
                candidate_tokens = identity_tokens(patient.full_name)
                common_tokens = input_token_set & candidate_tokens
                if len(common_tokens) >= 2 or len(common_tokens) == len(input_token_set):
                    same_name = normalize_patient_identity_name(patient.full_name) == name_key
                    add_match(patient, "Mismo nombre" if same_name else "Nombre muy parecido", same_name=same_name)

    for match in matches:
        patient = match["patient"]
        checks = []
        if match["same_dni"]:
            checks.append("DNI coincide")
        if match["same_phone"]:
            checks.append("Telefono coincide")
        if match["same_birth_date"]:
            checks.append("Fecha de nacimiento coincide")
        if match["same_name"]:
            checks.append("Nombre coincide")
        if not checks:
            checks.append(match["reason"])
        match["match_summary"] = " | ".join(checks)

        latest_encounter = (
            Encounter.objects.filter(patient=patient)
            .only("coverage_type", "coverage_name", "encounter_date")
            .order_by("-encounter_date", "-created_at")
            .first()
        )
        if latest_encounter:
            if latest_encounter.coverage_type == CoverageType.MUTUAL:
                match["coverage_hint"] = latest_encounter.coverage_name or "Mutual"
            else:
                match["coverage_hint"] = "Particular"
            match["same_coverage"] = bool(
                normalized_coverage
                and normalize_for_match(match["coverage_hint"]) == normalized_coverage
            )
        else:
            match["coverage_hint"] = ""
            match["same_coverage"] = False

    return matches


def is_plausible_imported_patient_name(raw_name: str) -> bool:
    name = normalize_imported_name(raw_name)
    normalized = normalize_for_match(name)
    if len(name) < 3 or len(re.findall(r"[A-Z]", normalized)) < 3:
        return False
    if any(marker in normalized for marker in DRAPP_INVALID_NAME_MARKERS):
        return False
    return len([part for part in re.split(r"[ ,]+", name) if len(part) >= 2]) >= 1


def encounter_matches_import_identity(encounter, parsed_dni: str, patient_name_key: str) -> bool:
    patient = getattr(encounter, "patient", None)
    if not patient:
        return False
    existing_dni = normalize_document_number(getattr(patient, "dni", "") or "")
    existing_name_key = normalize_patient_identity_name(getattr(patient, "full_name", "") or "")
    same_dni = bool(parsed_dni and existing_dni and parsed_dni == existing_dni)
    if parsed_dni:
        # A distinct DNI wins over a matching name: homonyms are possible.
        return same_dni
    same_name = bool(patient_name_key and existing_name_key and patient_name_key == existing_name_key)
    return same_name


def import_identity_exists_for_date(encounter_date, parsed_dni: str, patient_name: str) -> bool:
    patient_name_key = normalize_patient_identity_name(patient_name)
    existing_encounters = (
        Encounter.objects.select_related("patient")
        .filter(encounter_date=encounter_date)
        .only("patient__dni", "patient__full_name")
    )
    return any(
        encounter_matches_import_identity(encounter, parsed_dni, patient_name_key)
        for encounter in existing_encounters
    )


def summarize_encounter_list(encounters):
    total = len(encounters)
    mutual = sum(1 for encounter in encounters if encounter.coverage_type == CoverageType.MUTUAL)
    attended = sum(1 for encounter in encounters if encounter.attended)
    no_show = sum(1 for encounter in encounters if encounter.no_show)
    cyclometry = sum(1 for encounter in encounters if encounter.study_type == StudyType.CICLOMETRIA)
    spirometry = sum(1 for encounter in encounters if encounter.study_type == StudyType.ESPIROMETRIA)
    return {
        "total": total,
        "mutual": mutual,
        "particular": sum(1 for encounter in encounters if encounter.coverage_type == CoverageType.PARTICULAR),
        "attended": attended,
        "no_show": no_show,
        "pending": max(total - attended - no_show, 0),
        "cyclometry": cyclometry,
        "spirometry": spirometry,
        "mutual_percent": round((mutual / total) * 100) if total else 0,
        "attendance_percent": round((attended / total) * 100) if total else 0,
    }


def normalize_phone_number(raw_value: str) -> str:
    raw_text = collapse_spaces(raw_value)
    if not raw_text:
        return ""
    has_plus = raw_text.startswith("+")
    digits = re.sub(r"\D+", "", raw_text)
    if len(digits) < 8:
        return ""
    return f"+{digits}" if has_plus else digits


DRAPP_OCR_DOCUMENT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])"
    r"([0-9OoIlSsBbZzG]{1,3}(?:[.\s][0-9OoIlSsBbZzG]{3}){1,2}"
    r"|[0-9OoIlSsBbZzG]{1,3}\.[0-9OoIlSsBbZzG]{5,6}"
    r"|[0-9OoIlSsBbZzG]{7,8})"
    r"(?![A-Za-z0-9])"
)

DRAPP_PHONE_CANDIDATE_PATTERN = re.compile(r"\+?\d+(?:[ \t]\d+)*")


def normalize_ocr_document_number(raw_value: str) -> str:
    text = collapse_spaces(raw_value or "")
    if len(re.findall(r"\d", text)) < 5:
        return ""
    mapped = text.translate(DRAPP_OCR_DIGIT_TRANSLATION)
    digits = re.sub(r"\D+", "", mapped)
    if 7 <= len(digits) <= 8:
        return digits
    return ""


def _extract_phone_candidate_span(raw_candidate: str):
    """Split a phone-like OCR run so an adjoining DNI is never swallowed."""
    tokens = list(re.finditer(r"\d+", raw_candidate or ""))
    if not tokens:
        return "", 0
    max_digits = 12
    selected_end = 0
    selected_digits = 0
    for token in tokens:
        token_digits = token.group(0)
        if selected_digits == 0 and len(token_digits) > max_digits:
            selected_end = token.start() + max_digits
            selected_digits = max_digits
            break
        if selected_digits + len(token_digits) > max_digits:
            break
        selected_digits += len(token_digits)
        selected_end = token.end()
        if selected_digits == max_digits:
            break
    if selected_digits < 10:
        return "", 0
    return raw_candidate[:selected_end], selected_end


def extract_phone_and_dni_from_drapp_text(raw_text: str):
    combined_text = str(raw_text or "")
    normalized_phone = ""
    phone_start = -1
    phone_end = -1

    for phone_match in DRAPP_PHONE_CANDIDATE_PATTERN.finditer(combined_text):
        raw_phone, selected_end = _extract_phone_candidate_span(phone_match.group(0))
        if not raw_phone:
            continue
        candidate_phone = normalize_phone_number(raw_phone)
        digits_only = candidate_phone.replace("+", "")
        if 10 <= len(digits_only) <= 12:
            normalized_phone = candidate_phone
            phone_start = phone_match.start()
            phone_end = phone_start + selected_end
            break

    if phone_start >= 0:
        text_without_phone = (
            combined_text[:phone_start]
            + " "
            + combined_text[phone_end:]
        )
    else:
        text_without_phone = combined_text

    dni = ""
    dni_pattern = re.compile(r"\b\d{1,3}(?:[.\s]\d{3}){1,3}\b|\b\d{1,3}\.\d{5,6}\b|\b\d{7,8}\b")
    ocr_candidates = [match.group(1) for match in DRAPP_OCR_DOCUMENT_PATTERN.finditer(text_without_phone)]
    for candidate in dni_pattern.findall(text_without_phone) + ocr_candidates:
        normalized_dni = normalize_document_number(candidate)
        if not 7 <= len(normalized_dni) <= 8:
            normalized_dni = normalize_ocr_document_number(candidate)
        if 7 <= len(normalized_dni) <= 8:
            dni = normalized_dni
            break

    return normalized_phone, dni


def clean_drapp_name_candidate(raw_value: str, coverage_raw: str = "", practice_raw: str = "") -> str:
    text = collapse_spaces(raw_value or "")
    if not text:
        return ""

    text = re.sub(r"\+?\d[\d ]{7,16}", " ", text)
    text = re.sub(r"\b\d{1,3}(?:[.\s]\d{3}){1,3}\b|\b\d{1,3}\.\d{5,6}\b|\b\d{7,8}\b", " ", text)

    removable_chunks = [coverage_raw, practice_raw, "Link de Pago", "Centro Respiratorio Integral", "Piguillem Gustavo"]
    removable_chunks.extend(DRAPP_COVERAGE_CANDIDATES)
    for chunk in removable_chunks:
        if not chunk:
            continue
        text = re.sub(re.escape(chunk), " ", text, flags=re.IGNORECASE)

    for pattern in DRAPP_NAME_NOISE_PATTERNS:
        text = pattern.sub(" ", text)

    cutoff_match = re.search(
        r"\b(?:ESPIROM\w*|SPIROM\w*|ESPI\b|CICLO\w*|PIGUILLEM\w*|CENTRO|RESPIRATORI\w*|INTEGRAL|LINK|PAGO|PARTICULAR|PAMI|DOSEP|OSDE|SWISS|MEDIFE|OSECAC|IOSFA)\b",
        text,
        flags=re.IGNORECASE,
    )
    if cutoff_match and cutoff_match.start() > 0:
        text = text[:cutoff_match.start()]

    text = re.sub(r"\s+DOS(?:\s+Y)?\s*$", " ", text, flags=re.IGNORECASE)
    text = text.replace("|", " ")
    cleaned = collapse_spaces(text)
    cleaned_upper = normalize_for_match(cleaned)
    if any(cleaned_upper.startswith(token) for token in DRAPP_NAME_CUTOFF_TOKENS):
        return ""
    return cleaned


def extract_patient_name_from_drapp_row(raw_lines, coverage_raw: str = "", practice_raw: str = "") -> str:
    best_name = ""
    best_score = -1

    for raw_line in raw_lines or []:
        cleaned_line = clean_drapp_name_candidate(raw_line, coverage_raw=coverage_raw, practice_raw=practice_raw)
        normalized_name = normalize_imported_name(cleaned_line)
        if not normalized_name:
            continue

        normalized_compact = normalize_for_match(normalized_name)
        if (
            normalized_compact in DRAPP_ROW_SKIP_WORDS
            or normalized_compact.startswith("HACE")
            or normalized_compact.startswith("LINKDEPAGO")
        ):
            continue

        word_count = len([token for token in re.split(r"[\s,]+", normalized_name) if token])
        if word_count < 2:
            continue
        tokens = [token for token in re.split(r"[\s,]+", normalized_name) if token]
        if "," not in normalized_name and tokens and max(len(token) for token in tokens) <= 3:
            continue
        if any(token.startswith(DRAPP_NAME_CUTOFF_TOKENS) for token in tokens):
            continue

        score = len(normalized_name)
        if "," in normalized_name:
            score += 20
        if word_count >= 3:
            score += 8
        if len(tokens) >= 2 and all(len(token) <= 3 for token in tokens[:2]):
            score -= 20
        if raw_line == (raw_lines[0] if raw_lines else ""):
            score += 2

        if score > best_score:
            best_score = score
            best_name = normalized_name

    return best_name


def parse_drapp_agenda_date(raw_value: str):
    normalized_text = unicodedata.normalize("NFKD", collapse_spaces(raw_value or ""))
    normalized_text = normalized_text.encode("ascii", "ignore").decode("ascii").upper()
    normalized_text = re.sub(r"[^A-Z0-9 -]+", " ", normalized_text)
    normalized_text = collapse_spaces(normalized_text.replace("-", " "))
    if not normalized_text:
        return None

    pattern = re.compile(
        r"\b(?:"
        + "|".join(DRAPP_WEEKDAY_NAMES)
        + r")?\s*(\d{1,2})(?:\s+DE)?\s+([A-Z]+)\s+(\d{4})\b"
    )
    match = pattern.search(normalized_text)
    if not match:
        return None

    day_value = int(match.group(1))
    month_value = DRAPP_MONTH_MAP.get(match.group(2))
    year_value = int(match.group(3))
    if not month_value:
        return None
    try:
        return date(year_value, month_value, day_value)
    except ValueError:
        return None


def looks_like_drapp_tabular_text(raw_text: str) -> bool:
    lines = [line.strip() for line in str(raw_text or "").splitlines() if line.strip()]
    if not lines:
        return False
    return any(len([part for part in line.split("\t") if part.strip()]) >= 5 for line in lines)


def extract_drapp_rows_from_text(raw_text: str):
    rows = []
    agenda_date = parse_drapp_agenda_date(raw_text)
    lines = [line.strip() for line in str(raw_text or "").splitlines() if line.strip()]
    for line in lines:
        if line.lower().startswith("profesional\tpaciente\tcobertura"):
            continue
        parts = [part.strip() for part in line.split("\t")]
        if len(parts) < 5:
            continue
        _, patient_raw, coverage_raw, practice_raw, datetime_raw, *_ = parts + [""] * (6 - len(parts))
        rows.append(
            {
                "patient_name": normalize_imported_name(patient_raw),
                "coverage_raw": coverage_raw,
                "practice_raw": practice_raw,
                "datetime_raw": datetime_raw,
                "phone": "",
                "dni": "",
                "agenda_date": agenda_date,
            }
        )
    if rows:
        return rows

    ocr_like_lines = [
        {"text": line, "y": index * 30, "norm": normalize_for_match(line), "items": []}
        for index, line in enumerate(lines)
    ]
    return extract_drapp_rows_from_ocr_lines(ocr_like_lines)


def build_ocr_lines_from_image(image_path: str):
    result, _ = get_ocr_engine()(str(image_path))
    items = []
    for box, text, score in result or []:
        x = sum(point[0] for point in box) / 4
        y = sum(point[1] for point in box) / 4
        cleaned_text = collapse_spaces(text)
        if not cleaned_text:
            continue
        items.append(
            {
                "text": cleaned_text,
                "norm": normalize_for_match(cleaned_text),
                "score": float(score or 0),
                "x": float(x),
                "y": float(y),
            }
        )
    items.sort(key=lambda item: (item["y"], item["x"]))
    lines = []
    tolerance = 24
    for item in items:
        if not lines or abs(lines[-1]["y"] - item["y"]) > tolerance:
            lines.append({"y": item["y"], "items": [item]})
        else:
            lines[-1]["items"].append(item)
    for line in lines:
        line["items"].sort(key=lambda item: item["x"])
        line["text"] = collapse_spaces(" ".join(item["text"] for item in line["items"]))
        line["norm"] = normalize_for_match(line["text"])
    return lines


def _estimate_ocr_canvas_width(lines):
    max_x = 0.0
    for line in lines or []:
        for item in line.get("items", []) or []:
            try:
                max_x = max(max_x, float(item.get("x", 0) or 0))
            except (TypeError, ValueError):
                continue
    return max_x


def _join_structured_items(items):
    ordered_items = sorted(items or [], key=lambda item: float(item.get("x", 0) or 0))
    return collapse_spaces(" ".join(str(item.get("text", "") or "") for item in ordered_items))


def _structured_zone_text(line, min_ratio, max_ratio=None, canvas_width=None):
    items = line.get("items", []) or []
    if not items or not canvas_width:
        return ""
    min_x = canvas_width * min_ratio
    max_x = canvas_width * max_ratio if max_ratio is not None else None
    zone_items = []
    for item in items:
        try:
            item_x = float(item.get("x", 0) or 0)
        except (TypeError, ValueError):
            continue
        if item_x < min_x:
            continue
        if max_x is not None and item_x >= max_x:
            continue
        zone_items.append(item)
    return _join_structured_items(zone_items)


def _infer_patient_zone_max_x(row, canvas_width):
    coverage_markers = set(DRAPP_COVERAGE_CANDIDATES) | {"SWISS", "MEDICAL", "ESTADO", "SIN", "VALOR", "PAGO"}
    marker_xs = []
    for line in row.get("structured_lines") or []:
        for item in line.get("items") or []:
            try:
                item_x = float(item.get("x", 0) or 0)
            except (TypeError, ValueError):
                continue
            text_tokens = set(normalize_for_match(item.get("text", "")).split())
            if item_x >= 0.30 * canvas_width and text_tokens & coverage_markers:
                marker_xs.append(item_x)
    if marker_xs:
        return max(1.0, min(marker_xs) - 1.0)
    return canvas_width * 0.42


def _extract_structured_drapp_row_fields(row, canvas_width):
    structured_lines = row.get("structured_lines") or []
    if not structured_lines or not canvas_width:
        return None

    patient_lines = []
    coverage_chunks = []
    practice_chunks = []
    patient_zone_texts = []
    patient_max_x = _infer_patient_zone_max_x(row, canvas_width)

    for line in structured_lines:
        patient_zone_items = []
        for item in line.get("items") or []:
            try:
                item_x = float(item.get("x", 0) or 0)
            except (TypeError, ValueError):
                continue
            if 0.11 * canvas_width <= item_x < patient_max_x:
                patient_zone_items.append(item)
        patient_zone = _join_structured_items(patient_zone_items)
        coverage_zone = _structured_zone_text(line, 0.42, 0.60, canvas_width)
        practice_zone = _structured_zone_text(line, 0.60, None, canvas_width)
        if patient_zone:
            patient_lines.append(patient_zone)
            patient_zone_texts.append(patient_zone)
        if coverage_zone:
            coverage_chunks.append(coverage_zone)
        if practice_zone:
            practice_chunks.append(practice_zone)

    patient_zone_text = " | ".join(patient_zone_texts)
    coverage_text = " | ".join(coverage_chunks)
    practice_text = " | ".join(practice_chunks)
    upper_coverage = coverage_text.upper()
    upper_practice = practice_text.upper()

    coverage_raw = ""
    for candidate in DRAPP_COVERAGE_CANDIDATES:
        if candidate in upper_coverage:
            coverage_raw = candidate.title() if candidate == "PARTICULAR" else candidate
            break

    practice_raw = detect_drapp_practice_raw(practice_text) or detect_drapp_practice_raw(upper_practice)

    patient_name = extract_patient_name_from_drapp_row(
        patient_lines or row.get("raw_lines", []),
        coverage_raw=coverage_raw,
        practice_raw=practice_raw,
    )
    phone, dni = extract_phone_and_dni_from_drapp_text(patient_zone_text or " | ".join(row.get("raw_lines", [])))

    return {
        "patient_name": patient_name,
        "coverage_raw": coverage_raw,
        "practice_raw": practice_raw,
        "phone": phone,
        "dni": dni,
    }


def _parse_drapp_time_candidate(candidate):
    match = re.match(r"^([01]?\d|2[0-3])\s*[:.]\s*([0-5]\d)$", candidate)
    if not match:
        match = re.match(r"^([01]\d|2[0-3])([0-5]\d)$", candidate)
    if not match:
        return ""
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def parse_drapp_ocr_time_token(raw_value):
    token = collapse_spaces(raw_value or "")
    token = re.sub(r"^[^0-9A-Za-z]+", "", token).rstrip(",;")
    if not token:
        return ""
    candidates = [token]
    if re.match(r"^[A-Za-z]{1,2}\d", token):
        candidates.append(re.sub(r"^[A-Za-z]{1,2}", "", token))
    if token.startswith("0") and len(token) > 1:
        without_icon = token[1:]
        if re.match(r"^\d{1,2}[:.]\d{2}$", without_icon) or re.match(r"^(?:[01]\d|2[0-3])[0-5]\d$", without_icon):
            candidates.append(without_icon)
    for candidate in candidates:
        parsed = _parse_drapp_time_candidate(candidate)
        if parsed:
            return parsed
    return ""


def split_drapp_ocr_line_time(line):
    """Detect the left-column appointment time even when OCR drops the colon."""
    text = collapse_spaces(line.get("text", ""))
    items = list(line.get("items") or [])
    if items:
        ordered_items = sorted(
            enumerate(items),
            key=lambda pair: float(pair[1].get("x", 0) or 0),
        )
        for item_index, item in ordered_items[:4]:
            parsed_time = parse_drapp_ocr_time_token(item.get("text"))
            if parsed_time:
                filtered_items = [candidate for index, candidate in enumerate(items) if index != item_index]
                line_without_time = _join_structured_items(filtered_items).strip(" -|")
                structured_line = {
                    "text": line_without_time,
                    "y": line.get("y", 0),
                    "items": filtered_items,
                }
                return parsed_time, line_without_time, structured_line

    tokens = text.split()
    for token_index in range(min(4, len(tokens))):
        parsed_time = parse_drapp_ocr_time_token(tokens[token_index])
        if parsed_time:
            remaining_tokens = tokens[:token_index] + tokens[token_index + 1:]
            line_without_time = collapse_spaces(" ".join(remaining_tokens)).strip(" -|")
            return parsed_time, line_without_time, None
    return "", "", None


def extract_drapp_rows_from_ocr_lines(lines):
    rows = []
    agenda_date = parse_drapp_agenda_date(" ".join(line.get("text", "") for line in lines[:8]))
    canvas_width = _estimate_ocr_canvas_width(lines)
    current = None

    for line in lines:
        line_time, line_without_time, structured_line = split_drapp_ocr_line_time(line)
        if line_time:
            if current:
                rows.append(current)
            current = {
                "datetime_raw": line_time,
                "patient_name": "",
                "coverage_raw": "",
                "practice_raw": "",
                "phone": "",
                "dni": "",
                "raw_lines": [line_without_time] if line_without_time else [],
                "structured_lines": [structured_line] if structured_line and line_without_time else [],
            }
            continue
        if current:
            current["raw_lines"].append(line["text"])
            if line.get("items"):
                current["structured_lines"].append(
                    {
                        "text": line.get("text", ""),
                        "y": line.get("y", 0),
                        "items": list(line.get("items") or []),
                    }
                )
    if current:
        rows.append(current)

    parsed_rows = []
    for row in rows:
        combined_text = " | ".join(row["raw_lines"])
        upper_text = combined_text.upper()
        structured_fields = _extract_structured_drapp_row_fields(row, canvas_width)

        phone = structured_fields.get("phone", "") if structured_fields else ""
        dni = structured_fields.get("dni", "") if structured_fields else ""
        if not phone or not dni:
            fallback_phone, fallback_dni = extract_phone_and_dni_from_drapp_text(combined_text)
            phone = phone or fallback_phone
            dni = dni or fallback_dni

        coverage_raw = structured_fields.get("coverage_raw", "") if structured_fields else ""
        if not coverage_raw:
            for candidate in DRAPP_COVERAGE_CANDIDATES:
                if candidate in upper_text:
                    coverage_raw = candidate.title() if candidate == "PARTICULAR" else candidate
                    break

        practice_raw = structured_fields.get("practice_raw", "") if structured_fields else ""
        full_row_practice_raw = detect_drapp_practice_raw(combined_text)
        if not practice_raw or full_row_practice_raw == "Cicloespirometria":
            practice_raw = full_row_practice_raw or practice_raw

        patient_name = structured_fields.get("patient_name", "") if structured_fields else ""
        if not patient_name:
            patient_name = extract_patient_name_from_drapp_row(
                row["raw_lines"],
                coverage_raw=coverage_raw,
                practice_raw=practice_raw,
            )
        if not patient_name or normalize_for_match(patient_name) in DRAPP_ROW_SKIP_WORDS:
            continue

        parsed_rows.append(
            {
                "patient_name": patient_name,
                "coverage_raw": coverage_raw,
                "practice_raw": practice_raw,
                "datetime_raw": row["datetime_raw"],
                "phone": phone,
                "dni": dni,
                "agenda_date": agenda_date,
            }
        )
    return parsed_rows


def extract_drapp_rows_from_screenshot(uploaded_file):
    suffix = Path(uploaded_file.name or "drapp.png").suffix or ".png"
    with NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
        for chunk in uploaded_file.chunks():
            temp_file.write(chunk)
        temp_path = temp_file.name
    try:
        lines = build_ocr_lines_from_image(temp_path)
        return extract_drapp_rows_from_ocr_lines(lines)
    finally:
        Path(temp_path).unlink(missing_ok=True)


def extract_drapp_rows_from_browser_ocr(raw_payload: str):
    try:
        payload = json.loads(raw_payload or "[]")
    except json.JSONDecodeError as error:
        raise ValueError(f"El OCR del navegador devolvio un formato invalido: {error}") from error

    lines = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            continue
        text = collapse_spaces(item.get("text", ""))
        if not text:
            continue
        try:
            y_coord = float(item.get("y", index * 30))
        except (TypeError, ValueError):
            y_coord = float(index * 30)
        line_items = []
        for part in item.get("items", []) or []:
            if not isinstance(part, dict):
                continue
            part_text = collapse_spaces(part.get("text", ""))
            if not part_text:
                continue
            try:
                part_x = float(part.get("x", 0) or 0)
            except (TypeError, ValueError):
                part_x = 0.0
            try:
                part_y = float(part.get("y", y_coord) or y_coord)
            except (TypeError, ValueError):
                part_y = y_coord
            line_items.append({"text": part_text, "x": part_x, "y": part_y})
        lines.append({"text": text, "y": y_coord, "norm": normalize_for_match(text), "items": line_items})
    return extract_drapp_rows_from_ocr_lines(lines)


def import_drapp_rows(rows, request_user):
    created = 0
    skipped = 0
    default_physician = get_default_physician()
    seen_identity_keys = set()

    for row in rows:
        patient_name = normalize_imported_name(row.get("patient_name", ""))
        if not is_plausible_imported_patient_name(patient_name):
            skipped += 1
            continue

        try:
            raw_datetime = str(row.get("datetime_raw", "") or "").strip()
            if re.match(r"^\d{1,2}:\d{2}$", raw_datetime):
                when = datetime.strptime(raw_datetime, "%H:%M")
                encounter_date = row.get("agenda_date") or timezone.localdate()
            else:
                when = datetime.strptime(raw_datetime.replace(" - ", " "), "%Y-%m-%d %H:%M")
                encounter_date = when.date()
        except ValueError:
            skipped += 1
            continue

        study_type = infer_study_type(row.get("practice_raw", ""))
        parsed_dni = normalize_document_number(row.get("dni", ""))
        patient_name_key = normalize_patient_identity_name(patient_name)
        day_key = encounter_date.isoformat()
        identity_key = (
            (day_key, "dni", parsed_dni)
            if parsed_dni
            else ((day_key, "name", patient_name_key) if patient_name_key else None)
        )

        if identity_key and identity_key in seen_identity_keys:
            skipped += 1
            continue

        if import_identity_exists_for_date(encounter_date, parsed_dni, patient_name):
            skipped += 1
            if identity_key:
                seen_identity_keys.add(identity_key)
            continue

        patient = Patient.all_objects.filter(dni=parsed_dni).first() if parsed_dni else None
        if patient is not None and patient.deleted_at:
            patient.restore(restore_batch=False)
        if patient is None:
            patient = Patient.objects.create(
                full_name=patient_name,
                dni=parsed_dni or None,
                phone=normalize_phone_number(row.get("phone", "")),
            )
        else:
            updated_fields = []
            if parsed_dni and patient.dni != parsed_dni:
                patient.dni = parsed_dni
                updated_fields.append("dni")
            incoming_phone = normalize_phone_number(row.get("phone", ""))
            if incoming_phone and patient.phone != incoming_phone:
                patient.phone = incoming_phone
                updated_fields.append("phone")
            if updated_fields:
                updated_fields.append("updated_at")
                patient.save(update_fields=updated_fields)

        if identity_key:
            seen_identity_keys.add(identity_key)

        created_encounter = Encounter.objects.create(
            patient=patient,
            encounter_date=encounter_date,
            encounter_time=when.time(),
            study_type=study_type,
            status=EncounterStatus.NO_LLEGO,
            coverage_type=infer_coverage_type(row.get("coverage_raw", "")),
            coverage_name=(
                collapse_spaces(row.get("coverage_raw", ""))
                if infer_coverage_type(row.get("coverage_raw", "")) == CoverageType.MUTUAL
                else ""
            ),
            referring_physician=default_physician,
            attended=False,
            no_show=True,
            created_by=request_user,
            updated_by=request_user,
        )
        if created_encounter:
            record_encounter_event(
                created_encounter,
                EncounterEventType.IMPORT,
                "Paciente importado desde Drapp",
                actor=request_user,
                details=(
                    f"Fecha agenda: {encounter_date:%d/%m/%Y} | Hora: {when.time():%H:%M} | "
                    f"Cobertura: {infer_coverage_type(row.get('coverage_raw', ''))}"
                ),
                metadata={
                    "source": "drapp",
                    "practice_raw": row.get("practice_raw", ""),
                    "coverage_raw": row.get("coverage_raw", ""),
                },
            )
        created += 1

    return created, skipped


DRAPP_IMPORT_SIGNING_SALT = "clinic.drapp-import-preview.v1"


def serialize_drapp_rows_for_preview(rows):
    serialized = []
    for row in rows[:100]:
        agenda_date = row.get("agenda_date")
        if isinstance(agenda_date, date):
            agenda_date = agenda_date.isoformat()
        serialized.append(
            {
                "patient_name": normalize_imported_name(row.get("patient_name", "")),
                "dni": normalize_document_number(row.get("dni", "")),
                "phone": normalize_phone_number(row.get("phone", "")),
                "coverage_raw": collapse_spaces(row.get("coverage_raw", "")),
                "practice_raw": collapse_spaces(row.get("practice_raw", "")),
                "datetime_raw": collapse_spaces(row.get("datetime_raw", "")),
                "agenda_date": str(agenda_date or ""),
            }
        )
    return serialized


def build_drapp_import_preview(rows):
    serialized = serialize_drapp_rows_for_preview(rows)
    preview = []
    for index, row in enumerate(serialized):
        patient_name = row["patient_name"]
        parsed_dni = row["dni"]
        date_detected = bool(row["agenda_date"])
        try:
            agenda_date = date.fromisoformat(row["agenda_date"]) if row["agenda_date"] else timezone.localdate()
        except ValueError:
            agenda_date = timezone.localdate()
            date_detected = False
        duplicate = (
            import_identity_exists_for_date(agenda_date, parsed_dni, patient_name)
            if patient_name and date_detected
            else False
        )
        possible_duplicates = find_possible_patient_duplicates(
            patient_name,
            parsed_dni,
            phone=row["phone"],
            coverage_name=row["coverage_raw"],
        )
        valid_name = is_plausible_imported_patient_name(patient_name)
        possible_duplicate_warning = ""
        if possible_duplicates and not duplicate:
            first_match = possible_duplicates[0]
            possible_duplicate_warning = (
                f"Posible historia existente: {first_match['patient'].full_name} ({first_match['match_summary'].lower()})."
            )
        preview.append(
            {
                "index": index,
                "patient_name": patient_name,
                "dni": parsed_dni,
                "phone": row["phone"],
                "coverage_raw": row["coverage_raw"],
                "coverage_type": infer_coverage_type(row["coverage_raw"]),
                "practice_raw": row["practice_raw"],
                "study_type": infer_study_type(row["practice_raw"]),
                "datetime_raw": row["datetime_raw"],
                "agenda_date": agenda_date,
                "date_detected": date_detected,
                "duplicate": duplicate,
                "possible_duplicates": possible_duplicates,
                "valid": valid_name and date_detected and not duplicate,
                "warning": (
                    "Ya existe en esa fecha"
                    if duplicate
                    else (
                        "Fecha no detectada: completala y marca la fila"
                        if not date_detected
                        else (
                            "Nombre invalido: revisalo antes de importar"
                            if not valid_name
                            else possible_duplicate_warning
                        )
                    )
                ),
            }
        )
    token = signing.dumps(serialized, salt=DRAPP_IMPORT_SIGNING_SALT, compress=True)
    return preview, token


def confirmed_drapp_rows_from_request(request):
    token = request.POST.get("import_preview_token", "")
    try:
        original_rows = signing.loads(token, salt=DRAPP_IMPORT_SIGNING_SALT, max_age=30 * 60)
    except signing.BadSignature as error:
        raise ValueError("La vista previa vencio o fue modificada. Volve a leer la captura.") from error

    confirmed = []
    for index, original in enumerate(original_rows[:100]):
        if request.POST.get(f"row_{index}_selected") != "1":
            continue
        raw_agenda_date = request.POST.get(f"row_{index}_date", original.get("agenda_date", ""))
        try:
            agenda_date = date.fromisoformat(str(raw_agenda_date or ""))
        except ValueError as error:
            raise ValueError(f"Fila {index + 1}: completa una fecha valida antes de importar.") from error
        confirmed.append(
            {
                **original,
                "patient_name": request.POST.get(f"row_{index}_patient_name", original.get("patient_name", "")),
                "dni": request.POST.get(f"row_{index}_dni", original.get("dni", "")),
                "coverage_raw": request.POST.get(f"row_{index}_coverage", original.get("coverage_raw", "")),
                "practice_raw": request.POST.get(f"row_{index}_study", original.get("practice_raw", "")),
                "datetime_raw": request.POST.get(f"row_{index}_time", original.get("datetime_raw", "")),
                "agenda_date": agenda_date,
            }
        )
    return confirmed
