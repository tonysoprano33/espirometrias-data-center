(function () {
        var studySelect = document.getElementById("id_study_type");
        var cycleFields = ["id_so2_post", "id_fc_post", "id_distance_meters", "id_completed", "id_stopped", "id_symptoms", "id_borg_final"];

        function findFieldWrapper(element) {
            while (element && element.nodeType === 1) {
                if ((" " + element.className + " ").indexOf(" field ") !== -1 || element.hasAttribute("data-cycle-field")) {
                    return element;
                }
                element = element.parentNode;
            }
            return null;
        }

        function toggleStudyFields() {
            var isCyclometry = studySelect && studySelect.value === "Ciclometria";
            var i;
            for (i = 0; i < cycleFields.length; i += 1) {
                var field = document.getElementById(cycleFields[i]);
                if (!field) continue;
                var wrapper = findFieldWrapper(field);
                if (wrapper) wrapper.hidden = !isCyclometry;
            }
            var extraCycleBlocks = document.querySelectorAll("[data-cycle-field]");
            for (i = 0; i < extraCycleBlocks.length; i += 1) {
                extraCycleBlocks[i].hidden = !isCyclometry;
            }
        }

        if (studySelect) {
            studySelect.addEventListener("change", toggleStudyFields);
            toggleStudyFields();
        }

        var resultInputs = document.querySelectorAll("[data-result-code]");
        var j;
        for (j = 0; j < resultInputs.length; j += 1) {
            resultInputs[j].addEventListener("input", function () {
                this.value = String(this.value || "")
                    .toUpperCase()
                    .replace(/[^A-Z]/g, "");
            });
        }
    })();
