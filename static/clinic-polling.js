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
        var lastRequestStarted = 0;
        var active = false;
        var pagePresent = true;
        var stopped = false;
        var firstDelay = options.initialDelay === undefined ? options.interval : options.initialDelay;
        var destination = document.createElement("a");
        destination.href = url;

        function clearTimer() {
            if (timer !== null) {
                window.clearTimeout(timer);
                timer = null;
            }
        }

        function schedule(delay) {
            clearTimer();
            timer = window.setTimeout(function () {
                timer = null;
                poll();
            }, delay);
        }

        function pause() {
            active = false;
            clearTimer();
            if (request !== null) {
                var pending = request;
                request = null;
                pending.onloadend = null;
                pending.abort();
            }
        }

        function refresh() {
            if (!active) return;
            if (options.onResume) options.onResume();
            if (request === null) schedule(0);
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
            lastRequestStarted = Date.now();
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
                    if (options.onStop) options.onStop();
                    return;
                }

                var payload = null;
                if (xhr.status === 200) {
                    try {
                        payload = JSON.parse(xhr.responseText);
                    } catch (error) {}
                }
                var nextDelay = false;
                try {
                    if (payload) nextDelay = options.onData(payload);
                } finally {
                    scheduleNext(nextDelay);
                }
            };
            xhr.send();
        }

        function scheduleNext(nextDelay) {
            if (nextDelay !== false) {
                failures = 0;
                schedule(typeof nextDelay === "number" ? nextDelay : options.interval);
            } else {
                failures = Math.min(failures + 1, 6);
                schedule(Math.min(options.interval * Math.pow(2, failures), 300000));
            }
        }

        function resume() {
            if (!active && options.onResume) options.onResume();
            syncVisibility(0);
        }

        document.addEventListener("visibilitychange", resume);
        window.addEventListener("pagehide", function () {
            pagePresent = false;
            pause();
        });
        window.addEventListener("pageshow", function () {
            pagePresent = true;
            resume();
        });
        if (options.refreshOnFocus) {
            window.addEventListener("focus", function () {
                if (lastRequestStarted && failures === 0 && Date.now() - lastRequestStarted >= options.interval) {
                    refresh();
                }
            });
        }
        syncVisibility(firstDelay);
        return refresh;
    }

    window.EspiroPolling = { start: start };
})();
