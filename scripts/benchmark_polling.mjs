import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { setTimeout as sleep } from "node:timers/promises";

const { chromium } = createRequire(import.meta.url)("playwright");
const baseline = process.env.POLLING_BASELINE || "97d55c1";
const controller = readFileSync("static/clinic-polling.js", "utf8");
const routes = {
    review: {
        template: "doctor_review_detail",
        afterFile: "static/clinic/js/doctor_review_detail-1.js",
        before: ["        function pollReviewQueue()", "        function syncDoctorResultState()"],
        after: ["        function resetReviewQueueDelay(", "        function syncDoctorResultState()"],
        context: '<div data-queue-endpoint="/state"></div><div data-review-queue-controls hidden>' +
            '<button data-refresh-review-queue>Actualizar cola</button>' +
            '<label><input type="checkbox" data-review-queue-continuous> Mantener cola en vivo</label>' +
            '<p data-review-queue-idle hidden>Cola en pausa por inactividad.</p></div>' +
            '<script>var reviewQueueNode = document.querySelector("div"), queueLiveNode = null;' +
            'var queueControls = document.querySelector("[data-review-queue-controls]");' +
            'var queueRefreshButton = document.querySelector("[data-refresh-review-queue]");' +
            'var queueContinuous = document.querySelector("[data-review-queue-continuous]");' +
            'var queueIdleNote = document.querySelector("[data-review-queue-idle]");' +
            'var knownPendingIds = []; function parsePendingIds() { return []; }' +
            'var reviewQueueInterval = 60000, maxReviewQueueInterval = 300000;' +
            'var nextReviewQueueDelay = reviewQueueInterval, lastReviewQueueState = null;' +
            'function updateQueueNavigation(data) { window.lastQueueTotal = data.pending_total; }' +
            'function setQueueLiveMessage() {}</script>',
    },
    agenda: {
        template: "dashboard",
        before: ["        function pollRows()", '        addEvent(document, "click", handleAttendanceClick', "        window.setInterval(pollRows, 15000);"],
        after: ["        function applyAgendaRows(", '        addEvent(document, "click", handleAttendanceClick', "        if (window.EspiroPolling) {"],
        afterFile: "static/clinic/js/dashboard-3.js",
        afterStart: "        if (window.EspiroPolling) {",
        context: '<script>var stateUrl = "/state";' +
            'function addEvent(el, event, cb) { el.addEventListener(event, cb); }' +
            'function sameAgendaIds() { return true; } function renderedAgendaIds() { return []; }' +
            'function payloadAgendaIds() { return []; } function setAgendaSyncNotice() {}' +
            'function findRowById() { return null; }' +
            'function applyAgendaRows(data) { window.lastRow = data.rows[0].encounter_id; return true; }' +
            'function updateRow(row, data) { window.lastRow = data.encounter_id; }</script>',
    },
};

function adapter(screen, version) {
    const route = routes[screen];
    const path = "templates/clinic/" + route.template + ".html";
    let source;
    if (version === "before") {
        source = execFileSync("git", ["show", baseline + ":" + path], { encoding: "utf8" });
    } else if (version === "middle") {
        source = execFileSync("git", ["show", "HEAD:" + path], { encoding: "utf8" });
    } else if (version === "after" && route.afterFile) {
        source = readFileSync(route.afterFile, "utf8");
    } else {
        source = readFileSync(path, "utf8");
    }
    const sourceVersion = version === "before" ? "before" : "after";
    let begin;
    let finish;
    let code;
    if (version === "after" && route.afterFile && route.afterStart) {
        begin = source.indexOf(route.afterStart);
        finish = source.lastIndexOf("    })();");
        assert(begin >= 0 && finish > begin, "Missing polling registration in " + route.afterFile);
        code = source.slice(begin, finish);
    } else {
        const [start, end, setup] = route[sourceVersion];
        begin = source.indexOf(start);
        finish = source.indexOf(end, begin);
        assert(begin >= 0 && finish > begin, "Missing polling adapter in " + path);
        code = source.slice(begin, finish);
        if (setup) {
            const offset = source.indexOf(setup, finish);
            assert(offset >= 0, "Missing agenda polling registration");
            code += source.slice(offset, source.indexOf("    })();", offset));
        }
    }
    const pollingController = version === "before"
        ? ""
        : version === "middle"
            ? execFileSync("git", ["show", "HEAD:static/clinic-polling.js"], { encoding: "utf8" })
            : controller;
    return route.context + "<script>" + pollingController + "</script><script>" + code + "</script>";
}

