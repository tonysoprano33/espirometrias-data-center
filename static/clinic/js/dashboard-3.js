(function () {
        var dashboardConfig = window.ESPIRO_DASHBOARD_CONFIG || {};
        var dashboardConfigElement = document.getElementById ? document.getElementById("dashboard-config") : null;
        if (dashboardConfigElement && dashboardConfigElement.dataset) {
            if (!dashboardConfig.stateUrl) dashboardConfig.stateUrl = dashboardConfigElement.dataset.stateUrl || "";
            if (!dashboardConfig.screenshotInputId) dashboardConfig.screenshotInputId = dashboardConfigElement.dataset.screenshotInputId || "";
            if (!dashboardConfig.rawTextInputId) dashboardConfig.rawTextInputId = dashboardConfigElement.dataset.rawTextInputId || "";
            if (!dashboardConfig.ocrInputId) dashboardConfig.ocrInputId = dashboardConfigElement.dataset.ocrInputId || "";
        }
        var stateUrl = dashboardConfig.stateUrl || "";
        function addEvent(element, eventName, handler, capture) {
            if (!element) return;
            if (element.addEventListener) {
                element.addEventListener(eventName, handler, !!capture);
            } else if (element.attachEvent) {
                element.attachEvent("on" + eventName, handler);
            }
        }

        function stopEvent(event) {
            event = event || window.event;
            if (event.preventDefault) event.preventDefault();
            event.returnValue = false;
            if (event.stopImmediatePropagation) event.stopImmediatePropagation();
            if (event.stopPropagation) event.stopPropagation();
            event.cancelBubble = true;
            return false;
        }

        function hasAttr(element, attrName) {
            return element && element.nodeType === 1 && element.getAttribute(attrName) !== null;
        }

        function closestAttr(element, attrName) {
            while (element && element.nodeType === 1) {
                if (hasAttr(element, attrName)) return element;
                element = element.parentNode;
            }
            return null;
        }

        function closestTag(element, tagName) {
            tagName = String(tagName || "").toUpperCase();
            while (element && element.nodeType === 1) {
                if (element.tagName === tagName) return element;
                element = element.parentNode;
            }
            return null;
        }

        function escapeHtml(value) {
            return String(value === null || typeof value === "undefined" ? "" : value)
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;");
        }

        function addClass(element, className) {
            if (!element) return;
            if ((" " + element.className + " ").indexOf(" " + className + " ") === -1) {
                element.className = (element.className ? element.className + " " : "") + className;
            }
        }

        function removeClass(element, className) {
            if (!element) return;
            element.className = (" " + element.className + " ").replace(" " + className + " ", " ");
            element.className = element.className.replace(/^\s+|\s+$/g, "");
        }

        function findRowById(encounterId) {
            var rows = document.querySelectorAll ? document.querySelectorAll("[data-encounter-row]") : [];
            var i;
            for (i = 0; i < rows.length; i += 1) {
                if (String(rows[i].getAttribute("data-encounter-id")) === String(encounterId)) {
                    return rows[i];
                }
            }
            return null;
        }

        function getPrimaryField(form) {
            if (!form || !form.querySelector) return null;
            return form.querySelector('input[name="value"], select[name="value"], textarea[name="value"], input[name="patient_dni"]');
        }

        function getCurrentValue(form) {
            var field = getPrimaryField(form);
            if (!field) return "";
            if (field.type === "checkbox") return field.checked ? "1" : "0";
            return String(field.value || "");
        }

        function isDniFormOld(form) {
            return !!(form && form.querySelector && form.querySelector('input[name="patient_dni"]'));
        }

        function findInlineForm(row, fieldName) {
            if (!row) return null;
            var forms = row.getElementsByTagName("form");
            var i;
            var hidden;
            var name;
            for (i = 0; i < forms.length; i += 1) {
                hidden = forms[i].querySelector ? forms[i].querySelector('input[name="field_name"]') : null;
                name = hidden ? hidden.value : forms[i].getAttribute("data-inline-field-name");
                if (name === fieldName) return forms[i];
            }
            return null;
        }

        function setInlineValue(row, fieldName, value) {
            var form = findInlineForm(row, fieldName);
            var field = getPrimaryField(form);
            var editedAt;
            if (!field || document.activeElement === field) return;
            editedAt = field.getAttribute("data-last-local-edit");
            if (form && form.getAttribute("data-dirty") === "1") return;
            if (form && form.getAttribute("data-vital-saving") === "1") return;
            if (editedAt && new Date().getTime() - Number(editedAt) < 6000) return;
            if (fieldName === "referring_physician") {
                var hidden = form && form.querySelector ? form.querySelector("[data-physician-id]") : null;
                if (hidden) hidden.value = value || "";
                if (field && row && row._lastPayload && row._lastPayload.referring_physician_display) {
                    field.value = row._lastPayload.referring_physician_display;
                }
                return;
            }
            field.value = value || "";
        }

        function setDniValue(row, payload, forceClose) {
            var editBox = row && row.querySelector ? row.querySelector("[data-inline-edit]") : null;
            var display = editBox && editBox.querySelector ? editBox.querySelector("[data-inline-open]") : null;
            var input = editBox && editBox.querySelector ? editBox.querySelector('input[name="patient_dni"]') : null;
            var chip = row && row.querySelector ? row.querySelector("[data-patient-dni-chip]") : null;
            var editing = editBox && (" " + editBox.className + " ").indexOf(" editing ") !== -1;
            if (!forceClose && input && (document.activeElement === input || editing)) return;
            if (display && payload.patient_dni_display) display.innerHTML = escapeHtml(payload.patient_dni_display);
            if (chip) chip.innerHTML = escapeHtml(payload.patient_dni_display || "Sin DNI");
            if (input) input.value = payload.patient_dni || "";
            if (editBox) removeClass(editBox, "editing");
        }

        function updatePostFields(row, studyType) {
            var postFields;
            var postPlaceholder;
            var isCyclometry;
            if (!row) return;
            if (studyType) row.setAttribute("data-study-type", studyType);
            postFields = row.querySelector ? row.querySelector("[data-post-fields]") : null;
            postPlaceholder = row.querySelector ? row.querySelector("[data-post-placeholder]") : null;
            isCyclometry = (row.getAttribute("data-study-type") === "Ciclometria");
            if (postFields) postFields.hidden = !isCyclometry;
            if (postPlaceholder) postPlaceholder.hidden = isCyclometry;
        }

        function updateAttendance(row, payload) {
            var button = row && row.querySelector ? row.querySelector("[data-attendance-button]") : null;
            if (!button || !payload.attendance_label) return;
            button.innerHTML = escapeHtml(payload.attendance_label);
            removeClass(button, "attended");
            removeClass(button, "no-show");
            if (payload.attended) addClass(button, "attended");
            if (payload.no_show) addClass(button, "no-show");
        }

        function updateWaitingElapsed(row, payload) {
            var elapsed = row && row.querySelector ? row.querySelector("[data-waiting-elapsed]") : null;
            var label;
            if (!elapsed) return;
            label = payload.waiting_elapsed_label || "";
            elapsed.innerHTML = escapeHtml(label);
            elapsed.hidden = !label;
        }

        function updateBronchodilatorReminder(row, payload) {
            var reminder = row && row.querySelector ? row.querySelector("[data-bronchodilator-reminder]") : null;
            var label;
            var start;
            if (!reminder || typeof payload.bronchodilator_timer_active === "undefined") return;
            label = reminder.querySelector("[data-bronchodilator-label]");
            start = reminder.querySelector("[data-bronchodilator-start]");
            if (payload.bronchodilator_timer_active) addClass(reminder, "is-active");
            else removeClass(reminder, "is-active");
            if (payload.bronchodilator_timer_ready) addClass(reminder, "is-ready");
            else removeClass(reminder, "is-ready");
            reminder.setAttribute("data-bronchodilator-due-at", payload.bronchodilator_timer_due_at || "");
            if (label) {
                label.innerHTML = escapeHtml(payload.bronchodilator_timer_label || "");
                label.hidden = !payload.bronchodilator_timer_active;
            }
            if (start) start.innerHTML = "Bronco";
        }

        function refreshBronchodilatorTimers() {
            var reminders = document.querySelectorAll ? document.querySelectorAll("[data-bronchodilator-reminder]") : [];
            var i;
            for (i = 0; i < reminders.length; i += 1) {
                var reminder = reminders[i];
                var label = reminder.querySelector ? reminder.querySelector("[data-bronchodilator-label]") : null;
                var dueAt = reminder.getAttribute("data-bronchodilator-due-at") || "";
                var dueMilliseconds = dueAt ? new Date(dueAt).getTime() : NaN;
                if (!label || isNaN(dueMilliseconds)) continue;
                var waitMinutes = Number(reminder.getAttribute("data-bronchodilator-wait-minutes"));
                var remainingMinutes = Math.max(0, Math.ceil((dueMilliseconds - Date.now()) / 60000));
                var elapsedMinutes = Math.max(0, waitMinutes - remainingMinutes);
                var ready = remainingMinutes === 0;
                var timerLabel = elapsedMinutes + " min" + (ready ? " (listo)" : "");
                if (label.textContent !== timerLabel) label.textContent = timerLabel;
                label.hidden = false;
                if (ready) addClass(reminder, "is-ready");
                else removeClass(reminder, "is-ready");
            }
        }

        refreshBronchodilatorTimers();
        window.setInterval(refreshBronchodilatorTimers, 1000);

        function getRowEncounterTime(row) {
            var value = row ? String(row.getAttribute("data-encounter-time") || "").trim() : "";
            return value || "99:99";
        }

        function getRowAttendedAt(row) {
            return row ? String(row.getAttribute("data-attended-at") || "").trim() : "";
        }

        function reorderAgendaRows() {
            var tbody = document.querySelector ? document.querySelector(".table tbody") : null;
            var rows;
            var ordered;
            var i;
            if (!tbody || !tbody.querySelectorAll) return;
            rows = Array.prototype.slice.call(tbody.querySelectorAll("[data-encounter-row]"));
            if (!rows.length) return;
            ordered = rows.sort(function (a, b) {
                var aAttended = a.getAttribute("data-attended") === "1";
                var bAttended = b.getAttribute("data-attended") === "1";
                var aAttendedAt = getRowAttendedAt(a);
                var bAttendedAt = getRowAttendedAt(b);
                var aTime = getRowEncounterTime(a);
                var bTime = getRowEncounterTime(b);
                var aId = Number(a.getAttribute("data-encounter-id") || "0");
                var bId = Number(b.getAttribute("data-encounter-id") || "0");

                if (aAttended !== bAttended) return aAttended ? -1 : 1;
                if (aAttended && bAttended && aAttendedAt !== bAttendedAt) {
                    return aAttendedAt < bAttendedAt ? -1 : 1;
                }
                if (aTime !== bTime) return aTime < bTime ? -1 : 1;
                return aId - bId;
            });
            for (i = 0; i < ordered.length; i += 1) {
                tbody.appendChild(ordered[i]);
            }
        }

        function updateReport(row, payload) {
            var button = row && row.querySelector ? row.querySelector("[data-report-button]") : null;
            var help = row && row.querySelector ? row.querySelector("[data-report-help]") : null;
            var links = row && row.querySelector ? row.querySelector("[data-report-links]") : null;
            var htmlParts;

            if (button && payload.report_button_label) button.innerHTML = escapeHtml(payload.report_button_label);
            if (button && typeof payload.can_generate_report !== "undefined") {
                button.disabled = !payload.can_generate_report;
                if (payload.report_block_reason) {
                    button.setAttribute("title", payload.report_block_reason);
                } else if (payload.inconsistency_message) {
                    button.setAttribute("title", payload.inconsistency_message);
                } else {
                    button.removeAttribute("title");
                }
            }
            if (help) help.innerHTML = escapeHtml(payload.report_block_reason || payload.inconsistency_message || payload.message || "");
            if (!links) return;
            if (payload.has_generated_reports) {
                htmlParts = [];
                if (payload.complete_report_url) {
                    htmlParts.push('<div><a href="' + escapeHtml(payload.complete_report_url) + '" target="_blank" rel="noopener">Abrir completo</a></div>');
                } else if (payload.latest_report_url) {
                    htmlParts.push('<div><a href="' + escapeHtml(payload.latest_report_url) + '" target="_blank" rel="noopener">Abrir informe</a></div>');
                }
                if (payload.mutual_report_url) {
                    htmlParts.push('<div><a href="' + escapeHtml(payload.mutual_report_url) + '" target="_blank" rel="noopener">Abrir mutual</a></div>');
                }
                htmlParts.push('<div><a href="' + escapeHtml(payload.detail_url || "#") + '">Ver archivos</a></div>');
                links.innerHTML = htmlParts.join("");
            } else {
                links.innerHTML = '<div class="muted text-xs">Todavia sin informe.</div>';
            }
            var printLink = row && row.querySelector ? row.querySelector("[data-print-link]") : null;
            if (printLink) {
                if (payload.can_print_result) {
                    printLink.innerHTML = '<a class="button" href="' + escapeHtml(payload.print_url || "#") + '" target="_blank" rel="noopener">Imprimir</a>';
                } else {
                    printLink.innerHTML = '<span class="agenda-print-unavailable" title="' + escapeHtml(payload.print_block_reason || "") + '">Imprimir no disponible</span>';
                }
            }
        }

        function refreshAgendaAttendanceSummary() {
            var rows = document.querySelectorAll ? document.querySelectorAll("[data-encounter-row]") : [];
            var counts = { total: rows.length, attended: 0, no_show: 0, waiting: 0 };
            var i;
            var button;
            var keys = ["total", "attended", "no_show", "waiting"];
            for (i = 0; i < rows.length; i += 1) {
                button = rows[i].querySelector ? rows[i].querySelector("[data-attendance-button]") : null;
                if (button && button.classList.contains("attended")) {
                    counts.attended += 1;
                } else if (button && button.classList.contains("no-show")) {
                    counts.no_show += 1;
                } else {
                    counts.waiting += 1;
                }
            }
            for (i = 0; i < keys.length; i += 1) {
                var target = document.querySelector ? document.querySelector('[data-agenda-count="' + keys[i] + '"]') : null;
                if (target) target.textContent = String(counts[keys[i]]);
            }
        }

        function updateRow(row, payload, options) {
            var statusCell;
            var historyLink;
            var activeElement;
            var keepFocus;
            var rowTop;
            var nextTop;
            options = options || {};
            if (!row || !payload) return;
            if (typeof payload.attended !== "undefined") {
                row.setAttribute("data-attended", payload.attended ? "1" : "0");
            }
            if (payload.status_css_class) {
                row.setAttribute("data-status-class", payload.status_css_class);
            }
            if (payload.status) {
                row.setAttribute("data-status-text", payload.status);
            }
            if (payload.review_visual_state) {
                row.setAttribute("data-review-state", payload.review_visual_state);
            }
            row.setAttribute("data-attended-at", payload.attended_at || "");
            row.setAttribute("data-encounter-time", payload.encounter_time || "");
            activeElement = document.activeElement;
            keepFocus = !!(activeElement && row.contains && row.contains(activeElement) && activeElement.focus);
            rowTop = row.getBoundingClientRect ? row.getBoundingClientRect().top : 0;

            statusCell = row.querySelector ? row.querySelector("[data-status-label]") : null;
            if (statusCell && payload.status) {
                statusCell.innerHTML = '<span class="status-badge ' + escapeHtml(payload.status_css_class || "neutral") + '">' + escapeHtml(payload.status) + '</span>';
            }

            if (payload.study_type) updatePostFields(row, payload.study_type);
            if (typeof payload.has_cycle_data !== "undefined") {
                row.setAttribute("data-has-cycle-data", payload.has_cycle_data ? "1" : "0");
            }

            setInlineValue(row, "patient_name", payload.patient_name);
            row._lastPayload = payload;
            setInlineValue(row, "encounter_time", payload.encounter_time);
            setInlineValue(row, "study_type", payload.study_type);
            setInlineValue(row, "coverage_type", payload.coverage_type);
            setInlineValue(row, "referring_physician", payload.referring_physician);
            setInlineValue(row, "respiratory_result", payload.result_code);
            setInlineValue(row, "so2_rest", payload.so2_rest);
            setInlineValue(row, "fc_rest", payload.fc_rest);
            setInlineValue(row, "so2_post", payload.so2_post);
            setInlineValue(row, "fc_post", payload.fc_post);
            setDniValue(row, payload);
            updateAttendance(row, payload);
            updateWaitingElapsed(row, payload);
            updateBronchodilatorReminder(row, payload);
            refreshAgendaAttendanceSummary();
            updateReport(row, payload);
            if (window.espiroAgendaCollapse && typeof window.espiroAgendaCollapse.syncRow === "function") {
                window.espiroAgendaCollapse.syncRow(row);
            }
            if (!options.skipReorder) reorderAgendaRows();
            nextTop = row.getBoundingClientRect ? row.getBoundingClientRect().top : rowTop;
            if (keepFocus) {
                try {
                    activeElement.focus({ preventScroll: true });
                } catch (error) {
                    try {
                        activeElement.focus();
                    } catch (focusError) {}
                }
            }
            if (!options.preserveViewport && window.scrollBy && nextTop !== rowTop) {
                window.scrollBy(0, nextTop - rowTop);
            }

            historyLink = row.querySelector ? row.querySelector("[data-history-link]") : null;
            if (historyLink && payload.patient_url) historyLink.setAttribute("href", payload.patient_url);
        }

        function ensureEmptyAgendaRow() {
            var tbody = document.querySelector ? document.querySelector(".table tbody") : null;
            var rows;
            var emptyRow;
            if (!tbody) return;
            rows = tbody.querySelectorAll ? tbody.querySelectorAll("[data-encounter-row]") : [];
            if (rows.length > 0) return;
            emptyRow = document.createElement("tr");
            emptyRow.innerHTML = '<td colspan="13">Todavia no hay pacientes cargados para hoy.</td>';
            tbody.appendChild(emptyRow);
        }

        function removeAgendaRow(row) {
            var tbody;
            var i;
            var rows;
            if (!row || !row.parentNode) return;
            tbody = row.parentNode;
            row.parentNode.removeChild(row);
            rows = tbody.querySelectorAll ? tbody.querySelectorAll("tr") : [];
            for (i = rows.length - 1; i >= 0; i -= 1) {
                if (!hasAttr(rows[i], "data-encounter-row")) {
                    tbody.removeChild(rows[i]);
                }
            }
            ensureEmptyAgendaRow();
        }

        function setSavingState(form, state) {
            var field = getPrimaryField(form);
            if (!field) return;
            removeClass(field, "is-saving");
            removeClass(field, "is-saved");
            removeClass(field, "is-error");
            if (state) addClass(field, "is-" + state);
        }

        function postForm(form, onDone, onFail) {
            var xhr;
            var data;
            if (!form || !window.XMLHttpRequest || !window.FormData) {
                if (form) form.submit();
                return;
            }
            try {
                data = window.espiroBuildInlineFormData ? window.espiroBuildInlineFormData(form) : new FormData(form);
            } catch (error) {
                form.submit();
                return;
            }
            xhr = new XMLHttpRequest();
            xhr.open("POST", form.getAttribute("action") || window.location.href, true);
            xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
            xhr.setRequestHeader("X-CSRFToken", window.espiroGetCsrfToken ? window.espiroGetCsrfToken() : "");
            xhr.onreadystatechange = function () {
                var payload = {};
                if (xhr.readyState !== 4) return;
                try {
                    payload = JSON.parse(xhr.responseText || "{}");
                } catch (error) {
                    payload = {};
                }
                if (xhr.status >= 200 && xhr.status < 300 && payload.ok !== false) {
                    if (onDone) onDone(payload);
                } else if (onFail) {
                    onFail(payload);
                }
            };
            xhr.send(data);
        }

        function submitInlineForm(form, onDone) {
            var row = form ? closestAttr(form, "data-encounter-row") : null;
            var submittedValue = getCurrentValue(form);
            if (!form) return;
            setSavingState(form, "saving");
            postForm(
                form,
                function (payload) {
                    updateRow(row, payload);
                    if (isDniFormOld(form) && getCurrentValue(form) === submittedValue) {
                        setDniValue(row, payload, true);
                    }
                    setSavingState(form, "saved");
                    form.setAttribute("data-dirty", "0");
                    window.setTimeout(function () { setSavingState(form, ""); }, 700);
                    if (onDone) onDone(payload);
                },
                function (payload) {
                    updateRow(row, payload);
                    setSavingState(form, "error");
                    if (onDone) onDone(payload);
                }
            );
        }

        function collectInlineForms(row) {
            var forms = row ? row.querySelectorAll("form[data-inline-ajax]") : [];
            var list = [];
            var i;
            for (i = 0; i < forms.length; i += 1) {
                if (!hasAttr(forms[i], "data-attendance-form") && !hasAttr(forms[i], "data-physician-form") && forms[i].getAttribute("data-dirty") === "1") {
                    list.push(forms[i]);
                }
            }
            return list;
        }

        function submitFormsInOrder(forms, index, done) {
            if (!forms || index >= forms.length) {
                done();
                return;
            }
            submitInlineForm(forms[index], function () {
                submitFormsInOrder(forms, index + 1, done);
            });
        }

        function handleAttendanceClick(event) {
            var target = event.target || event.srcElement;
            var button = closestAttr(target, "data-attendance-button");
            var form;
            var row;
            var oldLabel;
            if (!button) return;
            stopEvent(event);
            form = button.form || closestTag(button, "form");
            row = closestAttr(button, "data-encounter-row");
            if (!form || form.getAttribute("data-live-saving") === "1") return false;
            form.setAttribute("data-live-saving", "1");
            oldLabel = button.innerHTML;
            button.disabled = true;
            button.innerHTML = "Guardando...";
            postForm(
                form,
                function (payload) {
                    updateRow(row, payload);
                    button.disabled = false;
                    form.setAttribute("data-live-saving", "0");
                },
                function (payload) {
                    updateRow(row, payload);
                    button.innerHTML = oldLabel;
                    button.disabled = false;
                    form.setAttribute("data-live-saving", "0");
                }
            );
            return false;
        }

        function submitBronchodilatorTimer(form, action) {
            var row = closestAttr(form, "data-encounter-row");
            var hiddenAction = form.querySelector ? form.querySelector('input[name="action"]') : null;
            var start = form.querySelector ? form.querySelector("[data-bronchodilator-start]") : null;
            var clear = form.querySelector ? form.querySelector("[data-bronchodilator-clear]") : null;
            var previousAction = form.getAttribute("data-inline-action") || (hiddenAction ? hiddenAction.value : "start_bronchodilator_timer");
            if (!form || form.getAttribute("data-live-saving") === "1") return;
            form.setAttribute("data-inline-action", action || "start_bronchodilator_timer");
            if (hiddenAction) hiddenAction.value = action || "start_bronchodilator_timer";
            form.setAttribute("data-live-saving", "1");
            if (start) start.disabled = true;
            if (clear) clear.disabled = true;
            postForm(
                form,
                function (payload) {
                    updateRow(row, payload);
                    form.setAttribute("data-live-saving", "0");
                    form.setAttribute("data-inline-action", previousAction || "start_bronchodilator_timer");
                    if (start) start.disabled = false;
                    if (clear) clear.disabled = false;
                    if (hiddenAction) hiddenAction.value = previousAction || "start_bronchodilator_timer";
                },
                function () {
                    form.setAttribute("data-live-saving", "0");
                    form.setAttribute("data-inline-action", previousAction || "start_bronchodilator_timer");
                    if (start) start.disabled = false;
                    if (clear) clear.disabled = false;
                    if (hiddenAction) hiddenAction.value = previousAction || "start_bronchodilator_timer";
                }
            );
        }

        function handleBronchodilatorSubmit(event) {
            var form = event.target || event.srcElement;
            if (!hasAttr(form, "data-bronchodilator-timer-form")) return;
            stopEvent(event);
            submitBronchodilatorTimer(form, "start_bronchodilator_timer");
            return false;
        }

        function handleBronchodilatorClear(event) {
            var target = event.target || event.srcElement;
            var button = closestAttr(target, "data-bronchodilator-clear");
            var form;
            if (!button) return;
            stopEvent(event);
            form = button.form || closestTag(button, "form");
            if (form) submitBronchodilatorTimer(form, "clear_bronchodilator_timer");
            return false;
        }

        function handleReportSubmit(event) {
            var form = event.target || event.srcElement;
            var row;
            var button;
            var help;
            var confirmField;
            if (!hasAttr(form, "data-report-form")) return;
            stopEvent(event);
            row = closestAttr(form, "data-encounter-row");
            button = form.querySelector ? form.querySelector("[data-report-button]") : null;
            help = row && row.querySelector ? row.querySelector("[data-report-help]") : null;
            confirmField = form.querySelector ? form.querySelector("[data-confirm-inconsistencies]") : null;
            if (button && button.disabled) return false;
            if (confirmField) confirmField.value = "0";
            if (button) {
                button.disabled = true;
                button.setAttribute("data-old-label", button.innerHTML);
                button.innerHTML = "Generando...";
            }
            if (help) help.innerHTML = "Guardando datos y generando...";
            submitFormsInOrder(collectInlineForms(row), 0, function () {
                postForm(
                    form,
                    function (payload) {
                        updateRow(row, payload);
                    },
                    function (payload) {
                        if (payload && payload.requires_confirmation && window.confirm) {
                            if (window.confirm(payload.message + "\n\n¿Querés generar el informe igual?")) {
                                if (confirmField) confirmField.value = "1";
                                postForm(
                                    form,
                                    function (confirmPayload) {
                                        updateRow(row, confirmPayload);
                                    },
                                    function (confirmPayload) {
                                        updateRow(row, confirmPayload);
                                    }
                                );
                                return;
                            }
                        }
                        updateRow(row, payload);
                        if (button) {
                            button.innerHTML = button.getAttribute("data-old-label") || "Generar informe";
                            button.disabled = false;
                        }
                    }
                );
            });
            return false;
        }

        function handleDeleteSubmit(event) {
            var form = event.target || event.srcElement;
            var row;
            var button;
            if (!hasAttr(form, "data-delete-form")) return;
            stopEvent(event);
            row = closestAttr(form, "data-encounter-row");
            button = form.querySelector ? form.querySelector("[data-delete-button]") : null;
            if (!window.confirm || !window.confirm("¿Eliminar este paciente agendado?")) return false;
            if (button) {
                button.disabled = true;
                button.innerHTML = "Eliminando...";
            }
            postForm(
                form,
                function (payload) {
                    if (payload && payload.deleted) {
                        removeAgendaRow(row);
                    }
                },
                function () {
                    if (button) {
                        button.disabled = false;
                        button.innerHTML = "Eliminar";
                    }
                }
            );
            return false;
        }

        function installOldBrowserInlineFallback() {
            var forms = document.querySelectorAll ? document.querySelectorAll("form[data-inline-ajax]") : [];
            var manualForms = document.querySelectorAll ? document.querySelectorAll("form[data-manual-inline-save='1']") : [];
            var fields = document.querySelectorAll ? document.querySelectorAll("[data-inline-submit]") : [];
            var openers = document.querySelectorAll ? document.querySelectorAll("[data-inline-open]") : [];
            var dniInputs = document.querySelectorAll ? document.querySelectorAll("[data-inline-edit] input[name='patient_dni']") : [];
            var i;

            for (i = 0; i < forms.length; i += 1) {
                forms[i].setAttribute("data-dirty", "0");
                addEvent(forms[i], "submit", function (event) {
                    if ((event.target || event.srcElement).getAttribute && (event.target || event.srcElement).getAttribute("data-physician-form") !== null) {
                        stopEvent(event);
                        return false;
                    }
                    if ((event.target || event.srcElement).getAttribute && (event.target || event.srcElement).getAttribute("data-manual-inline-save") === "1") {
                        stopEvent(event);
                        return false;
                    }
                    stopEvent(event);
                    submitInlineForm(event.target || event.srcElement);
                    return false;
                });
            }
            for (i = 0; i < manualForms.length; i += 1) {
                (function (manualForm) {
                    var manualFields = manualForm.querySelectorAll ? manualForm.querySelectorAll("input, select, textarea") : [];
                    var j;
                    for (j = 0; j < manualFields.length; j += 1) {
                        addEvent(manualFields[j], "input", function () {
                            manualForm.setAttribute("data-dirty", "1");
                        });
                        addEvent(manualFields[j], "change", function () {
                            manualForm.setAttribute("data-dirty", "1");
                        });
                        addEvent(manualFields[j], "keydown", function (event) {
                            event = event || window.event;
                            if (event.keyCode === 13) {
                                stopEvent(event);
                            }
                        });
                    }
                })(manualForms[i]);
            }
            for (i = 0; i < fields.length; i += 1) {
                addEvent(fields[i], "change", function (event) {
                    var field = event.target || event.srcElement;
                    if (field.form) submitInlineForm(field.form);
                });
                addEvent(fields[i], "blur", function (event) {
                    var field = event.target || event.srcElement;
                    if (field.form) submitInlineForm(field.form);
                });
                addEvent(fields[i], "keydown", function (event) {
                    event = event || window.event;
                    if (event.keyCode === 13) {
                        stopEvent(event);
                        if ((event.target || event.srcElement).form) submitInlineForm((event.target || event.srcElement).form);
                    }
                });
            }
            for (i = 0; i < openers.length; i += 1) {
                addEvent(openers[i], "click", function (event) {
                    var box = closestAttr(event.target || event.srcElement, "data-inline-edit");
                    var input = box && box.querySelector ? box.querySelector("input") : null;
                    if (box) addClass(box, "editing");
                    if (input) {
                        input.focus();
                        if (input.select) input.select();
                    }
                });
            }
            for (i = 0; i < dniInputs.length; i += 1) {
                addEvent(dniInputs[i], "change", function (event) {
                    var input = event.target || event.srcElement;
                    if (input.form) submitInlineForm(input.form);
                });
                addEvent(dniInputs[i], "keydown", function (event) {
                    event = event || window.event;
                    if (event.keyCode === 13) {
                        stopEvent(event);
                        if ((event.target || event.srcElement).form) submitInlineForm((event.target || event.srcElement).form);
                    }
                });
            }
        }

        function getFieldName(form) {
            var input = form && form.querySelector ? form.querySelector('input[name="field_name"]') : null;
            if (input) return input.value;
            return form && form.getAttribute ? String(form.getAttribute("data-inline-field-name") || "") : "";
        }

        function isVitalField(field) {
            var fieldName = getFieldName(field ? field.form : null);
            return fieldName === "so2_rest" || fieldName === "fc_rest" || fieldName === "so2_post" || fieldName === "fc_post";
        }

        function markLocalEdit(field) {
            if (!field || !field.form) return;
            field.setAttribute("data-last-local-edit", String(new Date().getTime()));
            field.form.setAttribute("data-dirty", "1");
        }

        function stopBubbleOnly(event) {
            event = event || window.event;
            if (event.stopImmediatePropagation) event.stopImmediatePropagation();
            if (event.stopPropagation) event.stopPropagation();
            event.cancelBubble = true;
        }

        function scheduleVitalSubmit(field, delay) {
            var form;
            if (!field || !field.form || !isVitalField(field)) return;
            if (field.form.getAttribute && field.form.getAttribute("data-vitals-batch") === "1") return;
            if (field.form && field.form.getAttribute && field.form.getAttribute("data-manual-inline-save") === "1") return;
            form = field.form;
            markLocalEdit(field);
            if (form._vitalTimer) window.clearTimeout(form._vitalTimer);
            form._vitalTimer = window.setTimeout(function () {
                form._vitalTimer = null;
                form.setAttribute("data-vital-saving", "1");
                submitInlineForm(form, function () {
                    form.setAttribute("data-vital-saving", "0");
                });
            }, delay);
        }

        function handleVitalFieldEvent(event) {
            var field = event.target || event.srcElement;
            var className;
            if (!field || !field.form) return;
            className = " " + String(field.className || "") + " ";
            if (className.indexOf(" so2-input ") === -1 && className.indexOf(" fc-input ") === -1) return;
            if (!isVitalField(field)) return;
            if (field.form.getAttribute && field.form.getAttribute("data-vitals-batch") === "1") return;
            if (field.form.getAttribute && field.form.getAttribute("data-manual-inline-save") === "1") return;
            if (event.type === "change") stopBubbleOnly(event);
            scheduleVitalSubmit(field, 10);
        }

        function installVitalAutosave() {
            if (window.espiroModernDashboardReady) {
                addEvent(document, "change", handleVitalFieldEvent, true);
                addEvent(document, "blur", handleVitalFieldEvent, true);
                return;
            }
            var fields = document.querySelectorAll ? document.querySelectorAll(".so2-input, .fc-input") : [];
            var i;
            for (i = 0; i < fields.length; i += 1) {
                addEvent(fields[i], "change", handleVitalFieldEvent, true);
                addEvent(fields[i], "blur", handleVitalFieldEvent, true);
            }
        }

        function handleVitalsSaveClick(event) {
            if (window.espiroModernDashboardReady) return;
            var target = event.target || event.srcElement;
            var button = closestAttr(target, "data-save-vitals-group");
            var row;
            var groupName;
            var forms;
            var originalLabel;
            if (!button) return;
            stopEvent(event);
            row = closestAttr(button, "data-encounter-row");
            groupName = button.getAttribute ? button.getAttribute("data-save-vitals-group") : "";
            forms = row && row.querySelectorAll ? row.querySelectorAll('form[data-manual-inline-save="1"][data-vitals-group="' + groupName + '"]') : [];
            if (!forms || !forms.length) return false;
            originalLabel = button.innerHTML;
            button.disabled = true;
            button.innerHTML = "Guardando...";
            submitFormsInOrder(forms, 0, function () {
                button.disabled = false;
                button.innerHTML = originalLabel;
            });
            return false;
        }

        function capNumericInputs(event) {
            var field = event.target || event.srcElement;
            var value;
            if (!field || !field.className) return;
            value = String(field.value || "").replace(/\D/g, "");
            if ((" " + field.className + " ").indexOf(" so2-input ") !== -1 && value.length > 3) {
                field.value = value.substring(0, 3);
            }
            if ((" " + field.className + " ").indexOf(" fc-input ") !== -1 && value.length > 3) {
                field.value = value.substring(0, 3);
            }
            if (hasAttr(field, "data-result-code")) {
                field.value = String(field.value || "").toUpperCase().replace(/[^A-Z]/g, "");
            }
        }

        function formatBytes(bytes) {
            if (!bytes) return "0 KB";
            if (bytes < 1024) return bytes + " B";
            return Math.round(bytes / 1024) + " KB";
        }

        function updateDrappPasteStatus(fileInput) {
            var status = document.querySelector ? document.querySelector("[data-drapp-paste-status]") : null;
            var file = fileInput && fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
            if (!status) return;
            if (file) {
                status.innerHTML = "Captura lista: " + formatBytes(file.size);
            } else {
                status.innerHTML = "Sin captura";
            }
        }

        function setDrappPasteStatus(message) {
            var status = document.querySelector ? document.querySelector("[data-drapp-paste-status]") : null;
            if (!status) return;
            status.innerHTML = message;
        }

        function assignPastedImageToInput(fileInput, file) {
            var transfer;
            if (!fileInput || !file) return false;
            try {
                transfer = new DataTransfer();
                transfer.items.add(file);
                fileInput.files = transfer.files;
                updateDrappPasteStatus(fileInput);
                return true;
            } catch (error) {
                return false;
            }
        }

        function installDrappPasteZone() {
            var pasteZone = document.querySelector ? document.querySelector("[data-drapp-paste-zone]") : null;
            var fileInput = document.getElementById ? document.getElementById(dashboardConfig.screenshotInputId) : null;
            if (!pasteZone || !fileInput) return;

            addEvent(fileInput, "change", function () {
                updateDrappPasteStatus(fileInput);
            });
            addEvent(pasteZone, "click", function () {
                if (pasteZone.focus) pasteZone.focus();
            });
            addEvent(pasteZone, "paste", function (event) {
                var clipboard = event.clipboardData || window.clipboardData;
                var items;
                var i;
                var file;
                if (!clipboard || !clipboard.items) return;
                items = clipboard.items;
                for (i = 0; i < items.length; i += 1) {
                    if (items[i] && items[i].type && items[i].type.indexOf("image/") === 0) {
                        file = items[i].getAsFile ? items[i].getAsFile() : null;
                        if (file && assignPastedImageToInput(fileInput, file)) {
                            stopEvent(event);
                            return false;
                        }
                    }
                }
            });

            updateDrappPasteStatus(fileInput);
        }

        function installDrappBrowserOcr() {
            var actionInput = document.querySelector ? document.querySelector("input[name='action'][value='import_drapp']") : null;
            var fileInput = document.getElementById ? document.getElementById(dashboardConfig.screenshotInputId) : null;
            var rawTextInput = document.getElementById ? document.getElementById(dashboardConfig.rawTextInputId) : null;
            var ocrInput = document.getElementById ? document.getElementById(dashboardConfig.ocrInputId) : null;
            var form;
            var submitButton;
            var submittingAfterOcr = false;
            var running = false;
            var tesseractLoaderPromise = null;

            if (!actionInput || !fileInput || !rawTextInput || !ocrInput) return;
            form = actionInput.form;
            submitButton = form && form.querySelector ? form.querySelector("button[type='submit']") : null;
            if (!form) return;

            function setBusy(active, label) {
                running = active;
                if (submitButton) {
                    submitButton.disabled = !!active;
                    submitButton.innerHTML = active ? (label || "Leyendo captura...") : "Importar";
                }
            }

            function ensureTesseract() {
                if (window.Tesseract) {
                    return Promise.resolve(window.Tesseract);
                }
                if (tesseractLoaderPromise) {
                    return tesseractLoaderPromise;
                }
                tesseractLoaderPromise = new Promise(function (resolve, reject) {
                    var script = document.createElement("script");
                    script.src = "/static/vendor/tesseract/tesseract.min.js";
                    script.async = true;
                    script.onload = function () {
                        if (window.Tesseract) {
                            resolve(window.Tesseract);
                            return;
                        }
                        reject(new Error("No pude cargar el OCR del navegador."));
                    };
                    script.onerror = function () {
                        tesseractLoaderPromise = null;
                        reject(new Error("No pude cargar el OCR del navegador."));
                    };
                    document.head.appendChild(script);
                });
                return tesseractLoaderPromise;
            }

            var tesseractOptions = {
                workerPath: "/static/vendor/tesseract/worker.min.js",
                corePath: "/static/vendor/tesseract/core",
                langPath: "/static/vendor/tesseract/tessdata"
            };

            function normalizeOcrText(value) {
                return String(value || "").replace(/\s+/g, " ").trim();
            }

            function binarizeCanvasForOcr(context, width, height) {
                var imageData;
                var data;
                var histogram = new Array(256);
                var total;
                var sum = 0;
                var sumBackground = 0;
                var weightBackground = 0;
                var maxVariance = -1;
                var threshold = 190;
                var i;
                var gray;
                var weightForeground;
                var meanBackground;
                var meanForeground;
                var variance;
                var value;

                try {
                    imageData = context.getImageData(0, 0, width, height);
                } catch (error) {
                    return;
                }
                data = imageData.data;
                for (i = 0; i < 256; i += 1) histogram[i] = 0;
                for (i = 0; i < data.length; i += 4) {
                    gray = Math.round((data[i] * 299 + data[i + 1] * 587 + data[i + 2] * 114) / 1000);
                    data[i] = gray;
                    histogram[gray] += 1;
                }
                total = data.length / 4;
                for (i = 0; i < 256; i += 1) sum += i * histogram[i];
                for (i = 0; i < 256; i += 1) {
                    weightBackground += histogram[i];
                    if (!weightBackground) continue;
                    weightForeground = total - weightBackground;
                    if (!weightForeground) break;
                    sumBackground += i * histogram[i];
                    meanBackground = sumBackground / weightBackground;
                    meanForeground = (sum - sumBackground) / weightForeground;
                    variance = weightBackground * weightForeground * (meanBackground - meanForeground) * (meanBackground - meanForeground);
                    if (variance > maxVariance) {
                        maxVariance = variance;
                        threshold = i;
                    }
                }
                threshold = Math.max(140, Math.min(225, threshold));
                for (i = 0; i < data.length; i += 4) {
                    value = data[i] > threshold ? 255 : 0;
                    data[i] = value;
                    data[i + 1] = value;
                    data[i + 2] = value;
                }
                context.putImageData(imageData, 0, 0);
            }

            function buildPayloadFromWords(result) {
                var words = (((result || {}).data || {}).words || []);
                var items = [];
                var heights = [];
                var payload = [];
                var lines = [];
                var tolerance = 16;
                var i;
                var word;
                var text;
                var bbox;
                var item;
                var line;
                var entry;

                for (i = 0; i < words.length; i += 1) {
                    word = words[i];
                    text = normalizeOcrText(word && word.text);
                    bbox = word && word.bbox ? word.bbox : null;
                    if (!text || !bbox) continue;
                    item = {
                        text: text,
                        x: typeof bbox.x0 !== "undefined" ? Number(bbox.x0) : 0,
                        y: typeof bbox.y0 !== "undefined" ? Number(bbox.y0) : i * 18,
                        height: typeof bbox.y1 !== "undefined" && typeof bbox.y0 !== "undefined"
                            ? Math.max(1, Number(bbox.y1) - Number(bbox.y0))
                            : 16
                    };
                    heights.push(item.height);
                    items.push(item);
                }

                if (!items.length) return payload;

                heights.sort(function (a, b) { return a - b; });
                tolerance = heights[Math.floor(heights.length / 2)] || tolerance;
                tolerance = Math.max(12, Math.min(28, tolerance * 0.85));
                items.sort(function (a, b) {
                    if (Math.abs(a.y - b.y) <= tolerance / 3) {
                        return a.x - b.x;
                    }
                    return a.y - b.y;
                });

                for (i = 0; i < items.length; i += 1) {
                    item = items[i];
                    line = lines.length ? lines[lines.length - 1] : null;
                    if (!line || Math.abs(line.y - item.y) > tolerance) {
                        lines.push({ y: item.y, items: [item] });
                        continue;
                    }
                    line.items.push(item);
                    line.y = ((line.y * (line.items.length - 1)) + item.y) / line.items.length;
                }

                for (i = 0; i < lines.length; i += 1) {
                    entry = lines[i];
                    entry.items.sort(function (a, b) { return a.x - b.x; });
                    text = normalizeOcrText(entry.items.map(function (part) { return part.text; }).join(" "));
                    if (!text) continue;
                    payload.push({
                        text: text,
                        y: entry.y,
                        items: entry.items.map(function (part) {
                            return {
                                text: part.text,
                                x: part.x,
                                y: part.y,
                                height: part.height
                            };
                        })
                    });
                }

                return payload;
            }

            function buildPayloadFromLines(result) {
                var lines = (((result || {}).data || {}).lines || []);
                var payload = [];
                var i;
                var line;
                for (i = 0; i < lines.length; i += 1) {
                    line = lines[i];
                    if (!line || !line.text) continue;
                    payload.push({
                        text: normalizeOcrText(line.text),
                        y: line.bbox && typeof line.bbox.y0 !== "undefined" ? line.bbox.y0 : i * 30
                    });
                }
                return payload;
            }

            function buildPayload(result) {
                var payload = buildPayloadFromWords(result);
                if (payload.length) {
                    return payload;
                }
                return buildPayloadFromLines(result);
            }

            function prepareOcrSource(file) {
                return new Promise(function (resolve, reject) {
                    var fileType = String(file && file.type || "").toLowerCase();
                    var reader;
                    var image;
                    var canvas;
                    var context;
                    var scale;
                    var targetWidth;
                    var targetHeight;

                    if (!file || fileType.indexOf("image/") !== 0 || !window.FileReader || !window.Image) {
                        resolve(file);
                        return;
                    }

                    reader = new FileReader();
                    reader.onerror = function () { reject(new Error("No pude abrir la captura.")); };
                    reader.onload = function (event) {
                        image = new window.Image();
                        image.onload = function () {
                            scale = image.width < 2200 ? (2200 / image.width) : 1;
                            targetWidth = Math.max(image.width, Math.round(image.width * scale));
                            targetHeight = Math.max(image.height, Math.round(image.height * scale));
                            canvas = document.createElement("canvas");
                            canvas.width = targetWidth;
                            canvas.height = targetHeight;
                            context = canvas.getContext("2d");
                            if (!context) {
                                resolve(file);
                                return;
                            }
                            context.fillStyle = "#ffffff";
                            context.fillRect(0, 0, targetWidth, targetHeight);
                            context.imageSmoothingEnabled = true;
                            context.drawImage(image, 0, 0, targetWidth, targetHeight);
                            binarizeCanvasForOcr(context, targetWidth, targetHeight);
                            resolve(canvas);
                        };
                        image.onerror = function () { reject(new Error("No pude procesar la captura.")); };
                        image.src = event && event.target ? event.target.result : "";
                    };
                    reader.readAsDataURL(file);
                });
            }

            function runOcr(file, onDone) {
                if (!file || running) {
                    if (onDone) onDone(false);
                    return;
                }
                ocrInput.value = "";
                setBusy(true);
                setDrappPasteStatus("Preparando OCR...");
                ensureTesseract().then(function () {
                    setDrappPasteStatus("Leyendo captura...");
                    return prepareOcrSource(file);
                }).then(function (ocrSource) {
                    return window.Tesseract.recognize(ocrSource, "spa+eng", tesseractOptions);
                }).then(function (result) {
                    var payload = buildPayload(result);
                    if (!payload.length) {
                        setBusy(false);
                        setDrappPasteStatus("Captura lista, pero no pude leer texto");
                        if (onDone) onDone(false);
                        return;
                    }
                    ocrInput.value = JSON.stringify(payload);
                    if (!String(rawTextInput.value || "").trim()) {
                        rawTextInput.value = payload.map(function (item) { return item.text; }).join("\n");
                    }
                    setBusy(false);
                    setDrappPasteStatus("Captura lista y texto detectado");
                    if (onDone) onDone(true);
                }).catch(function () {
                    setBusy(false);
                    setDrappPasteStatus("Captura lista, OCR del navegador no disponible");
                    if (onDone) onDone(false);
                });
            }

            addEvent(fileInput, "change", function () {
                var file = fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
                ocrInput.value = "";
                if (file) {
                    runOcr(file);
                }
            });

            addEvent(form, "submit", function (event) {
                var file = fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
                var hasRawText = String(rawTextInput.value || "").trim().length > 0;
                var hasOcr = String(ocrInput.value || "").trim().length > 0;
                if (submittingAfterOcr) {
                    submittingAfterOcr = false;
                    return true;
                }
                if (file && !hasRawText && !hasOcr) {
                    stopEvent(event);
                    runOcr(file, function (ok) {
                        if (!ok) return;
                        submittingAfterOcr = true;
                        if (form.requestSubmit) {
                            form.requestSubmit();
                        } else {
                            form.submit();
                        }
                    });
                    return false;
                }
                return true;
            });
        }

        function renderedAgendaIds() {
            var rows = document.querySelectorAll ? document.querySelectorAll("[data-encounter-row]") : [];
            var ids = [];
            var i;
            for (i = 0; i < rows.length; i += 1) {
                ids.push(String(rows[i].getAttribute("data-encounter-id") || ""));
            }
            ids.sort();
            return ids;
        }

        function payloadAgendaIds(rows) {
            var ids = [];
            var i;
            for (i = 0; i < rows.length; i += 1) {
                ids.push(String(rows[i].encounter_id || ""));
            }
            ids.sort();
            return ids;
        }

        function sameAgendaIds(currentIds, nextIds) {
            var i;
            if (currentIds.length !== nextIds.length) return false;
            for (i = 0; i < currentIds.length; i += 1) {
                if (currentIds[i] !== nextIds[i]) return false;
            }
            return true;
        }

        function hasPendingAgendaEdit() {
            var active = document.activeElement;
            var dirty = document.querySelector ? document.querySelector('form[data-inline-ajax][data-dirty="1"], form[data-inline-ajax][data-submitting="1"]') : null;
            if (dirty) return true;
            return !!(
                active &&
                active.closest &&
                active.closest("[data-encounter-row]") &&
                /^(INPUT|SELECT|TEXTAREA)$/.test(active.tagName || "")
            );
        }

        function setAgendaSyncNotice(visible) {
            var notice = document.querySelector ? document.querySelector("[data-agenda-sync-notice]") : null;
            if (notice) notice.hidden = !visible;
        }

        function refreshAgendaPreservingScroll() {
            try {
                window.sessionStorage.setItem("espiro-agenda-scroll-y", String(window.scrollY || window.pageYOffset || 0));
            } catch (error) {}
            window.location.reload();
        }

        function restoreAgendaScroll() {
            var saved;
            var position;
            try {
                saved = window.sessionStorage.getItem("espiro-agenda-scroll-y");
                window.sessionStorage.removeItem("espiro-agenda-scroll-y");
            } catch (error) {
                return;
            }
            position = parseInt(saved || "", 10);
            if (isNaN(position)) return;
            window.setTimeout(function () {
                window.scrollTo(0, position);
            }, 0);
        }

        function rowPayloadUnchanged(row, payload) {
            if (!row || !row._lastPayload) return false;
            try {
                return JSON.stringify(row._lastPayload) === JSON.stringify(payload);
            } catch (error) {
                return false;
            }
        }

        function applyAgendaRows(payload) {
            if (!Array.isArray(payload.rows)) return false;
            var rows = payload.rows;
            if (!sameAgendaIds(renderedAgendaIds(), payloadAgendaIds(rows))) {
                if (hasPendingAgendaEdit()) {
                    setAgendaSyncNotice(true);
                    return;
                }
                setAgendaSyncNotice(false);
                refreshAgendaPreservingScroll();
                return;
            }
            setAgendaSyncNotice(false);
            for (var i = 0; i < rows.length; i += 1) {
                var row = findRowById(rows[i].encounter_id);
                if (!row || rowPayloadUnchanged(row, rows[i])) continue;
                updateRow(row, rows[i], { skipReorder: true, preserveViewport: true });
            }
        }

        addEvent(document, "click", handleAttendanceClick, true);
        addEvent(document, "click", handleVitalsSaveClick, true);
        addEvent(document, "click", handleBronchodilatorClear, true);
        addEvent(document, "submit", handleReportSubmit, true);
        addEvent(document, "submit", handleDeleteSubmit, true);
        addEvent(document, "submit", handleBronchodilatorSubmit, true);
        addEvent(document, "input", capNumericInputs, true);
        addEvent(document, "keyup", capNumericInputs, true);

        if (!window.espiroModernDashboardReady) {
            installOldBrowserInlineFallback();
        }
        installVitalAutosave();
        installDrappPasteZone();
        installDrappBrowserOcr();
        refreshAgendaAttendanceSummary();
        restoreAgendaScroll();

        if (window.EspiroPolling) {
            var agendaRealtime = null;
            var agendaPoller = window.EspiroPolling.start({
                url: stateUrl,
                interval: 15000,
                initialDelay: 3000,
                refreshOnFocus: true,
                onData: applyAgendaRows,
                onActive: function () {
                    if (agendaRealtime) agendaRealtime.resume();
                },
                onSuspend: function () {
                    if (agendaRealtime) agendaRealtime.suspend();
                },
                onVersionMismatch: function () {
                    window.dispatchEvent(new CustomEvent("clinic:version-mismatch"));
                }
            });
            if (agendaPoller && window.EspiroRealtime && document.getElementById("clinic-realtime-config")) {
                agendaRealtime = window.EspiroRealtime.start({ poller: agendaPoller, topic: "clinic:agenda" });
            }
        }
    })();
