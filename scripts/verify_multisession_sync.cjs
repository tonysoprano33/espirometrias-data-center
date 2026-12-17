/*
 * Functional 3-session synchronization check for Espirometrias Data Center.
 *
 * Sessions: secretaria (dashboard), espirometro (dashboard + review detail),
 * medico (review detail queue with "Mantener cola en vivo" enabled).
 *
 * Requires a disposable local preview server with synthetic/QA data:
 *   BASE_URL=http://127.0.0.1:8010
 *   CHROMIUM_PATH=C:\...\chrome.exe
 *   QA_PDF_PATH=C:\...\qa_resultado.pdf
 *   NODE_PATH=<playwright node_modules>
 *
 * Outputs a JSON report to stdout and to QA_SYNC_OUT when set.
 */
const fs = require("fs");
const { chromium } = require("playwright");

const BASE_URL = process.env.BASE_URL || "http://127.0.0.1:8010";
const CHROMIUM_PATH = process.env.CHROMIUM_PATH;
const PDF_PATH = process.env.QA_PDF_PATH;
const OUT_PATH = process.env.QA_SYNC_OUT || "";
const AGENDA_ENCOUNTER_ID = process.env.QA_AGENDA_ENCOUNTER_ID || "1";
const REVIEW_ENCOUNTER_ID = process.env.QA_REVIEW_ENCOUNTER_ID || "11";
const QUEUE_WAIT_MS = Number(process.env.QA_QUEUE_WAIT_MS || 75000);
const POLL_WAIT_MS = Number(process.env.QA_POLL_WAIT_MS || 22000);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function now() {
  return Date.now();
}

async function timedWait(fn, timeoutMs, intervalMs = 250) {
  const started = now();
  let lastError = null;
  while (now() - started < timeoutMs) {
    try {
      const value = await fn();
      if (value) return { value, elapsedMs: now() - started };
    } catch (error) {
      lastError = error;
    }
    await sleep(intervalMs);
  }
  throw new Error("Timed out waiting: " + (lastError ? lastError.message : "condition"));
}

async function login(context, username) {
  const page = await context.newPage();
  page.on("pageerror", (error) => pageErrors.push({ user: username, error: String(error) }));
  await page.goto(BASE_URL + "/login/", { waitUntil: "networkidle" });
  await page.fill("#id_username", username);
  await page.fill("#id_password", "123");
  await Promise.all([
    page.waitForNavigation({ waitUntil: "networkidle" }),
    page.click("button[type=submit]"),
  ]);
  return page;
}

const pageErrors = [];
const requestEvents = { sec: [], esp: [], med: [] };

function trackRequests(page, key, pattern) {
  page.on("request", (request) => {
    if (pattern.test(request.url())) {
      requestEvents[key].push({
        t: now(),
        method: request.method(),
        url: request.url().replace(BASE_URL, ""),
      });
    }
  });
}

async function rowSnapshot(page, encounterId) {
  return page.evaluate((id) => {
    const row = document.querySelector('[data-encounter-row][data-encounter-id="' + id + '"]');
    if (!row) return null;
    const coverage = row.querySelector("[data-summary-coverage]");
    const coverageSelect = row.querySelector("select.coverage-select");
    const attendance = row.querySelector("[data-summary-attendance]");
    const button = row.querySelector("[data-attendance-button]");
    return {
      id: row.getAttribute("data-encounter-id"),
      status: row.getAttribute("data-status-text") || "",
      statusClass: row.getAttribute("data-status-class") || "",
      attended: row.getAttribute("data-attended") || "",
      coverageValue: coverageSelect ? coverageSelect.value : "",
      coverage: coverage ? coverage.textContent.trim() : "",
      attendance: attendance ? attendance.textContent.trim() : "",
      buttonText: button ? button.textContent.trim() : "",
      rowCount: document.querySelectorAll("[data-encounter-row]").length,
      marker: window.__qaMarker || null,
      url: location.href,
    };
  }, encounterId);
}