const html = {};
for (const screen of Object.keys(routes)) {
    for (const version of ["before", "middle", "after"]) html["/" + screen + "/" + version] = adapter(screen, version);
}

const records = new Map();
const behavior = new Map();
const server = createServer(async (req, res) => {
    const url = new URL(req.url, "http://localhost");
    if (url.pathname !== "/state") {
        res.writeHead(html[url.pathname] ? 200 : 404, { "Content-Type": "text/html" });
        res.end(html[url.pathname]);
        return;
    }
    const group = req.headers["x-synthetic-context"];
    const sample = records.get(group) || [];
    sample.push(performance.now());
    records.set(group, sample);
    const { delay = 0, status = 200, changed = false } = behavior.get(group) || {};
    if (delay) await sleep(delay);
    res.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "private, no-store" });
    const total = group.endsWith("/lifecycle") ? sample.length : (changed ? 2 : 1);
    res.end(JSON.stringify({ ok: true, pending_total: total, pending_ids: [1], rows: [{ encounter_id: 1 }] }));
});

await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const baseUrl = "http://127.0.0.1:" + server.address().port;
const browser = await chromium.launch({ executablePath: process.env.POLLING_CHROMIUM_PATH });
const pages = [];
const count = name => (records.get(name) || []).length;

async function open(screen, version, label, hidden, virtual = false) {
    const name = [screen, version, label].join("/");
    const page = await browser.newPage({ extraHTTPHeaders: { "X-Synthetic-Context": name } });
    pages.push(page);
    await page.addInitScript(initialHidden => {
        window.pollerHidden = initialHidden;
        Object.defineProperty(document, "hidden", { get: () => window.pollerHidden });
        Object.defineProperty(document, "visibilityState", { get: () => window.pollerHidden ? "hidden" : "visible" });
        window.setPollerHidden = hidden => {
            window.pollerHidden = hidden;
            document.dispatchEvent(new Event("visibilitychange"));
        };
    }, hidden);
    if (virtual) await page.clock.install();
    await page.goto(baseUrl + "/" + screen + "/" + version);
    return { page, name };
}

