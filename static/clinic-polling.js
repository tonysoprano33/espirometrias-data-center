(function () {
    "use strict";

    if (window.EspiroPolling) return;
    var registered = Object.create(null);

    function start(options) {
        options.clientVersion = options.clientVersion || window.ESPIRO_CLIENT_VERSION || "";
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
        var pollingEnabled = options.pollingEnabled !== false;
        var refreshQueued = false;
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

        function schedule(delay, force) {
            clearTimer();
            timer = window.setTimeout(function () {
                timer = null;
                poll(!!force);
            }, delay);
        }

        function pause(reason) {
            var wasActive = active;
            active = false;
            refreshQueued = false;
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
            if (wasActive && options.onSuspend) options.onSuspend(reason || "paused");
        }

        function stop(reason) {
            if (stopped) return;
            stopped = true;
            pause(reason || "stopped");
            if (options.onStop) options.onStop(reason || "stopped");
        }

        function canRun() {
            return !stopped && pagePresent && document.visibilityState !== "hidden" && !document.hidden;
        }

        function syncVisibility(delay) {
            if (!canRun() || idle) {
                pause(idle ? "idle" : "hidden");
            } else if (!active) {
                active = true;
                scheduleIdleCheck();
                if (options.onActive) options.onActive();
                if (pollingEnabled) schedule(delay);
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
            pause("idle");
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
            trigger();
        }

        function setContinuous(value) {
            continuous = !!value;
            if (idleTimer !== null) {
                window.clearTimeout(idleTimer);
                idleTimer = null;
            }
            recordActivity();
            if (active && !continuous) scheduleIdleCheck();
            if (active && request === null && pollingEnabled) schedule(0);
        }

        function trigger() {
            if (!active || idle || !canRun()) return false;
            if (request !== null) {
                refreshQueued = true;
                return true;
            }
            schedule(0, true);
            return true;
        }

        function setPolling(enabled, interval) {
            if (typeof interval === "number" && interval > 0) {
                options.interval = interval;
            }
            pollingEnabled = !!enabled;
            if (!pollingEnabled) {
                clearTimer();
            } else if (active && request === null) {
                schedule(0);
            }
        }

        function poll(force) {
            if (!active || request !== null || (!pollingEnabled && !force)) return;
            if (document.visibilityState === "hidden" || document.hidden) {
                pause("hidden");
                return;
            }
            if (checkIdle()) return;

            var xhr = new XMLHttpRequest();
            request = xhr;
            lastRequestStarted = Date.now();
            xhr.open("GET", url, true);
            xhr.timeout = 20000;
            xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
            if (options.clientVersion) {
                xhr.setRequestHeader("X-Clinic-Client-Version", options.clientVersion);
            }
            xhr.onloadend = function () {
                if (request !== xhr) return;
                request = null;
                if (!active) return;

                // An expired session can arrive as a 200 HTML login page after a redirect.
                if ((xhr.responseURL && xhr.responseURL !== destination.href) ||
                        xhr.status === 401 || xhr.status === 403 || xhr.status === 404) {
                    stop("session-ended");
                    return;
                }

                var serverVersion = xhr.getResponseHeader("X-Clinic-Server-Version");
                if (serverVersion && options.clientVersion && serverVersion !== options.clientVersion) {
                    stop("version-mismatch");
                    if (options.onVersionMismatch) options.onVersionMismatch(serverVersion);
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
                    if (refreshQueued) {
                        refreshQueued = false;
                        schedule(0, true);
                    } else if (pollingEnabled) {
                        scheduleNext(nextDelay);
                    }
                }
            };
            xhr.send();
        }

        function scheduleNext(nextDelay) {
            if (!pollingEnabled) return;
            if (nextDelay !== false) {
                failures = 0;
                var delay = typeof nextDelay === "number" ? nextDelay : options.interval;
                if (continuous && typeof options.continuousInterval === "number" && options.continuousInterval > 0) {
                    delay = options.continuousInterval;
                }
                schedule(delay);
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
            pause("pagehide");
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
        return {
            refresh: refresh,
            trigger: trigger,
            setContinuous: setContinuous,
            setPolling: setPolling,
            stop: stop,
            isActive: function () { return active && !idle && canRun(); }
        };
    }

    window.EspiroPolling = { start: start };
})();