async function waitRowStatus(page, encounterId, predicate, timeoutMs) {
  return timedWait(async () => {
    const snap = await rowSnapshot(page, encounterId);
    return snap && predicate(snap) ? snap : null;
  }, timeoutMs);
}

async function main() {
  if (!CHROMIUM_PATH || !PDF_PATH) {
    throw new Error("CHROMIUM_PATH and QA_PDF_PATH are required");
  }
  const browser = await chromium.launch({ executablePath: CHROMIUM_PATH });
  const report = {
    startedAt: new Date().toISOString(),
    baseUrl: BASE_URL,
    agendaEncounterId: AGENDA_ENCOUNTER_ID,
    reviewEncounterId: REVIEW_ENCOUNTER_ID,
    checks: {},
    pageErrors: [],
  };
  try {
    const secCtx = await browser.newContext();
    const espCtx = await browser.newContext();
    const medCtx = await browser.newContext();

    // 3 simultaneous sessions.
    const sec = await login(secCtx, "secretaria");
    const esp = await login(espCtx, "espirometro");
    const med = await login(medCtx, "medico");
    trackRequests(sec, "sec", /\/agenda\/estado\//);
    trackRequests(esp, "esp", /\/agenda\/estado\//);
    trackRequests(med, "med", /\/cola\//);

    await sec.goto(BASE_URL + "/", { waitUntil: "networkidle" });
    await esp.goto(BASE_URL + "/", { waitUntil: "networkidle" });
    await med.goto(BASE_URL + "/revision-medica/" + REVIEW_ENCOUNTER_ID + "/", {
      waitUntil: "networkidle",
    });
    await sec.evaluate(() => { window.__qaMarker = "sec-" + Math.random(); });
    await esp.evaluate(() => { window.__qaMarker = "esp-" + Math.random(); });

    const initialSecMarker = (await rowSnapshot(sec, AGENDA_ENCOUNTER_ID)).marker;
    const initialEspMarker = (await rowSnapshot(esp, AGENDA_ENCOUNTER_ID)).marker;

    // Enable continuous review queue in the doctor's session.
    const queueBefore = await med.evaluate(() => {
      const queue = document.querySelector("[data-review-queue]");
      const checkbox = document.querySelector("[data-review-queue-continuous]");
      return {
        endpoint: queue ? queue.getAttribute("data-queue-endpoint") : null,
        checkboxPresent: !!checkbox,
        checkboxDefaultChecked: checkbox ? checkbox.checked : null,
        heading: document.querySelector("[data-queue-heading]")
          ? document.querySelector("[data-queue-heading]").textContent.trim()
          : "",
        controlsHidden: document.querySelector("[data-review-queue-controls]")
          ? document.querySelector("[data-review-queue-controls]").hidden
          : null,
        marker: (window.__qaMarker = "med-" + Math.random()),
      };
    });
    if (!queueBefore.checkboxPresent) throw new Error("Review continuous checkbox missing");
    if (queueBefore.checkboxDefaultChecked !== false) {
      throw new Error("Review continuous checkbox should be unchecked by default");
    }
    await med.click("[data-review-queue-continuous]");
    const queueAfterToggle = await med.evaluate(() => ({
      checked: document.querySelector("[data-review-queue-continuous]").checked,
      controlsHidden: document.querySelector("[data-review-queue-controls]").hidden,
    }));
    report.checks.doctorQueueDefaultAndToggle = {
      before: queueBefore,
      after: queueAfterToggle,
    };

    // 1. Secretaria toggles attendance -> Espirometrista dashboard updates in place.
    const secBefore = await rowSnapshot(sec, AGENDA_ENCOUNTER_ID);
    const espBefore = await rowSnapshot(esp, AGENDA_ENCOUNTER_ID);
    const tClick = now();
    await sec.click(
      '[data-encounter-row][data-encounter-id="' + AGENDA_ENCOUNTER_ID + '"] [data-attendance-button]'
    );
    const secAfterAttendance = await waitRowStatus(
      sec,
      AGENDA_ENCOUNTER_ID,
      (snap) => snap.attended !== secBefore.attended || snap.status !== secBefore.status,
      8000
    );
    const tSecDone = now();
    const espAfterAttendance = await waitRowStatus(
      esp,
      AGENDA_ENCOUNTER_ID,
      (snap) =>
        snap.attended === secAfterAttendance.value.attended &&
        snap.status === secAfterAttendance.value.status,
      POLL_WAIT_MS
    );
    const tEspDone = now();
    if (espAfterAttendance.value.marker !== initialEspMarker) {
      throw new Error("Espirometrista dashboard reloaded during in-place attendance sync");
    }
    report.checks.attendanceSync = {
      secBefore,
      espBefore,
      secAfter: secAfterAttendance.value,
      espAfter: espAfterAttendance.value,
      secRoundTripMs: tSecDone - tClick,
      propagationMs: tEspDone - tSecDone,
      inPlaceNoReload: true,
    };

    // 2. Espirometrista changes coverage -> Secretaria dashboard updates in place.
    const secCoverageBefore = await rowSnapshot(sec, AGENDA_ENCOUNTER_ID);
    const tCoverageDispatch = now();
    const coverageChange = await esp.evaluate((id) => {
      const row = document.querySelector('[data-encounter-row][data-encounter-id="' + id + '"]');
      const select = row ? row.querySelector("select.coverage-select") : null;
      if (!select) return null;
      const options = Array.from(select.options).map((option) => ({
        value: option.value,
        label: (option.dataset.fullLabel || option.textContent || "").trim(),
      }));
      const before = select.value;
      const other = options.find((option) => option.value !== before);
      if (!other) return null;
      select.value = other.value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
      return { before, next: other.value, nextLabel: other.label, marker: window.__qaMarker };
    }, AGENDA_ENCOUNTER_ID);
    if (!coverageChange) throw new Error("Could not change coverage in espirometrista dashboard");
    await timedWait(async () => {
      const snap = await rowSnapshot(esp, AGENDA_ENCOUNTER_ID);
      return snap && snap.coverageValue === coverageChange.next ? snap : null;
    }, 8000);
    const tEspCoverageDone = now();
    const secCoverageAfter = await timedWait(async () => {
      const snap = await rowSnapshot(sec, AGENDA_ENCOUNTER_ID);
      return snap && snap.coverageValue === coverageChange.next ? snap : null;
    }, POLL_WAIT_MS);
    const tSecCoverageDone = now();
    if (secCoverageAfter.value.marker !== initialSecMarker) {
      throw new Error("Secretaria dashboard reloaded during in-place coverage sync");
    }
    report.checks.inlineFieldSync = {
      secBefore: secCoverageBefore,
      change: coverageChange,
      espAfter: (await rowSnapshot(esp, AGENDA_ENCOUNTER_ID)),
      secAfter: secCoverageAfter.value,
      espRoundTripMs: tEspCoverageDone - tCoverageDispatch,
      propagationMs: tSecCoverageDone - tEspCoverageDone,
      inPlaceNoReload: true,
    };

    // 3. Secretaria quick-add (new encounter) -> Espirometrista dashboard shows it automatically.
    const qaName = "QA SINCRO " + String(Date.now()).slice(-6);
    const qaDni = "4" + String(Date.now()).slice(-7);
    const tQuickStart = now();
    await sec.evaluate(({ name, dni }) => {
      const form = document.querySelector(".quick-add-box form");
      const nameInput = form ? form.querySelector('input[name="patient_name"]') : null;
      const dniInput = form ? form.querySelector('input[name="patient_dni"]') : null;
      if (nameInput) nameInput.value = name;
      if (dniInput) dniInput.value = dni;
    }, { name: qaName, dni: qaDni });
    await Promise.all([
      sec.waitForNavigation({ waitUntil: "networkidle" }),
      sec.click(".quick-add-box form button[type=submit]"),
    ]);
    const tSecQuickDone = now();
    const secQuickRow = await timedWait(async () => {
      const text = await sec.locator("#site-content, body").first().innerText();
      return text.includes(qaName) ? { found: true } : null;
    }, 8000);
    const espQuickRow = await timedWait(async () => {
      const exists = await esp.evaluate((name) => {
        return Array.from(document.querySelectorAll("[data-encounter-row]")).some((row) =>
          (row.textContent || "").includes(name)
        );
      }, qaName);
      return exists ? { found: true } : null;
    }, POLL_WAIT_MS);
    const tEspQuickDone = now();
    const espReloadedForQuickAdd = await esp.evaluate((name) => ({
      marker: window.__qaMarker || null,
      hasRow: Array.from(document.querySelectorAll("[data-encounter-row]")).some((row) =>
        (row.textContent || "").includes(name)
      ),
    }), qaName);
    const qaEncounterId = await sec.evaluate((name) => {
      const wanted = String(name || "").trim().toUpperCase();
      const rows = Array.from(document.querySelectorAll("[data-encounter-row]"));
      for (const row of rows) {
        const values = Array.from(row.querySelectorAll('input[name="value"]')).map((input) =>
          String(input.value || "").trim().toUpperCase()
        );
        if (values.includes(wanted)) return row.getAttribute("data-encounter-id");
        if ((row.textContent || "").toUpperCase().includes(wanted)) {
          return row.getAttribute("data-encounter-id");
        }
      }
      return null;
    }, qaName);
    if (!qaEncounterId) throw new Error("Could not find quick-added encounter id");
    report.checks.quickAddSync = {
      patientName: qaName,
      patientDni: qaDni,
      encounterId: qaEncounterId,
      secRoundTripMs: tSecQuickDone - tQuickStart,
      propagationMs: tEspQuickDone - tSecQuickDone,
      espReloadedAutomatically: espReloadedForQuickAdd.marker === null,
      espHasRow: espReloadedForQuickAdd.hasRow,
      note: "New encounter IDs require an automatic page refresh to rebuild agenda rows.",
    };

    // 4. Espirometrista uploads result PDF -> Doctor live queue detects it without reload.
    // Use the fresh quick-added encounter (no pre-existing result) so the file
    // stays pending until the doctor saves the result.
    await esp.evaluate(() => { window.__qaMarker = "esp-upload-" + Math.random(); });
    const tBeforeUpload = now();
    await esp.goto(BASE_URL + "/revision-medica/" + qaEncounterId + "/", {
      waitUntil: "networkidle",
    });
    const uploadForm = await esp.evaluate(() => {
      const form = document.querySelector("form[enctype='multipart/form-data']");
      const fileInput = form ? form.querySelector("input[type='file']") : null;
      return {
        hasForm: !!form,
        fileFieldName: fileInput ? fileInput.name : null,
        canEdit: document.querySelector("[data-file-status]")
          ? document.querySelector("[data-file-status]").getAttribute("data-can-edit")
          : null,
      };
    });
    if (!uploadForm.hasForm || !uploadForm.fileFieldName) {
      throw new Error("Upload form missing in espirometrista review detail");
    }
    await esp.setInputFiles("form[enctype='multipart/form-data'] input[type='file']", PDF_PATH);
    // Let the browser PDF.js extraction produce analysis_payload_json before submit.
    await timedWait(async () => {
      return esp.evaluate(() => {
        const input = document.querySelector("input[name='analysis_payload_json']");
        return !!(input && input.value);
      });
    }, 20000, 300);
    const uploadPayloadState = await esp.evaluate(() => {
      const input = document.querySelector("input[name='analysis_payload_json']");
      return input ? { length: input.value.length, source: (() => {
        try { return JSON.parse(input.value).source || ""; } catch (error) { return ""; }
      })() } : null;
    });
    await Promise.all([
      esp.waitForNavigation({ waitUntil: "networkidle", timeout: 40000 }),
      esp.click("form[enctype='multipart/form-data'] button[type='submit']"),
    ]);
    const tUploadDone = now();
    const uploadAfter = await esp.evaluate(() => ({
      url: location.href,
      hasPdfPreview: !!document.querySelector("[data-pdf-preview], [data-preview-content], a[href*='/archivos/']"),
      bodyText: document.body.innerText.replace(/\s+/g, " ").slice(0, 900),
      fileStatus: document.querySelector("[data-file-status-label]")
        ? document.querySelector("[data-file-status-label]").textContent.trim()
        : "",
    }));
    if (!/Archivo guardado|guardad|PDF|foto/i.test(uploadAfter.bodyText)) {
      throw new Error("Upload did not complete: " + uploadAfter.bodyText.slice(0, 300));
    }
    const queueUpdate = await timedWait(async () => {
      return med.evaluate((initialMarker) => {
        const queue = document.querySelector("[data-review-queue]");
        const heading = document.querySelector("[data-queue-heading]");
        const live = document.querySelector("[data-queue-live]");
        const text = queue ? queue.innerText : "";
        const marker = window.__qaMarker || null;
        if (marker !== initialMarker) {
          return { reloaded: true, marker };
        }
        if (/pendientes|Nueva ficha lista|Quedan|Hay/i.test(text) && /Nueva ficha lista/i.test(text)) {
          return {
            reloaded: false,
            marker,
            heading: heading ? heading.textContent.trim() : "",
            liveMessage: live ? live.textContent.trim() : "",
            liveHref: live ? live.getAttribute("data-href") : null,
            queueText: text.replace(/\s+/g, " ").slice(0, 500),
          };
        }
        return null;
      }, queueBefore.marker);
    }, QUEUE_WAIT_MS, 500);
    const tQueueUpdated = now();
    report.checks.liveQueueSync = {
      uploadForm,
      uploadPayloadState,
      uploadAfter: {
        url: uploadAfter.url,
        hasPdfPreview: uploadAfter.hasPdfPreview,
        fileStatus: uploadAfter.fileStatus,
      },
      uploadRoundTripMs: tUploadDone - tBeforeUpload,
      queueUpdate: queueUpdate.value,
      queuePropagationMs: tQueueUpdated - tUploadDone,
      noReload: queueUpdate.value.reloaded === false,
    };

    // 5. Doctor saves result -> Agenda dashboards update status without reload.
    // The espirometrista session was on the review detail page for the upload;
    // bring it back to the agenda dashboard first so its polling baseline is
    // captured before the doctor saves the result.
    await esp.goto(BASE_URL + "/", { waitUntil: "networkidle" });
    await esp.evaluate(() => { window.__qaMarker = "esp-result-" + Math.random(); });
    const espStatusMarker = await esp.evaluate(() => window.__qaMarker || null);
    const espStatusBefore = await rowSnapshot(esp, qaEncounterId);
    const secStatusBefore = await rowSnapshot(sec, qaEncounterId);
    if (!espStatusBefore) throw new Error("Espirometrista agenda row missing before doctor result save");
    if (!secStatusBefore) throw new Error("Secretaria agenda row missing before doctor result save");
    await med.goto(BASE_URL + "/revision-medica/" + qaEncounterId + "/", {
      waitUntil: "networkidle",
    });
    const resultFormInfo = await med.evaluate(() => {
      const input = document.querySelector("[data-result-code]");
      const form = input ? input.closest("form") : null;
      const submit = form ? form.querySelector("button[type='submit'], input[type='submit']") : null;
      return {
        hasInput: !!input,
        inputValue: input ? input.value : null,
        inputName: input ? input.name : null,
        formAction: form ? form.getAttribute("action") : null,
        submitText: submit ? submit.textContent.trim() : null,
      };
    });
    if (!resultFormInfo.hasInput) throw new Error("Doctor result input missing");
    await Promise.all([
      med.waitForNavigation({ waitUntil: "networkidle" }),
      med.evaluate(() => {
        const input = document.querySelector("[data-result-code]");
        const form = input.closest("form");
        input.value = "N";
        input.dispatchEvent(new Event("input", { bubbles: true }));
        const button = form.querySelector("button[type='submit'], input[type='submit']");
        if (button) button.click();
      }),
    ]);
    const medResultSaved = await med.evaluate(() => ({
      url: location.href,
      inputValue: document.querySelector("[data-result-code]")
        ? document.querySelector("[data-result-code]").value
        : null,
      savedText: document.querySelector("[data-doctor-result-state]")
        ? document.querySelector("[data-doctor-result-state]").textContent.trim()
        : "",
      messages: Array.from(document.querySelectorAll(".messages li, .message, .alert"))
        .map((node) => node.textContent.trim())
        .filter(Boolean)
        .slice(0, 5),
    }));
    const tResultSaved = now();
    const espStatusAfter = await timedWait(async () => {
      const snap = await rowSnapshot(esp, qaEncounterId);
      return snap && snap.status !== espStatusBefore.status ? snap : null;
    }, POLL_WAIT_MS);
    const tEspStatus = now();
    const secStatusAfter = await timedWait(async () => {
      const snap = await rowSnapshot(sec, qaEncounterId);
      return snap && snap.status !== secStatusBefore.status ? snap : null;
    }, POLL_WAIT_MS);
    const tSecStatus = now();
    const espStatusMarkerAfter = await esp.evaluate(() => window.__qaMarker || null);
    if (espStatusMarkerAfter !== espStatusMarker) {
      throw new Error("Espirometrista dashboard reloaded during result-to-agenda sync");
    }
    report.checks.resultToAgendaSync = {
      resultFormInfo,
      medResultSaved,
      espStatusBefore,
      secStatusBefore,
      espStatusAfter: espStatusAfter.value,
      secStatusAfter: secStatusAfter.value,
      espPropagationMs: tEspStatus - tResultSaved,
      secPropagationMs: tSecStatus - tResultSaved,
      inPlaceNoReload: espStatusMarkerAfter === espStatusMarker,
    };

    // 6. Real visibility handling: hidden pauses polling; visible triggers immediate GET.
    const requestCount = () => requestEvents.esp.length;
    const beforeHide = requestCount();
    const hiddenAt = now();
    await esp.evaluate(() => {
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        get: () => "hidden",
      });
      Object.defineProperty(document, "hidden", {
        configurable: true,
        get: () => true,
      });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await sleep(17000);
    const requestsWhileHidden = requestEvents.esp.slice(beforeHide);
    const visibleAt = now();
    await esp.evaluate(() => {
      delete document.visibilityState;
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const afterVisible = await timedWait(async () => {
      const fresh = requestEvents.esp.slice(beforeHide).filter((item) => item.t >= visibleAt);
      return fresh.length ? fresh[0] : null;
    }, 5000, 100);
    report.checks.visibilityAndResume = {
      hiddenForMs: visibleAt - hiddenAt,
      requestsWhileHidden: requestsWhileHidden.length,
      immediateRequestAfterVisibleMs: afterVisible.value.t - visibleAt,
      requestUrl: afterVisible.value.url,
    };

    // 7. Request cadence audit for agenda polling (no bursts / duplicates).
    const summarize = (events) => {
      const sorted = events.slice().sort((a, b) => a.t - b.t);
      const gaps = [];
      for (let i = 1; i < sorted.length; i += 1) gaps.push(sorted[i].t - sorted[i - 1].t);
      return {
        count: sorted.length,
        firstAt: sorted.length ? new Date(sorted[0].t).toISOString() : null,
        lastAt: sorted.length ? new Date(sorted[sorted.length - 1].t).toISOString() : null,
        minGapMs: gaps.length ? Math.min(...gaps) : null,
        gapsMs: gaps,
      };
    };
    report.checks.requestCadence = {
      secAgenda: summarize(requestEvents.sec),
      espAgenda: summarize(requestEvents.esp),
      medQueue: summarize(requestEvents.med),
    };
    report.pageErrors = pageErrors;
    report.finishedAt = new Date().toISOString();
    report.ok = true;
  } catch (error) {
    report.ok = false;
    report.error = String(error && error.stack ? error.stack : error);
    report.pageErrors = pageErrors;
    report.requestEvents = requestEvents;
  } finally {
    await browser.close();
  }
  const serialized = JSON.stringify(report, null, 2);
  if (OUT_PATH) fs.writeFileSync(OUT_PATH, serialized, "utf8");
  console.log(serialized);
  if (!report.ok) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
