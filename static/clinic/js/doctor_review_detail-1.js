(function () {
        var resultInputs = document.querySelectorAll("[data-result-code]");
        for (var i = 0; i < resultInputs.length; i += 1) {
            resultInputs[i].addEventListener("input", function () {
                this.value = String(this.value || "")
                    .toUpperCase()
                    .replace(/[^A-Z]/g, "");
            });
        }
        var useSuggestion = document.querySelector("[data-use-suggestion]");
        var suggestedCode = document.querySelector("[data-suggested-code]");
        var doctorResultField = document.querySelector("[data-doctor-result-field]");
        var doctorResultState = document.querySelector("[data-doctor-result-state]");
        var reviewQueueNode = document.querySelector("[data-review-queue]");
        var queueHeading = document.querySelector("[data-queue-heading]");
        var queueSubtitle = document.querySelector("[data-queue-subtitle]");
        var queueTotalNode = document.querySelector("[data-queue-total]");
        var queueLiveNode = document.querySelector("[data-queue-live]");
        var queueControls = document.querySelector("[data-review-queue-controls]");
        var queueRefreshButton = document.querySelector("[data-refresh-review-queue]");
        var queueContinuous = document.querySelector("[data-review-queue-continuous]");
        var queueIdleNote = document.querySelector("[data-review-queue-idle]");
        var previousReviewLink = document.querySelector("[data-prev-review-link]");
        var previousReviewCaption = document.querySelector("[data-prev-review-caption]");
        var nextReviewLink = document.querySelector("[data-next-review-link]");
        var nextReviewCaption = document.querySelector("[data-next-review-caption]");
        var nextReviewEmpty = document.querySelector("[data-next-review-empty]");
        var knownPendingIds = [];
        var lastServerResultCode = doctorResultField
            ? String(doctorResultField.getAttribute("data-saved-value") || "").trim()
            : "";
        var reviewQueueInterval = 60000;
        var maxReviewQueueInterval = 300000;
        var nextReviewQueueDelay = reviewQueueInterval;
        var lastReviewQueueState = null;

        function parsePendingIds(rawValue) {
            return String(rawValue || "")
                .split(",")
                .map(function (value) { return String(value || "").trim(); })
                .filter(function (value) { return value; });
        }

        function setQueueLiveMessage(message, href) {
            if (!queueLiveNode) return;
            if (!message) {
                queueLiveNode.hidden = true;
                queueLiveNode.textContent = "";
                queueLiveNode.removeAttribute("data-href");
                return;
            }
            queueLiveNode.textContent = message;
            queueLiveNode.hidden = false;
            if (href) {
                queueLiveNode.setAttribute("data-href", href);
            } else {
                queueLiveNode.removeAttribute("data-href");
            }
        }

        function escapeHtml(value) {
            return String(value || "")
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;")
                .replace(/'/g, "&#39;");
        }

        function renderQueueCaption(label) {
            var parts;
            var timePart;
            var namePart;
            parts = String(label || "").split(" - ");
            if (parts.length > 1) {
                timePart = parts.shift();
                namePart = parts.join(" - ");
            } else {
                timePart = "";
                namePart = String(label || "");
            }
            if (!namePart) {
                return "";
            }
            return (timePart ? '<span class="review-queue-time">' + escapeHtml(timePart) + '</span>' : "") +
                '<span class="review-queue-name">' + escapeHtml(namePart) + '</span>';
        }

        function updateQueueNavigation(payload) {
            var total;
            var remaining;
            var currentIsPending;
            var previousLabel;
            var previousUrl;
            var nextLabel;
            var nextUrl;
            total = Number(payload && payload.pending_total ? payload.pending_total : 0);
            remaining = Number(payload && payload.remaining_after_current ? payload.remaining_after_current : 0);
            currentIsPending = !!(payload && payload.current_is_pending);
            previousLabel = String((payload && payload.previous_encounter_label) || payload.previous_encounter_name || "");
            previousUrl = String((payload && payload.previous_encounter_url) || "");
            nextLabel = String((payload && payload.next_encounter_label) || payload.next_encounter_name || "");
            nextUrl = String((payload && payload.next_encounter_url) || "");

            if (queueTotalNode) {
                queueTotalNode.textContent = String(total);
            }

            if (queueHeading) {
                if (currentIsPending) {
                    queueHeading.innerHTML = 'Quedan <span class="review-queue-count" data-queue-total>' + String(total) + '</span> pacientes pendientes para esta fecha.';
                    queueTotalNode = queueHeading.querySelector("[data-queue-total]");
                } else if (total > 0) {
                    queueHeading.innerHTML = 'Hay <span class="review-queue-count" data-queue-total>' + String(total) + '</span> pacientes pendientes para esta fecha.';
                    queueTotalNode = queueHeading.querySelector("[data-queue-total]");
                } else {
                    queueHeading.textContent = "No quedan pacientes pendientes para diagnosticar hoy.";
                }
            }

            if (queueSubtitle) {
                if (currentIsPending) {
                    queueSubtitle.textContent = "Estas revisando la ficha " + String(payload.current_index || 1) + " de " + String(total) + " listas para diagnostico del " + String(payload.queue_date_label || "");
                } else if (total > 0) {
                    queueSubtitle.textContent = "Esta ficha ya no esta en pendiente. Si queres, podes saltar directo a la siguiente lista para revisar.";
                } else {
                    queueSubtitle.textContent = "Cuando llegue una nueva ficha con PDF y atencion marcada, te la voy a señalar aca.";
                }
            }

            if (previousReviewLink) {
                if (previousUrl) {
                    previousReviewLink.href = previousUrl;
                    previousReviewLink.hidden = false;
                } else {
                    previousReviewLink.hidden = true;
                }
            }
            if (previousReviewCaption) {
                previousReviewCaption.innerHTML = previousLabel ? renderQueueCaption(previousLabel) : "";
                previousReviewCaption.hidden = !previousLabel;
            }

            if (nextUrl) {
                if (nextReviewLink) {
                    nextReviewLink.href = nextUrl;
                    nextReviewLink.textContent = currentIsPending ? "Siguiente paciente ->" : "Ir al primer pendiente ->";
                    nextReviewLink.hidden = false;
                }
                if (nextReviewCaption) {
                    nextReviewCaption.innerHTML = nextLabel ? renderQueueCaption(nextLabel) : "";
                    nextReviewCaption.hidden = !nextLabel;
                }
                if (nextReviewEmpty) {
                    nextReviewEmpty.hidden = true;
                }
            } else {
                if (nextReviewLink) {
                    nextReviewLink.hidden = true;
                }
                if (nextReviewCaption) {
                    nextReviewCaption.textContent = "";
                    nextReviewCaption.hidden = true;
                }
                if (nextReviewEmpty) {
                    nextReviewEmpty.hidden = false;
                    nextReviewEmpty.textContent = "No hay siguiente pendiente";
                }
            }
        }

        function resetReviewQueueDelay() {
            lastReviewQueueState = null;
            nextReviewQueueDelay = reviewQueueInterval;
        }

        function syncResultFromServer(payload) {
            if (!doctorResultField || !resultInputs.length) return;
            var serverCode = String((payload && payload.current_result_code) || "").trim();
            if (!serverCode || serverCode === lastServerResultCode) return;
            if (document.activeElement === resultInputs[0]) return;
            resultInputs[0].value = serverCode;
            doctorResultField.setAttribute("data-saved-value", serverCode);
            lastServerResultCode = serverCode;
            syncDoctorResultState();
        }

        function applyReviewQueue(payload) {
            if (!payload.ok) return false;
            syncResultFromServer(payload);
            var state = JSON.stringify(payload);
            if (state === lastReviewQueueState) {
                setQueueLiveMessage("");
                nextReviewQueueDelay = Math.min(nextReviewQueueDelay * 2, maxReviewQueueInterval);
                return nextReviewQueueDelay;
            }
            lastReviewQueueState = state;
            nextReviewQueueDelay = reviewQueueInterval;
            var freshIds = (payload.pending_ids || []).map(function (value) { return String(value); });
            var hasNewPending = freshIds.some(function (value) { return knownPendingIds.indexOf(value) === -1; });
            updateQueueNavigation(payload);
            if (hasNewPending && payload.next_encounter_url) {
                setQueueLiveMessage("Nueva ficha lista: " + String(payload.next_encounter_name || "abrir revision") + ".", payload.next_encounter_url);
            } else if (!hasNewPending) {
                setQueueLiveMessage("");
            }
            knownPendingIds = freshIds;
            return nextReviewQueueDelay;
        }

        if (reviewQueueNode) {
            knownPendingIds = parsePendingIds(reviewQueueNode.getAttribute("data-initial-pending-ids"));
            if (queueLiveNode) {
                queueLiveNode.addEventListener("click", function () {
                    var href = queueLiveNode.getAttribute("data-href");
                    if (href) {
                        window.location.href = href;
                    }
                });
            }
            if (window.EspiroPolling) {
                var reviewRealtime = null;
                var reviewPoller = window.EspiroPolling.start({
                    url: reviewQueueNode.getAttribute("data-queue-endpoint"),
                    interval: reviewQueueInterval,
                    continuousInterval: reviewQueueInterval,
                    idleAfter: 300000,
                    onData: function (payload) {
                        var nextDelay = applyReviewQueue(payload);
                        return queueContinuous && queueContinuous.checked ? reviewQueueInterval : nextDelay;
                    },
                    onResume: resetReviewQueueDelay,
                    onActive: function () {
                        if (reviewRealtime) reviewRealtime.resume();
                    },
                    onSuspend: function () {
                        if (reviewRealtime) reviewRealtime.suspend();
                    },
                    onIdleChange: function (idle) {
                        if (queueIdleNote) queueIdleNote.hidden = !idle;
                    },
                    onStop: function () {
                        if (queueRefreshButton) queueRefreshButton.disabled = true;
                        if (queueContinuous) queueContinuous.disabled = true;
                    },
                    onVersionMismatch: function () {
                        window.dispatchEvent(new CustomEvent("clinic:version-mismatch"));
                    },
                    refreshOnFocus: true
                });
                if (reviewPoller && window.EspiroRealtime && document.getElementById("clinic-realtime-config")) {
                    reviewRealtime = window.EspiroRealtime.start({ poller: reviewPoller, topic: "clinic:review-queue" });
                }
                if (reviewPoller && queueControls) {
                    queueControls.hidden = false;
                    queueRefreshButton.addEventListener("click", reviewPoller.refresh);
                    queueContinuous.addEventListener("change", function () {
                        reviewPoller.setContinuous(this.checked);
                    });
                    if (queueContinuous.checked) reviewPoller.setContinuous(true);
                }
            }
        }

        function syncDoctorResultState() {
            if (!doctorResultField || !resultInputs.length) {
                return;
            }
            var currentValue = String(resultInputs[0].value || "").trim();
            var savedValue = String(doctorResultField.getAttribute("data-saved-value") || "").trim();
            var hasValue = !!currentValue;
            var isSaved = !!savedValue && currentValue === savedValue;
            doctorResultField.classList.toggle("has-value", hasValue && !isSaved);
            doctorResultField.classList.toggle("is-saved", isSaved);
            if (doctorResultState) {
                if (isSaved) {
                    doctorResultState.textContent = "Resultado guardado";
                } else if (hasValue) {
                    doctorResultState.textContent = "Resultado listo para guardar";
                } else {
                    doctorResultState.textContent = "Pendiente de guardar";
                }
            }
        }

        syncDoctorResultState();
        for (var resultIndex = 0; resultIndex < resultInputs.length; resultIndex += 1) {
            resultInputs[resultIndex].addEventListener("input", syncDoctorResultState);
            resultInputs[resultIndex].addEventListener("change", syncDoctorResultState);
        }

        if (useSuggestion && suggestedCode && resultInputs.length) {
            useSuggestion.addEventListener("click", function () {
                resultInputs[0].value = suggestedCode.textContent.replace(/\s+/g, "");
                syncDoctorResultState();
                resultInputs[0].focus();
            });
        }

        var form = document.querySelector("form[enctype='multipart/form-data']");
        var fileInput = form ? form.querySelector("input[type='file']") : null;
        var payloadField = form ? form.querySelector("input[name='analysis_payload_json']") : null;
        var statusNode = form ? form.querySelector("[data-analysis-status]") : null;
        var awaitingAnalysisSubmit = false;

        function setStatus(message) {
            if (statusNode) {
                statusNode.textContent = message || "";
            }
        }

        function normalizeText(value) {
            return String(value || "").replace(/\s+/g, " ").trim();
        }

        function normalizeMultilineText(value) {
            return String(value || "")
                .split(/\r?\n/)
                .map(function (line) { return normalizeText(line); })
                .filter(function (line) { return line; })
                .join("\n");
        }

        var pdfJsPromise = null;
        var TESSERACT_SCRIPT_URL = "/static/vendor/tesseract/tesseract.min.js";
        var TESSERACT_OPTIONS = {
            workerPath: "/static/vendor/tesseract/worker.min.js",
            corePath: "/static/vendor/tesseract/core",
            langPath: "/static/vendor/tesseract/tessdata"
        };

        function loadBrowserLibrary(globalName, source, integrity) {
            var loaded = window[globalName];
            var promiseKey = "__clinicLibraryPromise_" + globalName;
            if (loaded) return Promise.resolve(loaded);
            if (window[promiseKey]) return window[promiseKey];

            var script = document.createElement("script");
            script.src = source;
            if (integrity) {
                script.integrity = integrity;
                script.crossOrigin = "anonymous";
            }
            script.async = true;
            window[promiseKey] = new Promise(function (resolve, reject) {
                script.onload = function () {
                    var library = window[globalName];
                    if (library) resolve(library);
                    else reject(new Error("No se pudo inicializar la lectura automatica."));
                };
                script.onerror = function () {
                    reject(new Error("No se pudo descargar el componente de lectura automatica."));
                };
                document.head.appendChild(script);
            }).catch(function (error) {
                delete window[promiseKey];
                if (script.parentNode) script.parentNode.removeChild(script);
                throw error;
            });
            return window[promiseKey];
        }

        function loadPdfJs() {
            if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
            if (pdfJsPromise) return pdfJsPromise;
            var version = window.ESPIRO_CLIENT_VERSION || "";
            var suffix = version ? "?v=" + encodeURIComponent(version) : "";
            pdfJsPromise = import("/static/vendor/pdfjs/pdf.min.mjs" + suffix).then(function (module) {
                var library = module.default || module;
                if (library && library.GlobalWorkerOptions) {
                    library.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.mjs" + suffix;
                }
                window.pdfjsLib = library;
                return library;
            }).catch(function (error) {
                pdfJsPromise = null;
                throw error;
            });
            return pdfJsPromise;
        }

        function groupPdfTextItems(items, pageNumber) {
            var grouped = [];
            for (var i = 0; i < items.length; i += 1) {
                var item = items[i];
                var text = normalizeText(item.str);
                if (!text) {
                    continue;
                }
                var x = item.transform && item.transform.length > 4 ? item.transform[4] : 0;
                var y = item.transform && item.transform.length > 5 ? item.transform[5] : 0;
                var existing = null;
                for (var j = 0; j < grouped.length; j += 1) {
                    if (Math.abs(grouped[j].y - y) < 3) {
                        existing = grouped[j];
                        break;
                    }
                }
                if (!existing) {
                    existing = { page: pageNumber, y: y, textParts: [] };
                    grouped.push(existing);
                }
                existing.textParts.push({ x: x, text: text });
            }
            grouped.sort(function (a, b) { return a.y - b.y; });
            return grouped.map(function (line) {
                line.textParts.sort(function (a, b) { return a.x - b.x; });
                return {
                    page: line.page,
                    y: line.y,
                    text: normalizeText(line.textParts.map(function (part) { return part.text; }).join(" ")),
                };
            }).filter(function (line) { return line.text; });
        }

        async function renderPdfPageToCanvas(page) {
            var viewport = page.getViewport({ scale: 2 });
            var canvas = document.createElement("canvas");
            var context = canvas.getContext("2d");
            canvas.width = viewport.width;
            canvas.height = viewport.height;
            await page.render({ canvasContext: context, viewport: viewport }).promise;
            return canvas;
        }

        async function extractPdfPayload(file) {
            var pdfjsLib = await loadPdfJs();
            var buffer = await file.arrayBuffer();
            var pdf = await pdfjsLib.getDocument({ data: buffer }).promise;
            var lines = [];
            for (var pageNumber = 1; pageNumber <= Math.min(pdf.numPages, 3); pageNumber += 1) {
                var page = await pdf.getPage(pageNumber);
                var textContent = await page.getTextContent();
                var pageLines = groupPdfTextItems(textContent.items || [], pageNumber);
                lines = lines.concat(pageLines);
            }
            var joinedText = normalizeMultilineText(lines.map(function (line) { return line.text; }).join("\n"));
            if (joinedText.length >= 40) {
                return { source: "browser-pdf-text", text: joinedText, lines: lines };
            }

            var ocrLines = [];
            var tesseract = await loadBrowserLibrary(
                "Tesseract",
                TESSERACT_SCRIPT_URL
            );
            for (var index = 1; index <= Math.min(pdf.numPages, 2); index += 1) {
                var ocrPage = await pdf.getPage(index);
                var canvas = await renderPdfPageToCanvas(ocrPage);
                var result = await tesseract.recognize(canvas, "spa+eng", TESSERACT_OPTIONS);
                var extractedLines = (((result || {}).data || {}).lines || []).map(function (line) {
                    return {
                        page: index,
                        y: line.bbox ? line.bbox.y0 : 0,
                        text: normalizeText(line.text),
                    };
                }).filter(function (line) { return line.text; });
                ocrLines = ocrLines.concat(extractedLines);
            }
            return {
                source: "browser-pdf-ocr",
                text: normalizeMultilineText(ocrLines.map(function (line) { return line.text; }).join("\n")),
                lines: ocrLines,
            };
        }

        async function extractImagePayload(file) {
            var tesseract = await loadBrowserLibrary(
                "Tesseract",
                TESSERACT_SCRIPT_URL
            );
            var result = await tesseract.recognize(file, "spa+eng", TESSERACT_OPTIONS);
            var lines = (((result || {}).data || {}).lines || []).map(function (line) {
                return {
                    page: 1,
                    y: line.bbox ? line.bbox.y0 : 0,
                    text: normalizeText(line.text),
                };
            }).filter(function (line) { return line.text; });
            return {
                source: "browser-image-ocr",
                text: normalizeMultilineText(lines.map(function (line) { return line.text; }).join("\n")),
                lines: lines,
            };
        }

        async function ensureAnalysisPayload() {
            if (!fileInput || !fileInput.files || !fileInput.files.length || !payloadField) {
                return;
            }
            var file = fileInput.files[0];
            if (payloadField.value && payloadField.dataset.filename === file.name && payloadField.dataset.size === String(file.size)) {
                return;
            }
            setStatus("Analizando archivo antes de guardarlo...");
            var payload = file.type === "application/pdf" || /\.pdf$/i.test(file.name)
                ? await extractPdfPayload(file)
                : await extractImagePayload(file);
            payloadField.value = JSON.stringify(payload);
            payloadField.dataset.filename = file.name;
            payloadField.dataset.size = String(file.size);
            setStatus(payload.text ? "Analisis automatico listo para guardar." : "No se pudo extraer texto util automaticamente.");
        }

        if (fileInput && payloadField) {
            fileInput.addEventListener("change", function () {
                payloadField.value = "";
                delete payloadField.dataset.filename;
                delete payloadField.dataset.size;
                if (fileInput.files && fileInput.files.length) {
                    ensureAnalysisPayload().catch(function (error) {
                        setStatus("No se pudo analizar el archivo automaticamente: " + error.message);
                    });
                } else {
                    setStatus("");
                }
            });
            form.addEventListener("submit", function (event) {
                if (awaitingAnalysisSubmit) {
                    awaitingAnalysisSubmit = false;
                    return;
                }
                if (!fileInput.files || !fileInput.files.length) {
                    return;
                }
                event.preventDefault();
                ensureAnalysisPayload()
                    .catch(function (error) {
                        setStatus("No se pudo analizar el archivo automaticamente: " + error.message);
                    })
                    .then(function () {
                        // Defer the second submit until the current submit event
                        // has finished dispatching. Calling requestSubmit()
                        // re-entrantly is a no-op in Chromium, which left the
                        // "Guardar resultado" button doing nothing once the
                        // browser analysis payload was already cached.
                        window.setTimeout(function () {
                            awaitingAnalysisSubmit = true;
                            if (typeof form.requestSubmit === "function") {
                                form.requestSubmit();
                            } else {
                                form.submit();
                            }
                        }, 0);
                    });
            });
        }
    })();
