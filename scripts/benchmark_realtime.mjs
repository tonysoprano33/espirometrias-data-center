import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { setTimeout as sleep } from "node:timers/promises";

const { chromium } = createRequire(import.meta.url)("playwright");
const pollingSource = readFileSync("static/clinic-polling.js", "utf8");
const realtimeSource = readFileSync("static/clinic-realtime.js", "utf8");
const calls = new Map();
const behaviors = new Map();

function record(group, kind) {
    const key = group + "/" + kind;
    const values = calls.get(key) || [];
    values.push(performance.now());
    calls.set(key, values);
}

const html = `<!doctype html><html><head><meta charset="utf-8"></head><body>
<script>window.ESPIRO_CLIENT_VERSION = "test-v1";</script>
<script id="clinic-realtime-config" type="application/json">{"tokenUrl":"/token","clientVersion":"test-v1"}</script>
<script src="/static/clinic-polling.js"></script>
<script src="/static/clinic-realtime.js"></script>
<div data-review-queue-controls><button data-refresh-review-queue>Actualizar cola</button>
<label><input type="checkbox" data-review-queue-continuous> Mantener viva</label>
<p data-review-queue-idle hidden>Cola en pausa por inactividad.</p></div>
<script>
    window.mockRealtimeChannels = [];
    window.mockTokenRenewalCount = 0;
    window.mockVersionMismatch = false;
    window.mockBroadcast = function (times) {
        times = times || 1;
        window.mockRealtimeChannels.filter(function (channel) { return !channel.removed && channel.joined; })
            .forEach(function (channel) {
                for (var index = 0; index < times; index += 1) {
                    channel.handlers.forEach(function (handler) { handler({ payload: { version: index } }); });
                }
            });
    };
    window.supabase = {
        createClient: function () {
            var client = {
                realtime: { setAuth: function () { client.authRefreshes = (client.authRefreshes || 0) + 1; }, disconnect: function () {} },
                channel: function (topic, config) {
                    var channel = { topic: topic, config: config, handlers: [], removed: false, joined: false };
                    channel.on = function (_type, _filter, handler) { channel.handlers.push(handler); return channel; };
                    channel.subscribe = function (callback) {
                        window.mockRealtimeChannels.push(channel);
                        var status = window.mockStatusSequence.length ? window.mockStatusSequence.shift() : "SUBSCRIBED";
                        window.setTimeout(function () {
                            channel.joined = status === "SUBSCRIBED";
                            callback(status);
                        }, 5);
                        return channel;
                    };
                    return channel;
                },
                removeChannel: function (channel) { channel.removed = true; channel.joined = false; return Promise.resolve("ok"); }
            };
            return client;
        }
    };
    window.setPollerHidden = function (hidden) {
        window.pollerHidden = hidden;
        document.dispatchEvent(new Event("visibilitychange"));
    };
    window.clientStopped = false;
    var realtime = null;
    var poller = window.EspiroPolling.start({
        url: "/state",
        interval: 60000,
        initialDelay: 1000,
        idleAfter: 300000,
        clientVersion: window.ESPIRO_CLIENT_VERSION,
        onData: function (payload) { window.lastState = payload.state; return 60000; },
        onIdleChange: function (idle) { document.querySelector("[data-review-queue-idle]").hidden = !idle; },
        onActive: function () { if (realtime) realtime.resume(); },
        onSuspend: function () { if (realtime) realtime.suspend(); },
        onStop: function () { window.clientStopped = true; },
        onVersionMismatch: function () { window.dispatchEvent(new Event("clinic:version-mismatch")); }
    });
    realtime = window.EspiroRealtime.start({ poller: poller, topic: "clinic:agenda" });
    document.querySelector("[data-review-queue-continuous]").addEventListener("change", function (event) {
        poller.setContinuous(event.target.checked);
    });
</script></body></html>`;

const server = createServer(async (request, response) => {
    const url = new URL(request.url, "http://localhost");
    const group = request.headers["x-synthetic-context"] || "unknown";
    if (url.pathname === "/static/clinic-polling.js") {
        response.writeHead(200, { "Content-Type": "application/javascript" });
        response.end(pollingSource);
        return;
    }
    if (url.pathname === "/static/clinic-realtime.js") {
        response.writeHead(200, { "Content-Type": "application/javascript" });
        response.end(realtimeSource);
        return;
    }
    if (url.pathname === "/token") {
        record(group, "token");
        const behavior = behaviors.get(group) || {};
        const count = (calls.get(group + "/token") || []).length;
        const status = behavior.tokenStatusAfterFirst && count > 1 ? behavior.tokenStatusAfterFirst : (behavior.tokenStatus || 200);
        const serverVersion = behavior.serverVersion || "test-v1";
        response.writeHead(status, {
            "Content-Type": "application/json",
            "Cache-Control": "private, no-store",
            "X-Clinic-Server-Version": serverVersion,
        });
        if (status === 200) {
            response.end(JSON.stringify({
                enabled: true,
                url: "https://example.supabase.co",
                publishableKey: "sb_publishable_synthetic",
                token: "synthetic-jwt",
                expiresAt: Math.floor(Date.now() / 1000) + 900,
                topics: ["clinic:agenda"],
                clientVersion: "test-v1",
            }));
        } else {
            response.end(JSON.stringify({ error: "synthetic" }));
        }
        return;
    }
    if (url.pathname === "/state") {
        record(group, "state");
        const behavior = behaviors.get(group) || {};
        if (behavior.stateDelay) await sleep(behavior.stateDelay);
        response.writeHead(200, {
            "Content-Type": "application/json",
            "Cache-Control": "private, no-store",
            "X-Clinic-Server-Version": "test-v1",
        });
        response.end(JSON.stringify({ ok: true, state: (calls.get(group + "/state") || []).length }));
        return;
    }
    response.writeHead(200, { "Content-Type": "text/html" });
    response.end(html);
});

