(function () {
    "use strict";

    // Compatibility shims for older clinic workstations (e.g. Windows 7 era browsers).
    if (typeof window.globalThis === "undefined") window.globalThis = window;
    if (typeof Promise !== "undefined" && !Promise.withResolvers) {
        Promise.withResolvers = function () {
            var resolve;
            var reject;
            var promise = new Promise(function (resolveFn, rejectFn) {
                resolve = resolveFn;
                reject = rejectFn;
            });
            return { promise: promise, resolve: resolve, reject: reject };
        };
    }
    if (window.NodeList && !NodeList.prototype.forEach) {
        NodeList.prototype.forEach = Array.prototype.forEach;
    }

    function getCsrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) return meta.content;
        var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
        if (input && input.value) return input.value;
        var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : "";
    }

    function buildInlineFormData(form) {
        var data = form ? new FormData(form) : new FormData();
        var action;
        var encounterId;
        var fieldName;
        if (!form || !form.getAttribute) return data;
        action = form.getAttribute("data-inline-action");
        if (action && !data.has("action")) data.append("action", action);
        encounterId = form.getAttribute("data-inline-encounter-id");
        if (encounterId && !data.has("encounter_id")) data.append("encounter_id", encounterId);
        fieldName = form.getAttribute("data-inline-field-name");
        if (fieldName && !data.has("field_name")) data.append("field_name", fieldName);
        if (form.hasAttribute("data-vitals-group") && !data.has("vitals_group")) {
            data.append("vitals_group", form.getAttribute("data-vitals-group"));
        }
        return data;
    }

    function eachElement(selector, root, callback) {
        var scope = root || document;
        var elements;
        var i;
        if (!scope || !scope.querySelectorAll) return;
        elements = scope.querySelectorAll(selector);
        for (i = 0; i < elements.length; i += 1) {
            callback(elements[i]);
        }
    }

    function applyDataWidths(root) {
        eachElement("[data-width]", root || document, function (element) {
            var value = parseFloat(element.getAttribute("data-width"));
            if (isNaN(value)) return;
            value = Math.max(0, Math.min(100, value));
            element.style.width = value + "%";
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", function () { applyDataWidths(document); });
    } else {
        applyDataWidths(document);
    }

    window.espiroGetCsrfToken = getCsrfToken;
    window.espiroBuildInlineFormData = buildInlineFormData;
    window.espiroApplyDataWidths = applyDataWidths;
    window.ESPIRO_CLIENT_VERSION = (document.body && document.body.getAttribute("data-client-version")) || "";
    window.addEventListener("clinic:version-mismatch", function () {
        if (document.getElementById("clinic-version-update")) return;
        var notice = document.createElement("div");
        notice.id = "clinic-version-update";
        notice.className = "clinic-version-update";
        notice.setAttribute("role", "status");
        var message = document.createElement("span");
        message.textContent = "Hay una versión nueva de la clínica. Actualizá la página para mantener la sincronización.";
        var button = document.createElement("button");
        button.type = "button";
        button.className = "clinic-version-update-button";
        button.textContent = "Actualizar";
        button.addEventListener("click", function () { window.location.reload(); });
        notice.appendChild(message);
        notice.appendChild(button);
        document.body.appendChild(notice);
    });

    document.addEventListener("click", function (event) {
        var target = event.target && event.target.closest ? event.target : null;
        var confirmTarget = target ? target.closest("button[data-confirm], a[data-confirm], input[data-confirm]") : null;
        if (confirmTarget) {
            var message = confirmTarget.getAttribute("data-confirm");
            if (message && !window.confirm(message)) {
                event.preventDefault();
                event.stopPropagation();
                return;
            }
        }
        var printButton = target ? target.closest("[data-print-page]") : null;
        if (printButton) {
            window.print();
        }
    }, true);

    document.addEventListener("change", function (event) {
        var target = event.target;
        if (!target || !target.closest) return;
        var autoSubmit = target.closest("[data-auto-submit]");
        if (!autoSubmit) return;
        var autoForm = autoSubmit.form || autoSubmit.closest("form");
        if (!autoForm) return;
        if (typeof autoForm.requestSubmit === "function") {
            autoForm.requestSubmit();
        } else {
            autoForm.submit();
        }
    });

    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!form || !form.getAttribute) return;
        var message = form.getAttribute("data-confirm");
        if (message && !window.confirm(message)) {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);

    var topbar = document.getElementById("site-topbar");
    if (topbar) {
        var currentMode = topbar.getAttribute("data-work-mode") || "espirometrista";
        var applyMode = function (mode) {
            if (topbar.setAttribute) topbar.setAttribute("data-work-mode", mode);
            eachElement("[data-work-mode-visible]", document, function (element) {
                var visibleModes = (element.getAttribute("data-work-mode-visible") || "").split(" ");
                element.hidden = visibleModes.indexOf(mode) === -1;
            });
            eachElement("[data-work-mode-edit-only]", document, function (element) {
                element.hidden = mode !== "espirometrista";
            });
            eachElement("[data-work-mode-read-only]", document, function (element) {
                element.hidden = mode === "espirometrista";
            });
        };
        applyMode(currentMode);

        document.addEventListener("click", function (event) {
            var target = event.target;
            var trigger = target && target.closest ? target.closest("[data-logout-dialog-open]") : null;
            var dialog;
            if (!trigger) return;
            dialog = document.getElementById("session-logout-dialog");
            if (!dialog) return;
            if (typeof dialog.showModal === "function") {
                dialog.showModal();
            } else if (dialog.setAttribute) {
                // Older browsers (e.g. Windows 7 era) may lack <dialog> support.
                dialog.setAttribute("open", "open");
                dialog.setAttribute("data-fallback-open", "1");
            }
        });
        document.addEventListener("click", function (event) {
            var target = event.target;
            var dialog = document.getElementById("session-logout-dialog");
            var cancel;
            if (!dialog || !dialog.hasAttribute("data-fallback-open")) return;
            cancel = target && target.closest ? target.closest("form[method='dialog'] button, [data-logout-dialog-close]") : null;
            if (cancel) {
                if (event.preventDefault) event.preventDefault();
                dialog.removeAttribute("open");
                dialog.removeAttribute("data-fallback-open");
            }
        });
    }

    // Prefetch visible navigation on hover/focus when the browser does not
    // support Speculation Rules (Chrome/Edge use the rules from base.html).
    var speculationRulesEnabled = document.documentElement.getAttribute("data-speculation-rules") !== "off";
    var speculationSupported = !!(window.HTMLScriptElement && HTMLScriptElement.supports && HTMLScriptElement.supports("speculationrules"));
    if (speculationRulesEnabled && !speculationSupported) {
        var prefetched = Object.create(null);
        var prefetchTimer = null;
        var canPrefetch = function (link) {
            if (!link || !link.href) return false;
            if (link.hasAttribute("download") || link.hasAttribute("data-no-prefetch")) return false;
            if (link.hidden) return false;
            if (!link.closest || !link.closest(".topbar .nav")) return false;
            if (link.classList && link.classList.contains("current")) return false;
            if (link.target && link.target !== "_self") return false;
            if (link.origin !== window.location.origin) return false;
            if (link.pathname === window.location.pathname && link.search === window.location.search) return false;
            if (/^\/(logout|login|admin|healthz)/.test(link.pathname)) return false;
            if (navigator.connection && (navigator.connection.saveData || /(^|-)2g$/.test(navigator.connection.effectiveType || ""))) return false;
            return !prefetched[link.href];
        };
        var prefetchLink = function (link) {
            if (!canPrefetch(link)) return;
            prefetched[link.href] = true;
            var hint = document.createElement("link");
            hint.rel = "prefetch";
            hint.href = link.href;
            hint.setAttribute("data-clinic-prefetch", "1");
            document.head.appendChild(hint);
        };
        var schedulePrefetch = function (link) {
            if (!canPrefetch(link)) return;
            window.clearTimeout(prefetchTimer);
            prefetchTimer = window.setTimeout(function () { prefetchLink(link); }, 70);
        };
        var closestLink = function (target) {
            return target && target.closest ? target.closest("a[href]") : null;
        };
        document.addEventListener("pointerover", function (event) {
            schedulePrefetch(closestLink(event.target));
        });
        document.addEventListener("pointerout", function (event) {
            if (closestLink(event.target)) window.clearTimeout(prefetchTimer);
        });
        document.addEventListener("focusin", function (event) {
            schedulePrefetch(closestLink(event.target));
        });
    }
})();
