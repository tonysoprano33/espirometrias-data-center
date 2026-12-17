(function () {
        var previewCard = document.querySelector("[data-preview-endpoint]");
        if (!previewCard) return;

        var previewLoading = previewCard.querySelector("[data-preview-loading]");
        var previewContent = previewCard.querySelector("[data-preview-content]");
        var previewError = previewCard.querySelector("[data-preview-error]");
        var previewErrorMessage = previewCard.querySelector("[data-preview-error-message]");
        var fileStatus = document.querySelector("[data-file-status]");
        var suggestionContainer = document.querySelector("[data-suggestion-container]");
        var endpoint = previewCard.getAttribute("data-preview-endpoint");
        var csrfInput = document.querySelector("input[name='csrfmiddlewaretoken']");
        var loadingMessage = previewLoading ? previewLoading.querySelector("p") : null;
        var analysisIsPending = !!(suggestionContainer && suggestionContainer.querySelector("[role='status']"));
        var loadingTimer = window.setTimeout(function () {
            if (previewLoading && !previewLoading.hidden && loadingMessage) {
                loadingMessage.textContent = "La ficha ya está lista. La vista previa del estudio sigue cargando...";
            }
        }, 8000);

        function replaceNodeChildren(node, child) {
            if (!node) return;
            if (typeof node.replaceChildren === "function") {
                if (typeof child === "undefined") node.replaceChildren();
                else node.replaceChildren(child);
                return;
            }
            while (node.firstChild) node.removeChild(node.firstChild);
            if (typeof child !== "undefined" && child !== null) node.appendChild(child);
        }

        function fireInputEvent(target, type) {
            if (typeof Event === "function") {
                target.dispatchEvent(new Event(type, { bubbles: true }));
                return;
            }
            var event = document.createEvent("Event");
            event.initEvent(type, true, false);
            target.dispatchEvent(event);
        }

        function showPreviewError(message) {
            if (previewLoading) previewLoading.hidden = true;
            if (previewContent) previewContent.hidden = true;
            if (previewErrorMessage) previewErrorMessage.textContent = message || "";
            if (previewError) previewError.hidden = false;
        }

        function renderPreviewPages(payload) {
            var pages = Array.isArray(payload.pages) ? payload.pages : [];
            var isImage = !!payload.is_image;
            if (!pages.length) {
                showPreviewError(payload.preview_error || "Usa Abrir archivo grande para verlo en una ventana aparte.");
                return;
            }

            var stack = document.createElement("div");
            stack.className = "pdf-page-stack";
            pages.forEach(function (page, index) {
                var pageIndex = Number(page.index || index + 1);
                var figure = document.createElement("figure");
                figure.className = "pdf-page-frame" + (!isImage && pageIndex === 1 ? " spirometry-primary" : "");

                var label = document.createElement("div");
                label.className = "muted pdf-page-label";
                label.textContent = isImage ? "Foto del resultado" : "Pagina " + String(pageIndex);

                var viewport = document.createElement("div");
                viewport.className = "pdf-page-viewport";

                var image = document.createElement("img");
                image.className = "pdf-page-image";
                image.src = String(page.url || "");
                image.alt = isImage ? "Foto del resultado" : "Vista previa pagina " + String(pageIndex);
                image.loading = index === 0 ? "eager" : "lazy";

                viewport.appendChild(image);
                figure.appendChild(label);
                figure.appendChild(viewport);
                stack.appendChild(figure);
            });

            replaceNodeChildren(previewContent, stack);
            previewContent.hidden = false;
            previewError.hidden = true;
            previewLoading.hidden = true;
        }

        function formatMeasurement(value) {
            if (value === null || value === undefined || value === "" || value === 0) return "-";
            return String(value);
        }

        function appendMeasurement(grid, title, lines) {
            var item = document.createElement("div");
            var heading = document.createElement("strong");
            heading.textContent = title;
            item.appendChild(heading);
            lines.forEach(function (line) {
                item.appendChild(document.createElement("br"));
                item.appendChild(document.createTextNode(line));
            });
            grid.appendChild(item);
        }

        function renderSuggestion(suggestion) {
            if (!suggestionContainer) return;
            replaceNodeChildren(suggestionContainer);
            if (!suggestion || !suggestion.code) return;

            var box = document.createElement("div");
            box.className = "suggestion-box";
            var header = document.createElement("div");
            header.className = "row-between-center-gap10";
            var codeWrap = document.createElement("div");
            var code = document.createElement("span");
            code.className = "suggestion-code";
            code.setAttribute("data-suggested-code", "");
            code.textContent = String(suggestion.code);
            codeWrap.appendChild(code);

            var useButton = document.createElement("button");
            useButton.className = "button small alt";
            useButton.type = "button";
            useButton.textContent = "Usar sugerido";
            useButton.addEventListener("click", function () {
                var resultInput = document.querySelector("[data-result-code]");
                if (!resultInput) return;
                resultInput.value = code.textContent.replace(/\s+/g, "");
                fireInputEvent(resultInput, "input");
                fireInputEvent(resultInput, "change");
                resultInput.focus();
            });
            header.appendChild(codeWrap);
            header.appendChild(useButton);
            box.appendChild(header);

            if (suggestion.reason) {
                var reason = document.createElement("p");
                reason.className = "muted m-top-6 lh-tight";
                reason.textContent = String(suggestion.reason);
                box.appendChild(reason);
            }

            var values = suggestion.values || {};
            var fvc = values.fvc || {};
            var fev1 = values.fev1 || {};
            var ratio = values.fev1_fvc || {};
            var grid = document.createElement("div");
            grid.className = "measurement-grid";
            appendMeasurement(grid, "FVC", [
                "PRE (Best) " + formatMeasurement(fvc.best) + " L | POST " + formatMeasurement(fvc.post) + " L",
                "LLN " + formatMeasurement(fvc.lln) + " | % " + formatMeasurement(fvc.percent),
            ]);
            appendMeasurement(grid, "FEV1", [
                "PRE (Best) " + formatMeasurement(fev1.best) + " L | POST " + formatMeasurement(fev1.post) + " L",
                "LLN " + formatMeasurement(fev1.lln) + " | % " + formatMeasurement(fev1.percent),
            ]);
            appendMeasurement(grid, "FEV1/FVC", [
                "Best " + formatMeasurement(ratio.best) + " | LLN " + formatMeasurement(ratio.lln) + " | % " + formatMeasurement(ratio.percent),
            ]);
            box.appendChild(grid);

            if (suggestion.bronchodilator_positive) {
                var bronchodilator = document.createElement("p");
                bronchodilator.className = "m-top-10";
                var bronchodilatorLabel = document.createElement("strong");
                bronchodilatorLabel.textContent = "Broncodilatador positivo";
                bronchodilator.appendChild(bronchodilatorLabel);
                box.appendChild(bronchodilator);
                if (suggestion.bronchodilator_reason) {
                    var bronchodilatorReason = document.createElement("p");
                    bronchodilatorReason.className = "muted m-top-6";
                    bronchodilatorReason.textContent = String(suggestion.bronchodilator_reason);
                    box.appendChild(bronchodilatorReason);
                }
            }

            suggestionContainer.appendChild(box);
        }

        function updateFileStatus(status) {
            if (!fileStatus || !status) return;
            fileStatus.className = "file-reading-status " + String(status.key || "uploaded");
            var label = fileStatus.querySelector("[data-file-status-label]");
            var detail = fileStatus.querySelector("[data-file-status-detail]");
            var retryForm = fileStatus.querySelector("[data-file-retry-form]");
            if (label) label.textContent = String(status.label || "Archivo subido");
            if (detail) detail.textContent = String(status.detail || "");
            if (retryForm) retryForm.hidden = !(status.can_retry && fileStatus.dataset.canEdit === "1");
        }

        if (!csrfInput || !endpoint) {
            showPreviewError("No se pudo cargar la vista previa. Usa Abrir archivo grande para verlo aparte.");
            return;
        }

        var queuedPollTimer = null;
        var queuedPollAttempts = 0;
        var MAX_QUEUE_POLLS = 45;

        function renderQueuedMessage() {
            if (!suggestionContainer) return;
            var box = document.createElement("div");
            box.className = "suggestion-box";
            box.setAttribute("role", "status");
            box.setAttribute("aria-live", "polite");
            var text = document.createElement("p");
            text.className = "muted m-0 lh-tight";
            text.textContent = queuedPollAttempts >= MAX_QUEUE_POLLS
                ? "La lectura automatica sigue en cola. Recarga la pagina en unos minutos o reintenta la lectura."
                : "Lectura automatica en cola o en proceso. La ficha se actualizara sola cuando termine.";
            box.appendChild(text);
            replaceNodeChildren(suggestionContainer, box);
        }

        function scheduleQueuedPoll() {
            if (queuedPollTimer || queuedPollAttempts >= MAX_QUEUE_POLLS) return;
            queuedPollTimer = window.setTimeout(function () {
                queuedPollTimer = null;
                if (document.hidden) {
                    scheduleQueuedPoll();
                    return;
                }
                queuedPollAttempts += 1;
                loadPreview(true);
            }, 4000);
        }

        function loadPreview(isPoll) {
            var request = new XMLHttpRequest();
            request.open("POST", endpoint, true);
            request.timeout = 30000;
            request.setRequestHeader("Accept", "application/json");
            request.setRequestHeader("X-CSRFToken", csrfInput.value);
            request.setRequestHeader("X-Requested-With", "XMLHttpRequest");
            request.onload = function () {
                var payload = null;
                if (request.status >= 200 && request.status < 300) {
                    try {
                        payload = JSON.parse(request.responseText || "null");
                    } catch (error) {
                        payload = null;
                    }
                }
                if (!payload || !payload.ok) {
                    handlePreviewFailure(isPoll);
                    return;
                }
                window.clearTimeout(loadingTimer);
                updateFileStatus(payload.file_status);
                var statusKey = payload.file_status ? String(payload.file_status.key || "") : "";
                var stillQueued = !!(payload.analysis_queued || statusKey === "queued" || statusKey === "processing");
                if (stillQueued) {
                    renderSuggestion(payload.suggestion && payload.suggestion.code ? payload.suggestion : null);
                    if (payload.suggestion && payload.suggestion.code) {
                        queuedPollAttempts = MAX_QUEUE_POLLS;
                    } else {
                        renderQueuedMessage();
                        scheduleQueuedPoll();
                    }
                } else {
                    renderSuggestion(payload.suggestion);
                }
                renderPreviewPages(payload);
            };
            request.onerror = function () { handlePreviewFailure(isPoll); };
            request.ontimeout = function () { handlePreviewFailure(isPoll); };
            request.send();
        }

        function handlePreviewFailure(isPoll) {
            if (isPoll) {
                scheduleQueuedPoll();
                return;
            }
            window.clearTimeout(loadingTimer);
            showPreviewError("La vista previa est? tardando o no se pudo cargar. Usa Abrir archivo grande para verlo aparte.");
            if (analysisIsPending && suggestionContainer) {
                suggestionContainer.textContent = "No se pudo actualizar la lectura autom?tica. El archivo qued? guardado; pod?s reintentar la lectura.";
                updateFileStatus({
                    key: "failed",
                    label: "Fall? la lectura",
                    detail: "No se pudo completar la lectura autom?tica. El archivo qued? guardado y pod?s reintentar.",
                    can_retry: true,
                });
            }
        }

        document.addEventListener("visibilitychange", function () {
            if (!document.hidden && !queuedPollTimer && queuedPollAttempts > 0 && queuedPollAttempts < MAX_QUEUE_POLLS) {
                loadPreview(true);
            }
        });

        loadPreview(false);
    })();