await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const baseUrl = "http://127.0.0.1:" + server.address().port;
const browser = await chromium.launch({ executablePath: process.env.POLLING_CHROMIUM_PATH });
const pages = [];
const count = (group, kind) => (calls.get(group + "/" + kind) || []).length;

async function open(group, { hidden = false, statusSequence = [], behavior = {}, clock = true } = {}) {
    const page = await browser.newPage({ extraHTTPHeaders: { "X-Synthetic-Context": group } });
    pages.push(page);
    behaviors.set(group, behavior);
    await page.addInitScript(({ initiallyHidden, statuses }) => {
        window.pollerHidden = initiallyHidden;
        window.mockStatusSequence = statuses;
        Object.defineProperty(document, "hidden", { get: () => window.pollerHidden });
        Object.defineProperty(document, "visibilityState", { get: () => window.pollerHidden ? "hidden" : "visible" });
        window.setPollerHidden = value => {
            window.pollerHidden = value;
            document.dispatchEvent(new Event("visibilitychange"));
        };
    }, { initiallyHidden: hidden, statuses: statusSequence });
    if (clock) await page.clock.install();
    await page.goto(baseUrl + "/");
    return page;
}

async function waitFor(group, kind, expected) {
    for (let index = 0; index < 150 && count(group, kind) < expected; index += 1) await sleep(20);
    assert.equal(count(group, kind), expected, group + " " + kind);
}

async function advanceWithActivity(page, duration) {
    let remaining = duration;
    let activity = 0;
    while (remaining > 240000) {
        await page.clock.runFor(240000);
        activity += 1;
        await page.mouse.move(20 + activity, 60);
        remaining -= 240000;
    }
    if (remaining > 0) await page.clock.runFor(remaining);
    activity += 1;
    await page.mouse.move(20 + activity, 60);
}

async function closePage(page) {
    await page.evaluate(() => window.dispatchEvent(new Event("pagehide"))).catch(() => {});
    await page.close();
}

async function verifyIdleAndResume() {
    const page = await open("idle-resume");
    await page.clock.runFor(30);
    await waitFor("idle-resume", "token", 1);
    await waitFor("idle-resume", "state", 1);
    await page.clock.runFor(300100);
    assert.equal(count("idle-resume", "state"), 1, "no GET while page remains visible but idle");
    assert.equal(count("idle-resume", "token"), 1, "no token renewal while idle");
    assert.equal(await page.evaluate(() => window.mockRealtimeChannels.filter(channel => !channel.removed).length), 0);
    assert(await page.locator("[data-review-queue-idle]").isVisible());
    await page.mouse.move(30, 40);
    await page.clock.runFor(30);
    await waitFor("idle-resume", "token", 2);
    await waitFor("idle-resume", "state", 2);
    assert.equal(await page.evaluate(() => window.mockRealtimeChannels.filter(channel => !channel.removed && channel.joined).length), 1);
    console.log("Realtime idle OK: one initial sync, no requests or token renewals after five quiet minutes, reconnect and resync on trusted activity.");
    await closePage(page);
}

async function verifyEventFanout() {
    for (const clientCount of [1, 2, 5, 10]) {
        const group = "fanout-" + clientCount;
        const cohort = await Promise.all(Array.from({ length: clientCount }, (_, index) => open(group + "-client-" + index)));
        await Promise.all(cohort.map(async (_page, index) => {
            await waitFor(group + "-client-" + index, "token", 1);
            await waitFor(group + "-client-" + index, "state", 1);
        }));
        await Promise.all(cohort.map(page => page.evaluate(() => window.mockBroadcast(4))));
        for (let index = 0; index < clientCount; index += 1) {
            await waitFor(group + "-client-" + index, "state", 2);
            assert.equal(count(group + "-client-" + index, "state"), 2, "duplicate/out-of-order invalidations coalesce");
        }
        const estimatedMessages = 1 + clientCount;
        console.log(JSON.stringify({ scenario: "synthetic_broadcast", clients: clientCount, messagesForOneEvent: estimatedMessages, stateGetsPerClient: 1 }));
        await Promise.all(cohort.map(closePage));
    }
    console.log("Fanout OK: 1/2/5/10 synthetic clients each make one state request per grouped event, not per duplicate notification.");
}

