document.querySelectorAll("[data-patient-report-form]").forEach(function (form) {
        form.addEventListener("submit", function (event) {
            var warning = String(form.getAttribute("data-inconsistency-message") || "").trim();
            if (!warning || form.querySelector('input[name="confirm_inconsistencies"]')) return;
            if (!window.confirm(warning + "\n\n¿Generar el informe de todas formas?")) {
                event.preventDefault();
                return;
            }
            var confirmation = document.createElement("input");
            confirmation.type = "hidden";
            confirmation.name = "confirm_inconsistencies";
            confirmation.value = "1";
            form.appendChild(confirmation);
        });
    });