async function waitForCount(name, expected) {
    for (let i = 0; i < 100 && count(name) < expected; i += 1) await sleep(20);
    assert.equal(count(name), expected, name);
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

async function verifyLifecycle() {
    const { page, name } = await open("review", "after", "lifecycle", true, true);
    const errors = [];
    page.on("pageerror", error => errors.push(error));
    await page.evaluate(() => {
        const checkbox = document.querySelector("[data-review-queue-continuous]");
        checkbox.checked = true;
        checkbox.dispatchEvent(new Event("change"));
    });
    await page.clock.runFor(600000);
    assert.equal(count(name), 0, "no hidden request");

    behavior.set(name, { delay: 1000 });
    await page.evaluate(() => window.setPollerHidden(false));
    await page.clock.runFor(10);
    await waitForCount(name, 1);
    await page.evaluate(() => {
        // Duplicate initialization and duplicate lifecycle events must not create another request.
        window.EspiroPolling.start({ url: "/state", interval: 1, onData() {} });
        window.setPollerHidden(false);
    });
    await page.clock.runFor(10000);
    assert.equal(count(name), 1, "no overlap while first response is pending");
    await page.evaluate(() => window.setPollerHidden(true));
    await page.clock.runFor(600000);
    assert.equal(count(name), 1, "hide cancels scheduled retry");
    assert.equal(await page.evaluate(() => window.lastQueueTotal), undefined);

    behavior.set(name, { status: 503 });
    await page.evaluate(() => window.setPollerHidden(false));
    await page.clock.runFor(10);
    await waitForCount(name, 2);
    await sleep(100);
    await page.clock.runFor(119000);
    assert.equal(count(name), 2, "backoff first retry 120 s");
    await page.clock.runFor(1000);
    await waitForCount(name, 3);
    await sleep(100);
    await page.mouse.move(50, 70);
    await page.clock.runFor(239000);
    assert.equal(count(name), 3, "backoff second retry 240 s");

    behavior.delete(name);
    await page.clock.runFor(1500);
    await waitForCount(name, 4);
    await page.waitForFunction(() => window.lastQueueTotal === 4);
    await page.mouse.move(60, 70);
    await page.clock.runFor(61000);
    await waitForCount(name, 5);
    await page.waitForFunction(() => window.lastQueueTotal === 5);
    await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
    await page.clock.runFor(180000);
    assert.equal(count(name), 5, "pagehide suspends polling");
    behavior.set(name, { status: 403 });
    await page.evaluate(() => window.dispatchEvent(new Event("pageshow")));
    await page.clock.runFor(10);
    await waitForCount(name, 6);
    await sleep(100);
    await page.clock.runFor(900000);
    assert.equal(count(name), 6, "403 stops polling");
    assert(await page.locator("[data-refresh-review-queue]").isDisabled());
    assert.equal(errors.length, 0);
    console.log("Lifecycle OK: hidden, resume, dedupe, overlap, abort, 503 backoff, recovery, pagehide, pageshow, 403.");
}

async function verifyStableQueue() {
    const { page, name } = await open("review", "after", "adaptive", false, true);
    // Keep margin on both sides of the expected boundary for request completion time.
    async function expectNextAfter(duration, previous) {
        await advanceWithActivity(page, duration - 2000);
        assert.equal(count(name), previous, "no early poll");
        await page.clock.runFor(2300);
        await waitForCount(name, previous + 1);
        await sleep(50);
    }
    await expectNextAfter(60000, 0);
    await expectNextAfter(60000, 1);
    await expectNextAfter(120000, 2);
    await expectNextAfter(240000, 3);
    await expectNextAfter(300000, 4);
    behavior.set(name, { changed: true });
    await expectNextAfter(300000, 5);
    await page.waitForFunction(() => window.lastQueueTotal === 2);
    await expectNextAfter(60000, 6);
    behavior.delete(name);
    await page.evaluate(() => document.querySelector("[data-refresh-review-queue]").click());
    await page.clock.runFor(100);
    await waitForCount(name, 8);
    await page.waitForFunction(() => window.lastQueueTotal === 1);
    console.log("Stable queue OK: 60/120/240/300 s while active; trusted activity prevents the idle pause.");
}

async function verifyContinuousModeStaysLive() {
    const { page, name } = await open("review", "after", "continuous-idle", false, true);
    await page.locator("[data-review-queue-continuous]").check();
    await page.clock.runFor(5);
    await waitForCount(name, 1);
    for (let expected = 2; expected <= 6; expected += 1) {
        await page.clock.runFor(60000);
        await waitForCount(name, expected);
        await sleep(50);
    }
    assert(!(await page.locator("[data-review-queue-idle]").isVisible()), "continuous mode does not idle while visible");
    behavior.set(name, { changed: true });
    await page.clock.runFor(60000);
    await waitForCount(name, 7);
    await page.waitForFunction(() => window.lastQueueTotal === 2, null, { timeout: 1000 });
    const liveCount = count(name);
    for (let expected = liveCount + 1; expected <= liveCount + 15; expected += 1) {
        await page.clock.runFor(60000);
        await waitForCount(name, expected);
        await sleep(50);
    }
    assert.equal(count(name), liveCount + 15, "continuous mode continues at one-minute cadence while visible");
    await page.evaluate(() => window.setPollerHidden(true));
    await page.clock.runFor(5);
    const hiddenCount = count(name);
    await page.clock.runFor(600000);
    assert.equal(count(name), hiddenCount, "continuous mode pauses while tab is hidden");
    console.log("Continuous mode OK: one-minute updates while visible without input; hidden tabs still pause.");
}

async function verifyVisibleIdle() {
    const { page, name } = await open("review", "after", "idle", false, true);
    for (const [delay, expected] of [[60500, 1], [60000, 2], [120000, 3]]) {
        await page.clock.runFor(delay);
        await waitForCount(name, expected);
        await sleep(50);
    }
    await page.clock.runFor(61000);
    assert(await page.locator("[data-review-queue-idle]").isVisible());
    assert.equal(count(name), 3);
    await page.evaluate(() => document.dispatchEvent(new PointerEvent("pointermove")));
    await page.clock.runFor(900000);
    assert.equal(count(name), 3, "visible idle does not poll or count synthetic movement");

    await page.mouse.move(30, 60);
    await page.clock.runFor(100);
    await waitForCount(name, 4);
    assert(!(await page.locator("[data-review-queue-idle]").isVisible()));
    console.log("Visible idle OK: 5 min cutoff, no calls during 15 min simulated, trusted movement resumes.");
}

async function verifyAgendaLive() {
    const { page, name } = await open("agenda", "after", "agenda-live", false, true);
    page.on("pageerror", error => console.error("Agenda synthetic page error:", error.message));
    await page.clock.runFor(3200);
    await waitForCount(name, 1);
    // Stay visible without any user activity for ten minutes: agenda must keep syncing.
    for (let step = 1; step <= 41; step += 1) {
        await page.clock.runFor(15000);
        await sleep(80);
    }
    const visibleCount = count(name);
    assert(visibleCount >= 38, "agenda keeps polling every 15 s while visible and idle (got " + visibleCount + ")");
    await page.evaluate(() => window.setPollerHidden(true));
    await page.clock.runFor(5);
    const hiddenCount = count(name);
    await page.clock.runFor(600000);
    assert.equal(count(name), hiddenCount, "agenda pauses while tab is hidden");
    await page.evaluate(() => window.setPollerHidden(false));
    await page.clock.runFor(20);
    await waitForCount(name, hiddenCount + 1);
    console.log("Agenda live OK: continuous 15 s polling while visible, pauses hidden, immediate refresh on return.");
}

async function verifyOfflineRecovery() {
    const { page, name } = await open("review", "after", "offline", true, true);
    const context = page.context();
    await context.setOffline(true);
    const failed = page.waitForEvent("requestfailed", { predicate: request => request.url().endsWith("/state") });
    await page.evaluate(() => window.setPollerHidden(false));
    await page.clock.runFor(50);
    await failed;
    await sleep(100);
    assert.equal(count(name), 0, "offline attempt never reached the server");

    await context.setOffline(false);
    await page.clock.runFor(119000);
    assert.equal(count(name), 0, "no retry before the 120 s backoff");
    await page.clock.runFor(1000);
    await waitForCount(name, 1);
    await page.waitForFunction(() => window.lastQueueTotal === 1);
    console.log("Offline recovery OK: error reached the browser, no HTTP until backoff, queue restored.");
}

async function measureIdle(seconds) {
    const windows = await Promise.all(Object.keys(routes).flatMap(screen =>
        ["before", "middle", "after"].flatMap(version => [
            open(screen, version, "visible", false),
            open(screen, version, "hidden", true),
            open(screen, version, "second-visible", false),
            open(screen, version, "background-tab", true),
        ])
    ));
    const live = await open("review", "after", "continuous", false);
    await live.page.evaluate(() => {
        const checkbox = document.querySelector("[data-review-queue-continuous]");
        checkbox.checked = true;
        checkbox.dispatchEvent(new Event("change"));
    });
    windows.push(live);
    const started = performance.now();
    console.log("Real idle measurement started for " + seconds + " seconds.");
    await sleep(seconds * 1000);
    const ended = performance.now();
    const rows = windows.map(({ name }) => ({
        scenario: name,
        requests: (records.get(name) || []).filter(t => t >= started && t < ended).length,
    }));
    console.table(rows);
    console.log("Measured wall time: " + ((ended - started) / 1000).toFixed(2) + " seconds.");
    for (const row of rows.filter(row => /hidden|background-tab/.test(row.scenario))) assert.equal(row.requests, 0);
    await Promise.all(windows.filter(({ name }) => name.endsWith("/hidden")).map(async ({ page, name }) => {
        await page.evaluate(() => window.setPollerHidden(false));
        await waitForCount(name, 1);
    }));
    console.log("All hidden tabs made an immediate refresh after returning.");
}

try {
    const seconds = Number(process.argv[2] || 0);
    if (seconds > 0) await measureIdle(seconds);
    else {
        await verifyLifecycle();
        await verifyStableQueue();
        await verifyContinuousModeStaysLive();
        await verifyVisibleIdle();
        await verifyAgendaLive();
        await verifyOfflineRecovery();
    }
} finally {
    await browser.close();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
}
