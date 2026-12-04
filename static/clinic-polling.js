(function () {
    "use strict";

    if (window.EspiroPolling) return;
    var registered = Object.create(null);

    function start(options) {
        var url = options.url;
        if (!url || registered[url] || !window.XMLHttpRequest) return;
        registered[url] = true;

        var timer = null;
        var request = null;
        var failures = 0;
        var active = false;
        var pagePresent = true;
        var stopped = false;
        var firstDelay = options.initialDelay === undefined ? options.interval : options.initialDelay;
        var destination = document.createElement("a");
        destination.href = url;

        function schedule(delay) {
            timer = window.setTimeout(function () {
                timer = null;
                poll();
            }, delay);
        }

        function pause() {
            active = false;
            if (timer !== null) {
                window.clearTimeout(timer);
                timer = null;
            }
            if (request !== null) {
                var pending = request;
                request = null;
                pending.onloadend = null;
                pending.abort();
            }
        }

        function syncVisibility(delay) {
            if (stopped || !pagePresent || document.visibilityState === "hidden" || document.hidden) {
                pause();
            } else if (!active) {
                active = true;
                schedule(delay);
            }
        }

        function poll() {
            if (!active || request !== null) return;
            if (document.visibilityState === "hidden" || document.hidden) {
                pause();
                return;
            }

            var xhr = new XMLHttpRequest();
            request = xhr;
            xhr.open("GET", url, true);
            xhr.timeout = 20000;
            xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
            xhr.onloadend = function () {
                if (request !== xhr) return;
                request = null;
                if (!active) return;

                // An expired session can arrive as a 200 HTML login page after a redirect.
                if ((xhr.responseURL && xhr.responseURL !== destination.href) ||
                        xhr.status === 401 || xhr.status === 403 || xhr.status === 404) {
                    stopped = true;
                    pause();
                    return;
                }

                var payload = null;
                if (xhr.status === 200) {
                    try {
                        payload = JSON.parse(xhr.responseText);
                    } catch (error) {}
                }
                if (payload && options.onData(payload) !== false) {
                    failures = 0;
                    schedule(options.interval);
                } else {
                    failures = Math.min(failures + 1, 6);
                    schedule(Math.min(options.interval * Math.pow(2, failures), 300000));
                }
            };
            xhr.send();
        }

        document.addEventListener("visibilitychange", function () {
            syncVisibility(0);
        });
        window.addEventListener("pagehide", function () {
            pagePresent = false;
            pause();
        });
        window.addEventListener("pageshow", function () {
            pagePresent = true;
            syncVisibility(0);
        });
        syncVisibility(firstDelay);
    }

    window.EspiroPolling = { start: start };
})();
