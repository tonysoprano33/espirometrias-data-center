(function () {
        const studySelect = document.getElementById("id_study_type");
        const cycleFields = ["id_so2_post", "id_fc_post", "id_distance_meters", "id_completed", "id_borg_final"];
        const navTargets = Array.from(document.querySelectorAll("[data-nav]"))
            .sort((a, b) => Number(a.dataset.nav) - Number(b.dataset.nav));
        const activeRequests = new Map();
        const autosaveTimers = new Map();
        const notebookQuery = window.matchMedia ? window.matchMedia("(max-width: 900px)") : null;
        const compactOptionLabels = {
            study_type: {
                Ciclometria: "C",
                Espirometria: "E",
            },
            coverage_type: {
                Particular: "P",
                Mutual: "M",
            },
        };

        function getFormFieldName(form) {
            if (!form) return "";
            const fieldInput = form.querySelector('input[name="field_name"]');
            return fieldInput ? fieldInput.value : String(form.getAttribute("data-inline-field-name") || "");
        }

        function optionFieldName(select) {
            return getFormFieldName(select ? select.closest("form") : null);
        }

        function syncCompactSelectLabels() {
            // Keep the full study/coverage names available at every viewport size;
            // the responsive agenda cards now have room for readable labels.
            document.querySelectorAll(".notebook-stack .study-select, .notebook-stack .coverage-select").forEach((select) => {
                Array.from(select.options).forEach((option) => {
                    if (option.dataset.fullLabel) {
                        option.textContent = option.dataset.fullLabel;
                    }
                });
                select.title = select.selectedOptions && select.selectedOptions[0]
                    ? select.selectedOptions[0].dataset.fullLabel || select.selectedOptions[0].textContent
                    : "";
            });
        }

        syncCompactSelectLabels();
        if (notebookQuery) {
            if (typeof notebookQuery.addEventListener === "function") {
                notebookQuery.addEventListener("change", syncCompactSelectLabels);
            } else if (typeof notebookQuery.addListener === "function") {
                notebookQuery.addListener(syncCompactSelectLabels);
            }
        }

        function toggleStudyFields() {
            const isCyclometry = studySelect && studySelect.value === "Ciclometria";
            cycleFields.forEach((fieldId) => {
                const field = document.getElementById(fieldId);
                if (!field) return;
                const wrapper = field.closest(".field");
                if (wrapper) wrapper.hidden = !isCyclometry;
            });
        }

        if (studySelect) {
            studySelect.addEventListener("change", toggleStudyFields);
            toggleStudyFields();
        }

        function getVisibleTargets() {
            return navTargets.filter((element) => {
                const wrapper = element.closest(".field");
                return !wrapper || !wrapper.hidden;
            });
        }

        function focusNext(current) {
            const visible = getVisibleTargets();
            const index = visible.indexOf(current);
            if (index >= 0 && visible[index + 1]) {
                visible[index + 1].focus();
                if (typeof visible[index + 1].select === "function") {
                    visible[index + 1].select();
                }
            }
        }

        // Navigation/autoadvance handlers are delegated from document; see installDelegatedHandlers().

        function markFormDirty(form) {
            if (form) {
                form.dataset.dirty = "1";
            }
        }

        function clearFormDirty(form) {
            if (form) {
                form.dataset.dirty = "0";
            }
        }

        function isManualInlineForm(form) {
            return !!(form && form.dataset && form.dataset.manualInlineSave === "1");
        }

        function normalizeDoctorSearch(value) {
            return String(value || "")
                .normalize("NFD")
                .replace(/[\u0300-\u036f]/g, "")
                .replace(/\s+/g, " ")
                .trim()
                .toUpperCase();
        }

        function findPhysicianOptionByName(value) {
            const normalizedValue = normalizeDoctorSearch(value);
            if (!normalizedValue) return null;
            const options = document.querySelectorAll("#physician-options option");
            for (let i = 0; i < options.length; i += 1) {
                if (normalizeDoctorSearch(options[i].value) === normalizedValue) {
                    return options[i];
                }
            }
            return null;
        }

        function getPhysicianSearchInput(form) {
            return form ? form.querySelector("[data-physician-search]") : null;
        }

        function getPhysicianHiddenInput(form) {
            return form ? form.querySelector("[data-physician-id]") : null;
        }

        function setPhysicianSearchState(input, matched) {
            const hint = input && input.closest(".physician-search-wrap")
                ? input.closest(".physician-search-wrap").querySelector("[data-physician-hint]")
                : null;
            if (!input) return;
            input.classList.toggle("is-unmatched", !matched && !!input.value.trim());
            if (hint) {
                if (!input.value.trim()) {
                    hint.textContent = "Escribi para filtrar y elegi un doctor.";
                } else if (matched) {
                    hint.textContent = isInlinePhysicianSearch(input)
                        ? "Doctor seleccionado y guardado."
                        : "Doctor seleccionado.";
                } else if (input.hasAttribute("data-quick-physician-search")) {
                    hint.textContent = "Se guardara al agregar el paciente.";
                } else {
                    hint.textContent = "Elegilo de la lista. Si no existe, agregalo arriba.";
                }
            }
        }

        function setPhysicianInputFromId(input, hidden) {
            if (!input || !hidden || !hidden.value) return;
            const options = document.querySelectorAll("#physician-options option");
            for (let i = 0; i < options.length; i += 1) {
                if (
                    String(options[i].dataset.id || "") === String(hidden.value || "") ||
                    normalizeDoctorSearch(options[i].value) === normalizeDoctorSearch(hidden.value)
                ) {
                    input.value = options[i].value;
                    setPhysicianSearchState(input, true);
                    return;
                }
            }
            input.value = hidden.value;
            setPhysicianSearchState(input, true);
        }

        function getPrimaryField(form) {
            if (!form) return null;
            return getPhysicianSearchInput(form) || form.querySelector('input[name="value"], select[name="value"], textarea[name="value"], input[name="patient_dni"], input[name="so2"]');
        }

        function isDniForm(form) {
            return !!(form && form.querySelector('input[name="patient_dni"]'));
        }

        function getCurrentFieldValue(form) {
            const physicianHidden = getPhysicianHiddenInput(form);
            if (physicianHidden) return String(physicianHidden.value || "");
            if (form && form.dataset.vitalsBatch === "1") {
                const so2 = form.querySelector('input[name="so2"]');
                const fc = form.querySelector('input[name="fc"]');
                return String(so2 ? so2.value : "") + "/" + String(fc ? fc.value : "");
            }
            const field = getPrimaryField(form);
            if (!field) return "";
            if (field.type === "checkbox") {
                return field.checked ? "1" : "0";
            }
            return String(field.value || "");
        }

        function setFieldSavingState(form, state) {
            const field = getPrimaryField(form);
            if (!field) return;
            field.dataset.saveState = state;
            field.classList.remove("is-saving", "is-saved", "is-error");
            if (state === "saving") field.classList.add("is-saving");
            if (state === "saved") field.classList.add("is-saved");
            if (state === "error") field.classList.add("is-error");
        }

        function scheduleInlineSubmit(form, delay) {
            if (!form) return;
            const previous = autosaveTimers.get(form);
            if (previous) {
                window.clearTimeout(previous);
            }
            const timerId = window.setTimeout(() => {
                autosaveTimers.delete(form);
                submitInlineForm(form, { onlyIfDirty: true }).catch((error) => {
                    console.error(error);
                });
            }, delay || 450);
            autosaveTimers.set(form, timerId);
        }

        // Inline edit, inline submit, DNI and autosave handlers are delegated; see installDelegatedHandlers().

        function getPhysicianOptions() {
            return Array.from(document.querySelectorAll("#physician-options option")).map((option) => ({
                id: String(option.dataset.id || ""),
                name: String(option.value || ""),
                normalized: normalizeDoctorSearch(option.value),
            }));
        }

        function getPhysicianSuggestionList(input) {
            return input && input.closest(".physician-search-wrap")
                ? input.closest(".physician-search-wrap").querySelector("[data-physician-suggestions]")
                : null;
        }

        function isInlinePhysicianSearch(input) {
            return !!(input && input.hasAttribute("data-physician-search"));
        }

        function isQuickPhysicianSearch(input) {
            return !!(input && input.hasAttribute("data-quick-physician-search"));
        }

        function hidePhysicianSuggestions(input) {
            const list = getPhysicianSuggestionList(input);
            if (list) list.hidden = true;
            if (input) input.dataset.physicianSuggestionIndex = "-1";
        }

        function updatePhysicianSelection(input, hidden) {
            if (!input || !hidden) return null;
            const option = findPhysicianOptionByName(input.value);
            if (isQuickPhysicianSearch(input)) {
                hidden.value = option ? (option.dataset.id || input.value.trim()) : input.value.trim();
            }
            setPhysicianSearchState(input, !!option || !input.value.trim());
            return option;
        }

        function choosePhysicianSuggestion(input, hidden, suggestion) {
            input.value = suggestion.name;
            hidden.value = suggestion.id || suggestion.name;
            setPhysicianSearchState(input, true);
            hidePhysicianSuggestions(input);
            input.focus();
            if (isInlinePhysicianSearch(input) && input.form) {
                markFormDirty(input.form);
                submitInlineForm(input.form, { onlyIfDirty: true }).catch((error) => {
                    console.error(error);
                });
            } else if (input.form) {
                markFormDirty(input.form);
            }
        }

        function renderPhysicianSuggestions(input) {
            const list = getPhysicianSuggestionList(input);
            if (!list) return;
            const query = normalizeDoctorSearch(input.value);
            const matches = getPhysicianOptions()
                .filter((option) => !query || option.normalized.includes(query))
                .slice(0, 8);
            list.innerHTML = "";
            matches.forEach((suggestion, index) => {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "physician-suggestion";
                button.textContent = suggestion.name;
                button.dataset.suggestionIndex = String(index);
                button.dataset.suggestionName = suggestion.name;
                button.dataset.suggestionId = suggestion.id || "";
                list.appendChild(button);
            });
            input.dataset.physicianSuggestionIndex = "-1";
            list.hidden = matches.length === 0;
        }

        function movePhysicianSuggestion(input, direction) {
            const list = getPhysicianSuggestionList(input);
            if (!list || list.hidden) return;
            const options = Array.from(list.querySelectorAll(".physician-suggestion"));
            if (!options.length) return;
            let index = Number(input.dataset.physicianSuggestionIndex || -1) + direction;
            if (index < 0) index = options.length - 1;
            if (index >= options.length) index = 0;
            options.forEach((option) => option.classList.remove("is-active"));
            options[index].classList.add("is-active");
            input.dataset.physicianSuggestionIndex = String(index);
        }

        function chooseActivePhysicianSuggestion(input) {
            const list = getPhysicianSuggestionList(input);
            const active = list && list.querySelector(".physician-suggestion.is-active");
            if (!active) return false;
            active.click();
            return true;
        }

        function getPhysicianSearchContext(input) {
            if (!input || !input.form) return null;
            const form = input.form;
            const hidden = isQuickPhysicianSearch(input)
                ? form.querySelector("[data-quick-physician-id]")
                : getPhysicianHiddenInput(form);
            if (!hidden) return null;
            return { input: input, hidden: hidden, form: form };
        }

        function isPhysicianSearchInput(target) {
            return !!(target && target.matches && target.matches("[data-physician-search], [data-quick-physician-search]"));
        }

        document.querySelectorAll("[data-physician-search], [data-quick-physician-search]").forEach((input) => {
            input.removeAttribute("list");
        });

        document.querySelectorAll("[data-quick-physician-search]").forEach((input) => {
            const form = input.form;
            const hidden = form ? form.querySelector("[data-quick-physician-id]") : null;
            if (!form || !hidden) return;
            setPhysicianInputFromId(input, hidden);
        });

        function updateAttendanceButton(button, payload) {
            if (!button) return;
            button.textContent = payload.attendance_label;
            button.classList.remove("attended", "no-show");
            if (payload.attended) {
                button.classList.add("attended");
            } else if (payload.no_show) {
                button.classList.add("no-show");
            }
        }

        function updateWaitingElapsed(row, payload) {
            const elapsed = row ? row.querySelector("[data-waiting-elapsed]") : null;
            if (!elapsed) return;
            const label = payload.waiting_elapsed_label || "";
            elapsed.textContent = label;
            elapsed.hidden = !label;
        }

        function updateBronchodilatorReminder(row, payload) {
            const reminder = row ? row.querySelector("[data-bronchodilator-reminder]") : null;
            if (!reminder || typeof payload.bronchodilator_timer_active === "undefined") return;
            const label = reminder.querySelector("[data-bronchodilator-label]");
            const start = reminder.querySelector("[data-bronchodilator-start]");
            reminder.classList.toggle("is-active", Boolean(payload.bronchodilator_timer_active));
            reminder.classList.toggle("is-ready", Boolean(payload.bronchodilator_timer_ready));
            reminder.dataset.bronchodilatorDueAt = payload.bronchodilator_timer_due_at || "";
            if (label) {
                label.textContent = payload.bronchodilator_timer_label || "";
                label.hidden = !payload.bronchodilator_timer_active;
            }
            if (start) start.textContent = "Bronco";
        }

        function updatePatientDniChip(row, value) {
            if (!row) return;
            const chip = row.querySelector("[data-patient-dni-chip]");
            if (chip) {
                chip.textContent = value || "Sin DNI";
            }
        }

        function updatePostFieldsVisibility(row, studyType) {
            if (!row) return;
            row.dataset.studyType = studyType || row.dataset.studyType || "";
            const postFields = row.querySelector("[data-post-fields]");
            const postPlaceholder = row.querySelector("[data-post-placeholder]");
            const isCyclometry = row.dataset.studyType === "Ciclometria";

            if (postFields) {
                postFields.hidden = !isCyclometry;
            }
            if (postPlaceholder) {
                postPlaceholder.hidden = isCyclometry;
            }
        }

        function escapeHtml(value) {
            return String(value === null || typeof value === "undefined" ? "" : value)
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;");
        }

        function updateReportUI(row, payload) {
            if (!row || !payload) return;
            const reportButton = row.querySelector("[data-report-button]");
            const reportHelp = row.querySelector("[data-report-help]");
            const reportLinks = row.querySelector("[data-report-links]");

            if (reportButton && payload.report_button_label) {
                reportButton.textContent = payload.report_button_label;
            }
            if (reportButton && typeof payload.can_generate_report !== "undefined") {
                reportButton.disabled = !payload.can_generate_report;
                if (payload.report_block_reason) {
                    reportButton.title = payload.report_block_reason;
                } else {
                    reportButton.removeAttribute("title");
                }
            }
            if (reportHelp) {
                reportHelp.textContent = payload.report_block_reason || payload.message || "";
            }
            const printLink = row.querySelector("[data-print-link]");

            if (reportLinks) {
                if (payload.has_generated_reports) {
                    const links = [];
                    if (payload.complete_report_url) {
                        links.push('<div><a href="' + payload.complete_report_url + '" target="_blank" rel="noopener">Abrir completo</a></div>');
                    } else if (payload.latest_report_url) {
                        links.push('<div><a href="' + payload.latest_report_url + '" target="_blank" rel="noopener">Abrir informe</a></div>');
                    }
                    if (payload.mutual_report_url) {
                        links.push('<div><a href="' + payload.mutual_report_url + '" target="_blank" rel="noopener">Abrir mutual</a></div>');
                    }
                    links.push('<div><a href="' + payload.detail_url + '">Ver archivos</a></div>');
                    reportLinks.innerHTML = links.join("");
                } else {
                    reportLinks.innerHTML = '<div class="muted text-xs">Todavia sin informe.</div>';
                }
            }
            if (printLink) {
                if (payload.can_print_result) {
                    printLink.innerHTML = '<a class="button" href="' + escapeHtml(payload.print_url || "#") + '" target="_blank" rel="noopener">Imprimir</a>';
                } else {
                    printLink.innerHTML = '<span class="agenda-print-unavailable" title="' + escapeHtml(payload.print_block_reason || "") + '">Imprimir no disponible</span>';
                }
            }
        }

        function syncEncounterRowUi(row) {
            if (window.espiroAgendaCollapse && typeof window.espiroAgendaCollapse.syncRow === "function") {
                window.espiroAgendaCollapse.syncRow(row);
            }
        }

        function applyInlineResponse(form, payload, options) {
            const config = options || {};
            const row = form.closest("tr");
            if (!row || !payload) return;

            const statusCell = row.querySelector("[data-status-label]");
            const attendanceCell = row.querySelector("[data-attendance-label]");
            const attendanceButton = attendanceCell ? attendanceCell.querySelector(".attendance-button") : null;
            const inlineEdit = form.closest("[data-inline-edit]");
            const inlineDisplay = inlineEdit ? inlineEdit.querySelector("[data-inline-open]") : null;

            if (statusCell && payload.status) {
                const statusBadge = statusCell.querySelector(".status-badge");
                if (statusBadge) {
                    statusBadge.textContent = payload.status;
                    if (payload.status_css_class) {
                        statusBadge.className = "status-badge " + payload.status_css_class;
                    }
                } else {
                    statusCell.textContent = payload.status;
                }
                row.setAttribute("data-status-text", payload.status);
                if (payload.status_css_class) {
                    row.setAttribute("data-status-class", payload.status_css_class);
                }
            }
            if (payload.attendance_label && attendanceButton) {
                updateAttendanceButton(attendanceButton, payload);
            }
            updateWaitingElapsed(row, payload);
            updateBronchodilatorReminder(row, payload);
            if (typeof payload.medical_control_today !== "undefined") {
                const controlButton = row.querySelector("[data-medical-control-button]");
                if (controlButton) {
                    const active = Boolean(payload.medical_control_today);
                    controlButton.classList.toggle("is-active", active);
                    controlButton.setAttribute("aria-pressed", active ? "true" : "false");
                    controlButton.textContent = active ? "Control hoy marcado" : "+ Marcar control hoy";
                }
            }
            if (payload.patient_dni_display && inlineDisplay) {
                const dniInput = inlineEdit ? inlineEdit.querySelector('input[name="patient_dni"]') : null;
                if (config.forceDniClose || !(dniInput && document.activeElement === dniInput)) {
                    inlineDisplay.textContent = payload.patient_dni_display;
                    inlineEdit.classList.remove("editing");
                }
            }
            if (typeof payload.patient_dni_display !== "undefined") {
                updatePatientDniChip(row, payload.patient_dni_display);
            }
            if (payload.field_name === "patient_name") {
                const input = form.querySelector('input[name="value"]');
                if (input && payload.value) input.value = payload.value;
            }
            if (payload.field_name === "encounter_time") {
                const input = form.querySelector('input[name="value"]');
                if (input) input.value = payload.value || "";
            }
            if (payload.field_name === "coverage_type") {
                const select = form.querySelector('select[name="value"]');
                if (select && payload.value) select.value = payload.value;
            }
            if (payload.field_name === "referring_physician") {
                const hidden = getPhysicianHiddenInput(form);
                const input = getPhysicianSearchInput(form);
                if (hidden && typeof payload.value !== "undefined") hidden.value = payload.value;
                if (input && payload.referring_physician_display) {
                    input.value = payload.referring_physician_display;
                    setPhysicianSearchState(input, true);
                }
            }
            if (payload.field_name === "study_type") {
                const select = form.querySelector('select[name="value"]');
                if (select && payload.value) {
                    select.value = payload.value;
                    select.dataset.originalValue = payload.value;
                }
                updatePostFieldsVisibility(row, payload.value);
            }
            if (payload.field_name === "respiratory_result") {
                const input = form.querySelector('input[name="value"]');
                if (input) input.value = payload.value || "";
            }
            if (["so2_rest", "fc_rest", "so2_post", "fc_post"].includes(payload.field_name)) {
                const input = form.querySelector('input[name="value"]');
                if (input) input.value = payload.value || "";
            }
            if (typeof payload.has_cycle_data !== "undefined") {
                row.dataset.hasCycleData = payload.has_cycle_data ? "1" : "0";
            }
            if (form.dataset.vitalsBatch === "1") {
                const groupName = form.dataset.vitalsGroup;
                const so2Input = form.querySelector('input[name="so2"]');
                const fcInput = form.querySelector('input[name="fc"]');
                if (groupName === "rest") {
                    if (so2Input) so2Input.value = payload.so2_rest || "";
                    if (fcInput) fcInput.value = payload.fc_rest || "";
                } else if (groupName === "post") {
                    if (so2Input) so2Input.value = payload.so2_post || "";
                    if (fcInput) fcInput.value = payload.fc_post || "";
                }
            }
            updateReportUI(row, payload);
            syncEncounterRowUi(row);
        }

        async function submitInlineForm(form, options) {
            const config = options || {};
            if (!form) return null;
            if (activeRequests.has(form)) {
                form.dataset.resubmit = "1";
                return activeRequests.get(form);
            }
            if (config.onlyIfDirty && form.dataset.dirty !== "1") {
                return null;
            }

            const pendingTimer = autosaveTimers.get(form);
            if (pendingTimer) {
                window.clearTimeout(pendingTimer);
                autosaveTimers.delete(form);
            }

            form.dataset.submitting = "1";
            form.dataset.resubmit = "0";
            const submittedValue = getCurrentFieldValue(form);
            form.dataset.lastSubmittedValue = submittedValue;
            setFieldSavingState(form, "saving");
            const request = (async () => {
                try {
                    const response = await fetch(form.getAttribute("action") || window.location.href, {
                        method: "POST",
                        headers: {
                            "X-Requested-With": "XMLHttpRequest",
                            "X-CSRFToken": window.espiroGetCsrfToken ? window.espiroGetCsrfToken() : ""
                        },
                        body: window.espiroBuildInlineFormData ? window.espiroBuildInlineFormData(form) : new FormData(form)
                    });
                    const payload = await response.json();
                    if (!response.ok || payload.ok === false) {
                        throw new Error(payload.message || "No se pudo guardar");
                    }
                    const currentValue = getCurrentFieldValue(form);
                    applyInlineResponse(form, payload, {
                        forceDniClose: isDniForm(form) && currentValue === submittedValue
                    });
                    if (currentValue === submittedValue) {
                        clearFormDirty(form);
                        setFieldSavingState(form, "saved");
                        window.setTimeout(() => {
                            if (getPrimaryField(form) && getPrimaryField(form).dataset.saveState === "saved") {
                                setFieldSavingState(form, "");
                            }
                        }, 900);
                    } else {
                        markFormDirty(form);
                        form.dataset.resubmit = "1";
                    }
                    return payload;
                } catch (error) {
                    console.error(error);
                    setFieldSavingState(form, "error");
                    throw error;
                } finally {
                    form.dataset.submitting = "0";
                    activeRequests.delete(form);
                    if (!form.hasAttribute("data-physician-form") && (form.dataset.resubmit === "1" || form.dataset.dirty === "1")) {
                        window.setTimeout(() => {
                            submitInlineForm(form, { onlyIfDirty: true }).catch((error) => {
                                console.error(error);
                            });
                        }, 0);
                    }
                }
            })();
            activeRequests.set(form, request);
            return request;
        }

        async function flushRowInlineForms(row) {
            if (!row) return;
            const forms = Array.from(row.querySelectorAll("form[data-inline-ajax]"));
            const tasks = [];
            forms.forEach((form) => {
                if (activeRequests.has(form)) {
                    tasks.push(activeRequests.get(form));
                } else if (!form.hasAttribute("data-physician-form") && form.dataset.dirty === "1") {
                    tasks.push(submitInlineForm(form, { onlyIfDirty: true }));
                }
            });
            await Promise.all(tasks.filter(Boolean));
        }

        async function submitReportForm(form) {
            if (!form || form.dataset.submitting === "1") return;
            const row = form.closest("tr");
            const reportButton = form.querySelector("[data-report-button]");
            if (reportButton && reportButton.disabled) return;
            let requestSucceeded = false;

            try {
                await flushRowInlineForms(row);
            } catch (error) {
                return;
            }

            form.dataset.submitting = "1";
            if (reportButton) {
                reportButton.disabled = true;
                reportButton.dataset.originalLabel = reportButton.textContent;
                reportButton.textContent = "Generando...";
            }
            try {
                const response = await fetch(form.getAttribute("action") || window.location.href, {
                    method: "POST",
                    headers: {
                        "X-Requested-With": "XMLHttpRequest",
                        "X-CSRFToken": window.espiroGetCsrfToken ? window.espiroGetCsrfToken() : ""
                    },
                    body: window.espiroBuildInlineFormData ? window.espiroBuildInlineFormData(form) : new FormData(form)
                });
                const payload = await response.json();
                if (!response.ok || !payload.ok) {
                    updateReportUI(row, payload || {});
                    throw new Error(payload && payload.message ? payload.message : "No se pudo generar");
                }
                applyInlineResponse(form, payload);
                requestSucceeded = true;
            } catch (error) {
                console.error(error);
            } finally {
                form.dataset.submitting = "0";
                if (reportButton && !requestSucceeded) {
                    reportButton.textContent = reportButton.dataset.originalLabel || reportButton.textContent;
                }
                const help = row ? row.querySelector("[data-report-help]") : null;
                const latestButton = row ? row.querySelector("[data-report-button]") : null;
                if (help && latestButton && !latestButton.disabled && help.textContent === "Generando...") {
                    help.textContent = "";
                }
            }
        }

        async function submitVitalsGroup(button) {
            const row = button ? button.closest("tr") : null;
            const groupName = button ? button.dataset.saveVitalsGroup : "";
            if (!row || !groupName) return;
            const forms = Array.from(
                row.querySelectorAll('form[data-manual-inline-save="1"][data-vitals-group="' + groupName + '"]')
            );
            const tasks = forms.map((form) => submitInlineForm(form));
            await Promise.all(tasks.filter(Boolean));
        }

        document.querySelectorAll("form[data-inline-ajax]").forEach((form) => {
            form.dataset.dirty = "0";
        });

        document.querySelectorAll("[data-encounter-row]").forEach((row) => {
            updatePostFieldsVisibility(row, row.dataset.studyType);
        });

        function getManualInlineForm(target) {
            return target && target.closest ? target.closest("form[data-manual-inline-save='1']") : null;
        }

        function handleDelegatedKeydown(event) {
            const target = event.target;
            if (!target || !target.closest) return;

            const navTarget = target.closest("[data-nav]");
            if (navTarget && navTarget === target) {
                if (event.key === "Enter") {
                    event.preventDefault();
                    focusNext(navTarget);
                    return;
                }
            }

            if (target.matches && target.matches('input[name="patient_dni"]')) {
                if (event.key === "Escape") {
                    const container = target.closest("[data-inline-edit]");
                    if (container && container.querySelector("[data-inline-open]")) {
                        container.classList.remove("editing");
                        return;
                    }
                } else if (event.key === "Enter") {
                    event.preventDefault();
                    if (target.form) {
                        submitInlineForm(target.form).catch((error) => console.error(error));
                    }
                    return;
                }
            }

            if (isPhysicianSearchInput(target)) {
                if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                    event.preventDefault();
                    movePhysicianSuggestion(target, event.key === "ArrowDown" ? 1 : -1);
                    return;
                }
                if (event.key === "Enter") {
                    event.preventDefault();
                    chooseActivePhysicianSuggestion(target);
                    return;
                }
                if (event.key === "Escape") {
                    hidePhysicianSuggestions(target);
                    return;
                }
            }

            const submitField = target.closest("[data-inline-submit]");
            if (submitField && event.key === "Enter") {
                event.preventDefault();
                if (submitField.form) {
                    submitInlineForm(submitField.form).catch((error) => console.error(error));
                }
                return;
            }

            const manualForm = getManualInlineForm(target);
            if (manualForm && event.key === "Enter") {
                event.preventDefault();
            }
        }

        function handleDelegatedInput(event) {
            const target = event.target;
            if (!target || !target.closest) return;

            if (target.hasAttribute && target.hasAttribute("data-result-code")) {
                target.value = String(target.value || "")
                    .toUpperCase()
                    .replace(/[^A-Z]/g, "");
            }

            const navTarget = target.closest("[data-nav]");
            if (navTarget) {
                const limit = Number(navTarget.dataset.autoadvanceLength || 0);
                if (limit) {
                    const digits = String(navTarget.value || "").replace(/\D/g, "");
                    if (digits.length >= limit) {
                        focusNext(navTarget);
                    }
                }
            }

            if (isPhysicianSearchInput(target)) {
                const context = getPhysicianSearchContext(target);
                if (context) {
                    updatePhysicianSelection(context.input, context.hidden);
                    renderPhysicianSuggestions(context.input);
                }
                return;
            }

            const manualForm = getManualInlineForm(target);
            if (manualForm) {
                markFormDirty(manualForm);
                return;
            }

            if (target.matches && target.matches('input[name="patient_dni"]') && target.form) {
                markFormDirty(target.form);
                return;
            }

            const submitField = target.closest("[data-inline-submit]");
            if (submitField && submitField.form) {
                markFormDirty(submitField.form);
            }

            const inlineForm = target.closest("form[data-inline-form]");
            if (inlineForm) {
                if (isManualInlineForm(inlineForm)) {
                    markFormDirty(inlineForm);
                    return;
                }
                const firstField = inlineForm.querySelector("input, select, textarea");
                if (firstField === target) {
                    markFormDirty(inlineForm);
                    if (!isDniForm(inlineForm)) {
                        scheduleInlineSubmit(inlineForm, 500);
                    }
                }
            }
        }

        function handleDelegatedChange(event) {
            const target = event.target;
            if (!target || !target.closest) return;

            const navTarget = target.closest("[data-nav]");
            if (navTarget && target.tagName === "SELECT") {
                window.setTimeout(() => focusNext(navTarget), 0);
            }

            const manualForm = getManualInlineForm(target);
            if (manualForm) {
                markFormDirty(manualForm);
                return;
            }

            if (target.matches && target.matches("[data-study-select]")) {
                const row = target.closest("tr");
                const previousValue = target.dataset.originalValue || "";
                const nextValue = target.value;
                const hasCycleData = row && row.dataset.hasCycleData === "1";
                if (
                    previousValue === "Ciclometria" &&
                    nextValue === "Espirometria" &&
                    hasCycleData
                ) {
                    const confirmed = window.confirm("Esta atencion ya tiene datos de post caminata. Seguro que queres cambiarla a Espirometria?");
                    if (!confirmed) {
                        target.value = previousValue;
                        clearFormDirty(target.form);
                        return;
                    }
                }
                markFormDirty(target.form);
                if (target.form) {
                    submitInlineForm(target.form).catch((error) => console.error(error));
                }
                return;
            }

            const submitField = target.closest("[data-inline-submit]");
            if (submitField) {
                if (submitField.form) {
                    markFormDirty(submitField.form);
                    submitInlineForm(submitField.form).catch((error) => console.error(error));
                }
                return;
            }

            if (target.matches && target.matches('input[name="patient_dni"]') && target.form) {
                markFormDirty(target.form);
                return;
            }

            const inlineForm = target.closest("form[data-inline-form]");
            if (inlineForm) {
                const firstField = inlineForm.querySelector("input, select, textarea");
                if (firstField === target) {
                    markFormDirty(inlineForm);
                }
            }
        }

        function handleDelegatedBlur(event) {
            const target = event.target;
            if (!target || !target.matches) return;

            if (isPhysicianSearchInput(target)) {
                window.setTimeout(() => hidePhysicianSuggestions(target), 120);
                return;
            }

            if (target.matches('input[name="patient_dni"]')) {
                if (target.form && target.form.dataset.dirty === "1") {
                    submitInlineForm(target.form).catch((error) => console.error(error));
                }
                return;
            }

            if (target.matches("[data-inline-submit]") && target.tagName !== "SELECT") {
                if (target.form && !getManualInlineForm(target)) {
                    submitInlineForm(target.form).catch((error) => console.error(error));
                }
            }
        }

        function handleDelegatedFocusIn(event) {
            const target = event.target;
            if (isPhysicianSearchInput(target)) {
                renderPhysicianSuggestions(target);
            }
        }

        function handleDelegatedMousedown(event) {
            const target = event.target;
            if (target && target.closest && target.closest(".physician-suggestion")) {
                event.preventDefault();
            }
        }

        function handleDelegatedClick(event) {
            const target = event.target;
            if (!target || !target.closest) return;

            const suggestionButton = target.closest(".physician-suggestion");
            if (suggestionButton) {
                const wrap = suggestionButton.closest(".physician-search-wrap");
                const input = wrap ? wrap.querySelector("[data-physician-search], [data-quick-physician-search]") : null;
                const context = getPhysicianSearchContext(input);
                if (context) {
                    choosePhysicianSuggestion(context.input, context.hidden, {
                        name: suggestionButton.dataset.suggestionName || suggestionButton.textContent || "",
                        id: suggestionButton.dataset.suggestionId || ""
                    });
                }
                return;
            }

            const openButton = target.closest("[data-inline-open]");
            if (openButton) {
                const container = openButton.closest("[data-inline-edit]");
                const form = container ? container.querySelector("[data-inline-form]") : null;
                const input = form ? form.querySelector("input[name='patient_dni']") : null;
                if (container && form && input) {
                    container.classList.add("editing");
                    input.focus();
                    input.select();
                }
                return;
            }

            const vitalsButton = target.closest("[data-save-vitals-group]");
            if (vitalsButton) {
                if (vitalsButton.dataset.saving === "1") return;
                const originalLabel = vitalsButton.textContent;
                vitalsButton.dataset.saving = "1";
                vitalsButton.disabled = true;
                vitalsButton.textContent = "Guardando...";
                submitVitalsGroup(vitalsButton).catch((error) => {
                    console.error(error);
                }).finally(() => {
                    vitalsButton.dataset.saving = "0";
                    vitalsButton.disabled = false;
                    vitalsButton.textContent = originalLabel;
                });
            }
        }

        function handleDelegatedSubmit(event) {
            const form = event.target;
            if (!form || !form.matches) return;

            if (form.matches("form[data-inline-ajax]")) {
                event.preventDefault();
                const button = form.dataset.vitalsBatch === "1" ? form.querySelector('button[type="submit"]') : null;
                const originalLabel = button ? button.textContent : "";
                if (button) {
                    button.disabled = true;
                    button.textContent = "Guardando...";
                }
                submitInlineForm(form).then(() => {
                    if (button) button.textContent = "Guardado";
                }).catch((error) => {
                    if (button) {
                        button.textContent = error.message || "Error";
                        button.title = error.message || "No se pudo guardar";
                    }
                }).finally(() => {
                    if (!button) return;
                    window.setTimeout(() => {
                        button.disabled = false;
                        button.textContent = originalLabel;
                    }, 900);
                });
                return;
            }

            if (form.matches("form[data-report-form]")) {
                event.preventDefault();
                const row = form.closest("tr");
                const help = row ? row.querySelector("[data-report-help]") : null;
                if (help) {
                    help.textContent = "Generando...";
                }
                submitReportForm(form).catch((error) => {
                    console.error(error);
                });
            }
        }

        document.addEventListener("keydown", handleDelegatedKeydown);
        document.addEventListener("input", handleDelegatedInput);
        document.addEventListener("change", handleDelegatedChange);
        document.addEventListener("blur", handleDelegatedBlur, true);
        document.addEventListener("focusin", handleDelegatedFocusIn);
        document.addEventListener("mousedown", handleDelegatedMousedown);
        document.addEventListener("click", handleDelegatedClick);
        document.addEventListener("submit", handleDelegatedSubmit);

        window.addEventListener("beforeunload", () => {
            activeRequests.clear();
        });
        window.espiroModernDashboardReady = true;
    })();