async function verifyFallbackRecovery() {
    const page = await open("fallback-recovery", { statusSequence: ["CHANNEL_ERROR", "SUBSCRIBED"] });
    await page.clock.runFor(50);
    await waitFor("fallback-recovery", "state", 1);
    await page.clock.runFor(1300);
    await waitFor("fallback-recovery", "token", 2);
    await waitFor("fallback-recovery", "state", 2);
    await page.clock.runFor(60000);
    assert.equal(count("fallback-recovery", "state"), 2, "polling stops when Realtime recovers");
    assert.equal(await page.evaluate(() => window.mockRealtimeChannels.filter(channel => !channel.removed && channel.joined).length), 1);
    console.log("Fallback OK: channel error activates one state sync; healthy resubscription disables periodic polling.");
    await closePage(page);
}

async function verifyAuthorizationAndVersion() {
    const denied = await open("forbidden", { behavior: { tokenStatus: 403 } });
    await denied.clock.runFor(30);
    await waitFor("forbidden", "token", 1);
    await denied.clock.runFor(360000);
    assert.equal(count("forbidden", "state"), 0, "forbidden channel never falls back to clinic data");
    assert.equal(await denied.evaluate(() => window.clientStopped), true);

    const stale = await open("stale-client", { behavior: { serverVersion: "new-server" } });
    await stale.clock.runFor(30);
    await waitFor("stale-client", "token", 1);
    await stale.clock.runFor(360000);
    assert.equal(count("stale-client", "state"), 0, "stale bundle stops its data requests");
    assert.equal(await stale.evaluate(() => window.clientStopped), true);
    console.log("Authorization/version OK: 403 and version mismatch stop both transport and fallback without leaking state.");
    await Promise.all([closePage(denied), closePage(stale)]);
}

async function verifySessionExpiry() {
    const page = await open("session-expiry", { behavior: { tokenStatusAfterFirst: 403 } });
    await page.locator("[data-review-queue-continuous]").check();
    await page.clock.runFor(30);
    await waitFor("session-expiry", "token", 1);
    await waitFor("session-expiry", "state", 1);
    await advanceWithActivity(page, 871000);
    await waitFor("session-expiry", "token", 2);
    assert.equal(await page.evaluate(() => window.clientStopped), true);
    assert.equal(count("session-expiry", "state"), 1, "expired session does not resume polling");
    assert.equal(await page.evaluate(() => window.mockRealtimeChannels.every(channel => channel.removed)), true);
    console.log("Session expiry OK: token renewal denial closes Realtime and does not enable fallback.");
    await closePage(page);
}

async function verifyHiddenPage() {
    const page = await open("hidden-page", { hidden: true });
    await page.clock.runFor(900000);
    assert.equal(count("hidden-page", "token"), 0);
    assert.equal(count("hidden-page", "state"), 0);
    await page.evaluate(() => window.setPollerHidden(false));
    await page.clock.runFor(30);
    await waitFor("hidden-page", "token", 1);
    await waitFor("hidden-page", "state", 1);
    console.log("Hidden page OK: zero network in background and one resync on return.");
    await closePage(page);
}

async function verifyQueuedTriggerCancelledOnHide() {
    const page = await open("queued-trigger-hide", { behavior: { stateDelay: 1000 } });
    await page.clock.runFor(30);
    await waitFor("queued-trigger-hide", "token", 1);
    await waitFor("queued-trigger-hide", "state", 1);
    await page.evaluate(() => window.mockBroadcast());
    await page.clock.runFor(200);
    await page.evaluate(() => window.setPollerHidden(true));
    await sleep(1100);
    await page.clock.runFor(50);
    assert.equal(count("queued-trigger-hide", "state"), 1, "queued event is discarded when hidden");

    await page.evaluate(() => window.setPollerHidden(false));
    await page.clock.runFor(50);
    await waitFor("queued-trigger-hide", "token", 2);
    await waitFor("queued-trigger-hide", "state", 2);
    await sleep(1100);
    await page.clock.runFor(50);
    assert.equal(count("queued-trigger-hide", "state"), 2, "return causes one sync, not a stale queued duplicate");
    console.log("Queued refresh cancellation OK: hiding aborts pending work, return makes one sync only.");
    await closePage(page);
}

try {
    await verifyIdleAndResume();
    await verifyEventFanout();
    await verifyFallbackRecovery();
    await verifyAuthorizationAndVersion();
    await verifySessionExpiry();
    await verifyHiddenPage();
    await verifyQueuedTriggerCancelledOnHide();
} finally {
    await Promise.all(pages.map(page => page.close().catch(() => {})));
    await browser.close();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
}
