(function () {
        var storagePrefix = "espiro-agenda-collapse-";

        function isCompactAgendaMode() {
            return !!(window.matchMedia && window.matchMedia("(max-width: 680px)").matches);
        }

        function getSummaryStorageKey(row) {
            return storagePrefix + String(row.getAttribute("data-encounter-id") || "");
        }

        function readStoredCollapse(row) {
            try {
                return window.localStorage.getItem(getSummaryStorageKey(row));
            } catch (error) {
                return null;
            }
        }

        function storeCollapse(row, collapsed) {
            try {
                window.localStorage.setItem(getSummaryStorageKey(row), collapsed ? "1" : "0");
            } catch (error) {
                return;
            }
        }

        function getFieldForm(row, fieldName) {
            if (!row || !row.querySelectorAll) return null;
            var forms = row.querySelectorAll("form");
            var i;
            var form;
            var hidden;
            for (i = 0; i < forms.length; i += 1) {
                form = forms[i];
                hidden = form.querySelector('input[name="field_name"]');
                if ((hidden ? hidden.value : form.getAttribute("data-inline-field-name")) === fieldName) {
                    return form;
                }
            }
            return null;
        }

        function getFieldValue(row, fieldName) {
            var form = getFieldForm(row, fieldName);
            var field = form && form.querySelector ? form.querySelector('input[name="value"], select[name="value"], textarea[name="value"]') : null;
            if (!field) return "";
            if (field.tagName === "SELECT") {
                var option = field.options && field.selectedIndex >= 0 ? field.options[field.selectedIndex] : null;
                return option ? String(option.dataset.fullLabel || option.textContent || "").trim() : "";
            }
            return String(field.value || "").trim();
        }

        function getAttendanceLabel(row) {
            var button = row && row.querySelector ? row.querySelector("[data-attendance-button]") : null;
            return button ? String(button.textContent || "").trim() : "";
        }

        function getStatusLabel(row) {
            var statusNode = row && row.querySelector ? row.querySelector("[data-status-label]") : null;
            var label = statusNode ? String(statusNode.textContent || "").trim() : "";
            if (label) return label;
            return row ? String(row.getAttribute("data-status-text") || "").trim() : "";
        }

        function getDniLabel(row) {
            var button = row && row.querySelector ? row.querySelector('td[data-label="DNI"] [data-inline-open]') : null;
            return button ? String(button.textContent || "").trim() : "";
        }

        function setSummaryText(row, selector, value) {
            var node = row && row.querySelector ? row.querySelector(selector) : null;
            if (node) {
                node.textContent = value;
            }
        }

        function setStatusClass(node, statusClass) {
            if (!node) return;
            node.classList.remove("pending", "waiting", "reviewed", "generated", "done", "missed", "neutral");
            node.classList.add(statusClass || "neutral");
        }

        function refreshRowSummary(row) {
            var attendanceNode;
            var attendanceLabel;
            var dniValue;
            var statusNode;
            var statusClass;
            if (!row) return;
            setSummaryText(row, "[data-summary-patient]", getFieldValue(row, "patient_name") || "Paciente");
            setSummaryText(row, "[data-summary-time]", getFieldValue(row, "encounter_time") || "-");
            dniValue = getDniLabel(row);
            setSummaryText(row, "[data-summary-dni]", dniValue || "Sin DNI");
            setSummaryText(row, "[data-summary-study]", getFieldValue(row, "study_type") || "-");
            setSummaryText(row, "[data-summary-coverage]", getFieldValue(row, "coverage_type") || "-");
            setSummaryText(row, "[data-summary-result]", getFieldValue(row, "respiratory_result") || "Sin resultado");

            attendanceNode = row.querySelector ? row.querySelector("[data-summary-attendance]") : null;
            attendanceLabel = getAttendanceLabel(row) || "Esperado";
            if (attendanceNode) {
                attendanceNode.textContent = attendanceLabel;
                attendanceNode.classList.remove("attended", "no-show");
                if (attendanceLabel === "Atendido") {
                    attendanceNode.classList.add("attended");
                } else if (attendanceLabel === "No llego") {
                    attendanceNode.classList.add("no-show");
                }
            }
            setSummaryText(row, "[data-summary-status]", getStatusLabel(row) || "Pendiente");
            statusNode = row.querySelector ? row.querySelector("[data-summary-status]") : null;
            statusClass = String(row.getAttribute("data-status-class") || "neutral");
            setStatusClass(statusNode, statusClass);
        }

        function updateToggleUi(row, collapsed) {
            var button = row && row.querySelector ? row.querySelector("[data-encounter-toggle]") : null;
            var icon = button && button.querySelector ? button.querySelector("[data-toggle-icon]") : null;
            var label = button && button.querySelector ? button.querySelector("[data-toggle-label]") : null;
            if (!button) return;
            button.setAttribute("aria-expanded", collapsed ? "false" : "true");
            if (icon) icon.textContent = collapsed ? "▼" : "▲";
            if (label) label.textContent = collapsed ? "Abrir" : "Ocultar";
        }

        function setRowCollapsed(row, collapsed, shouldPersist) {
            if (!row || !row.classList) return;
            row.classList.toggle("is-collapsed", !!collapsed);
            updateToggleUi(row, !!collapsed);
            if (shouldPersist) {
                row.setAttribute("data-manual-collapse", "1");
                storeCollapse(row, !!collapsed);
            }
        }

        function maybeAutoCollapse(row) {
            var stored = readStoredCollapse(row);
            var completed = row && row.querySelector && row.querySelector("[data-attendance-button].attended, [data-attendance-button].no-show");
            if (stored !== null) {
                setRowCollapsed(row, stored === "1", false);
                return;
            }
            if (row && row.getAttribute("data-manual-collapse") === "1") {
                return;
            }
            if (isCompactAgendaMode()) {
                setRowCollapsed(row, true, false);
                return;
            }
            setRowCollapsed(row, !!completed || row.getAttribute("data-auto-collapse") === "1", false);
        }

        function syncRow(row) {
            if (!row) return;
            refreshRowSummary(row);
            maybeAutoCollapse(row);
        }

        var delegatedListenersReady = false;

        function findEncounterRow(node) {
            while (node && node.nodeType === 1) {
                if (node.getAttribute && node.getAttribute("data-encounter-row") !== null) {
                    return node;
                }
                node = node.parentNode;
            }
            return null;
        }

        function handleToggleClick(event) {
            var target = event.target || event.srcElement;
            var row;
            var toggle = target;
            while (toggle && toggle.nodeType === 1 && !(toggle.getAttribute && toggle.getAttribute("data-encounter-toggle") !== null)) {
                toggle = toggle.parentNode;
            }
            if (!toggle || toggle.nodeType !== 1) return;
            row = findEncounterRow(toggle);
            if (!row) return;
            setRowCollapsed(row, !row.classList.contains("is-collapsed"), true);
        }

        function handleRowEdit(event) {
            var target = event.target || event.srcElement;
            var row = findEncounterRow(target);
            if (row) {
                refreshRowSummary(row);
            }
        }

        function installDelegatedListeners() {
            if (delegatedListenersReady || !document.addEventListener) return;
            delegatedListenersReady = true;
            document.addEventListener("click", handleToggleClick);
            document.addEventListener("input", handleRowEdit);
            document.addEventListener("change", handleRowEdit);
        }

        function installEncounterCollapse() {
            var rows = document.querySelectorAll ? document.querySelectorAll("[data-encounter-row]") : [];
            var i;
            installDelegatedListeners();
            for (i = 0; i < rows.length; i += 1) {
                syncRow(rows[i]);
            }
        }

        window.espiroAgendaCollapse = {
            syncRow: syncRow,
            syncAll: installEncounterCollapse
        };

        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", installEncounterCollapse);
        } else {
            installEncounterCollapse();
        }
    })();
