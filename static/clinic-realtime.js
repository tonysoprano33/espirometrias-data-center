(function () {
    "use strict";

    if (window.EspiroRealtime) return;

    var sdkClientVersion = window.ESPIRO_CLIENT_VERSION || "";
    var sdkUrl = "/static/vendor/supabase/supabase.min.js" + (sdkClientVersion ? "?v=" + encodeURIComponent(sdkClientVersion) : "");
    var sdkPromise = null;

    function loadSdk() {
        if (window.supabase && window.supabase.createClient) return Promise.resolve();
        if (sdkPromise) return sdkPromise;
        sdkPromise = new Promise(function (resolve, reject) {
            var script = document.createElement("script");
            script.src = sdkUrl;
            script.async = true;
            script.onload = function () {
                if (window.supabase && window.supabase.createClient) resolve();
                else reject(new Error("Supabase client did not load"));
            };
            script.onerror = function () {
                sdkPromise = null;
                reject(new Error("Supabase client failed to load"));
            };
            document.head.appendChild(script);
        });
        return sdkPromise;
    }

    function dispatchVersionMismatch() {
        window.dispatchEvent(new CustomEvent("clinic:version-mismatch"));
    }

    function start(options) {
        var configNode = document.getElementById("clinic-realtime-config");
        var appConfig;
        try {
            appConfig = configNode ? JSON.parse(configNode.textContent || "{}") : null;
        } catch (error) {
            appConfig = null;
        }
        if (!appConfig || !appConfig.tokenUrl || !options || !options.poller || !options.topic) return null;

        var client = null;
        var channel = null;
        var active = false;
        var connected = false;
        var connecting = false;
        var generation = 0;
        var retryDelay = 1000;
        var retryTimer = null;
        var connectTimer = null;
        var tokenTimer = null;
        var eventTimer = null;

        function clearTimer(name) {
            if (name !== null) window.clearTimeout(name);
            return null;
        }

        function clearNetworkTimers() {
            retryTimer = clearTimer(retryTimer);
            connectTimer = clearTimer(connectTimer);
            tokenTimer = clearTimer(tokenTimer);
            eventTimer = clearTimer(eventTimer);
        }

        function versionHeaders() {
            var headers = { "Accept": "application/json" };
            var version = appConfig.clientVersion || window.ESPIRO_CLIENT_VERSION;
            if (version) headers["X-Clinic-Client-Version"] = version;
            return headers;
        }

        async function fetchSession() {
            var response = await fetch(appConfig.tokenUrl, {
                method: "GET",
                credentials: "same-origin",
                cache: "no-store",
                headers: versionHeaders()
            });
            if (response.redirected || response.status === 401 || response.status === 403) {
                var authError = new Error("Django session is no longer authorized");
                authError.authFailure = true;
                throw authError;
            }
            if (response.status === 404) {
                var disabledError = new Error("Realtime was disabled on the server");
                disabledError.realtimeDisabled = true;
                throw disabledError;
            }
            var serverVersion = response.headers.get("X-Clinic-Server-Version");
            var clientVersion = appConfig.clientVersion || window.ESPIRO_CLIENT_VERSION;
            if (serverVersion && clientVersion && serverVersion !== clientVersion) {
                dispatchVersionMismatch();
                var versionError = new Error("Client version is out of date");
                versionError.versionMismatch = true;
                throw versionError;
            }
            if (!response.ok) throw new Error("Realtime token endpoint returned " + response.status);
            var payload = await response.json();
            if (!payload.enabled || !payload.url || !payload.publishableKey || !payload.token) {
                throw new Error("Realtime is not configured");
            }
            if (!Array.isArray(payload.topics) || payload.topics.indexOf(options.topic) === -1) {
                throw new Error("Realtime channel is not authorized");
            }
            return payload;
        }

        function setFallback(enabled) {
            options.poller.setPolling(enabled);
        }

        function scheduleTokenRenewal(payload) {
            tokenTimer = clearTimer(tokenTimer);
            if (!active || !connected || !payload.expiresAt) return;
            var wait = Math.max(30000, payload.expiresAt * 1000 - Date.now() - 30000);
            tokenTimer = window.setTimeout(async function () {
                tokenTimer = null;
                if (!active || !connected || !client) return;
                try {
                    var renewed = await fetchSession();
                    client.realtime.setAuth(renewed.token);
                    scheduleTokenRenewal(renewed);
                } catch (error) {
                    if (error && error.authFailure) {
                        options.poller.stop("session-ended");
                        suspend();
                    } else if (error && error.versionMismatch) {
                        options.poller.stop("version-mismatch");
                        suspend();
                    } else {
                        cleanupTransport();
                        setFallback(true);
                        scheduleReconnect();
                    }
                }
            }, wait);
        }

        function cleanupTransport() {
            generation += 1;
            connected = false;
            connecting = false;
            var oldClient = client;
            var oldChannel = channel;
            client = null;
            channel = null;
            if (oldClient && oldChannel) {
                try { oldClient.removeChannel(oldChannel); } catch (error) {}
            }
            if (oldClient && oldClient.realtime) {
                try { oldClient.realtime.disconnect(); } catch (error) {}
            }
        }

        function scheduleReconnect() {
            if (!active || retryTimer !== null) return;
            var delay = Math.round(retryDelay * (0.8 + Math.random() * 0.4));
            retryDelay = Math.min(retryDelay * 2, 30000);
            retryTimer = window.setTimeout(function () {
                retryTimer = null;
                connect();
            }, delay);
        }

        function handleEvent() {
            if (!active || eventTimer !== null) return;
            eventTimer = window.setTimeout(function () {
                eventTimer = null;
                if (active && connected) options.poller.trigger();
            }, 200);
        }

        async function connect() {
            if (!active || document.hidden || connecting || connected) return;
            connecting = true;
            var currentGeneration = generation + 1;
            generation = currentGeneration;
            try {
                await loadSdk();
                if (!active || currentGeneration !== generation) return;
                var payload = await fetchSession();
                if (!active || currentGeneration !== generation) return;

                client = window.supabase.createClient(payload.url, payload.publishableKey, {
                    auth: {
                        autoRefreshToken: false,
                        detectSessionInUrl: false,
                        persistSession: false
                    }
                });
                client.realtime.setAuth(payload.token);
                channel = client
                    .channel(options.topic, { config: { private: true } })
                    .on("broadcast", { event: "state_changed" }, handleEvent);

                channel.subscribe(function (status) {
                    if (!active || currentGeneration !== generation) return;
                    if (status === "SUBSCRIBED") {
                        connectTimer = clearTimer(connectTimer);
                        connecting = false;
                        connected = true;
                        retryDelay = 1000;
                        setFallback(false);
                        options.poller.trigger();
                        scheduleTokenRenewal(payload);
                    } else if (status === "CHANNEL_ERROR" || status === "TIMED_OUT" || status === "CLOSED") {
                        connected = false;
                        connecting = false;
                        clearNetworkTimers();
                        cleanupTransport();
                        setFallback(true);
                        scheduleReconnect();
                    }
                });

                connectTimer = window.setTimeout(function () {
                    connectTimer = null;
                    if (!connected && active && currentGeneration === generation) {
                        connecting = false;
                        cleanupTransport();
                        setFallback(true);
                        scheduleReconnect();
                    }
                }, 10000);
            } catch (error) {
                if (currentGeneration === generation) {
                    connecting = false;
                    cleanupTransport();
                    if (error && error.authFailure) {
                        options.poller.stop("session-ended");
                    } else if (error && error.versionMismatch) {
                        options.poller.stop("version-mismatch");
                    } else if (error && error.realtimeDisabled) {
                        setFallback(true);
                    } else {
                        setFallback(true);
                        scheduleReconnect();
                    }
                }
            }
        }

        function resume() {
            if (document.hidden) return;
            active = true;
            setFallback(false);
            connect();
        }

        function suspend() {
            active = false;
            clearNetworkTimers();
            cleanupTransport();
            setFallback(false);
        }

        if (options.poller.isActive()) resume();

        return { resume: resume, suspend: suspend };
    }

    window.EspiroRealtime = { start: start };
})();
