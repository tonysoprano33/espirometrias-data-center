(function () {
    "use strict";

    if (window.EspiroPolling) return;
    var registered = Object.create(null);

    function start(options) {
        var url = options.url;
        if (!url || registered[url] || !window.XMLHttpRequest) return;
        registered[url] = true;

        var timer = null;
        var idleTimer = null;
        var request = null;
        var failures = 0;
        var lastRequestStarted = 0;
        var active = false;
        var pagePresent = true;
        var stopped = false;
        var idle = false;
        var continuous = false;
        var lastActivity = Date.now();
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
            if (idleTimer !== null) {
                window.clearTimeout(idleTimer);
                idleTimer = null;
            }
            if (request !== null) {
                var pending = request;
                request = null;
                pending.onloadend = null;
                pending.abort();
            }
        }

        function canRun() {
            return !stopped && pagePresent && document.visibilityState !== "hidden" && !document.hidden;
        }

        function syncVisibility(delay) {
            if (!canRun() || idle) {
                pause();
            } else if (!active) {
                active = true;
                schedule(delay);
                scheduleIdleCheck();
            }
        }

        function setIdle(value) {
            if (idle === value) return;
            idle = value;
            if (options.onIdleChange) options.onIdleChange(idle);
        }

        function idleTimeRemaining() {
            return options.idleAfter - (Date.now() - lastActivity);
        }

        function checkIdle() {
            if (!options.idleAfter || continuous || idleTimeRemaining() > 0) return false;
            setIdle(true);
            pause();
            return true;
        }

        function scheduleIdleCheck() {
            if (!options.idleAfter || continuous || idleTimer !== null) return;
            idleTimer = window.setTimeout(function () {
                idleTimer = null;
                if (active && !checkIdle()) scheduleIdleCheck();
            }, Math.max(0, idleTimeRemaining()));
        }

        function recordActivity() {
            if (!canRun()) return;
            lastActivity = Date.now();
            if (idle) {
                setIdle(false);
                resume();
            }
            if (active) scheduleIdleCheck();
        }

        function refresh() {
            if (!canRun()) return;
            var wasIdle = idle;
            recordActivity();
            if (wasIdle || !active) return;
            if (options.onResume) options.onResume();
            if (request === null) schedule(0);
        }

        function setContinuous(value) {
            continuous = value;
            if (continuous && idleTimer !== null) {
                window.clearTimeout(idleTimer);
                idleTimer = null;
            }
            recordActivity();
        }

        function poll() {
            if (!active || request !== null) return;
            if (document.visibilityState === "hidden" || document.hidden) {
                pause();
                return;
            }
            if (checkIdle()) return;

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
            if (canRun() && !active) {
                lastActivity = Date.now();
                setIdle(false);
                if (options.onResume) options.onResume();
            }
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
            window.addEventListener("focus", function (event) {
                if (!event.isTrusted) return;
                if (idle || (lastRequestStarted && failures === 0 && Date.now() - lastRequestStarted >= options.interval)) {
                    refresh();
                } else {
                    recordActivity();
                }
            });
        }
        if (options.idleAfter) {
            ["pointermove", "pointerdown", "wheel", "keydown"].forEach(function (eventName) {
                document.addEventListener(eventName, function (event) {
                    if (event.isTrusted) recordActivity();
                }, { passive: true });
            });
        }
        syncVisibility(firstDelay);
        return { refresh: refresh, setContinuous: setContinuous };
    }

    window.EspiroPolling = { start: start };
})();
