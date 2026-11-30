"use strict";

/** Same limit as MAX_HTML_BYTES on the server (app/models.py). */
const MAX_HTML_BYTES = 20 * 1024 * 1024;
/** Give up waiting for the server after this long. */
const CLIENT_TIMEOUT_MS = 90_000;

/** Human-readable names for fields reported by request validation (HTTP 422). */
const FIELD_LABELS = {
  currentPage: "URL",
  currentLanguage: "Language",
  size: "Size",
  "size.width": "Width",
  "size.height": "Height",
  format: "Format",
  orientation: "Orientation",
  html: "HTML",
  filename: "File name",
};

/** Rendering errors that can be explained in plain words. */
const KNOWN_ERRORS = [
  [/timeout/i, "The page took too long to load (over 30 seconds). Check the address or try again."],
  [/ERR_NAME_NOT_RESOLVED/, "This address could not be found. Check the URL."],
  [/ERR_CONNECTION_(REFUSED|RESET|CLOSED)/, "The site refused the connection."],
  [/ERR_CERT_/, "The site's security certificate is not valid."],
  [/ERR_TOO_MANY_REDIRECTS/, "The site redirects in a loop."],
];

const $ = (selector) => document.querySelector(selector);

const form = $("#pdf-form");
const tabs = [...document.querySelectorAll('[role="tab"]')];
const panels = [...document.querySelectorAll('[role="tabpanel"]')];
const submitButton = $("#submit");

const inputs = {
  url: $("#url"),
  width: $("#width"),
  height: $("#height"),
  lang: $("#lang"),
  urlOrientation: $("#url-orientation"),
  html: $("#html"),
  htmlSize: $("#html-size"),
  filename: $("#filename"),
};

const views = {
  empty: $("#view-empty"),
  loading: $("#view-loading"),
  error: $("#view-error"),
  result: $("#view-result"),
};

const result = {
  frame: $("#result-frame"),
  meta: $("#result-meta"),
  open: $("#result-open"),
  download: $("#result-download"),
};

let mode = "url";
let pdfObjectUrl = null;

/** An error caused by the user's input, shown as is. */
class InputError extends Error {}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function checkedValue(name) {
  return document.querySelector(`input[name="${name}"]:checked`).value;
}

function setChecked(name, value) {
  const input = document.querySelector(`input[name="${name}"][value="${value}"]`);
  if (input) input.checked = true;
}

function announce(message) {
  $("#status").textContent = message;
}

// ---------------------------------------------------------------------------
// Tabs
// ---------------------------------------------------------------------------

function selectTab(tab, { focus = false } = {}) {
  mode = tab.dataset.mode;

  for (const t of tabs) {
    const selected = t === tab;
    t.setAttribute("aria-selected", String(selected));
    t.tabIndex = selected ? 0 : -1;
  }

  // A disabled fieldset keeps its hidden inputs out of form validation.
  for (const panel of panels) {
    const active = panel.id === tab.getAttribute("aria-controls");
    panel.hidden = !active;
    panel.disabled = !active;
  }

  if (focus) tab.focus();
  if (mode === "html" && !inputs.html.value.trim()) {
    loadExample(document.querySelector("[data-example]"));
  }
}

for (const tab of tabs) {
  tab.addEventListener("click", () => selectTab(tab));
  tab.addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length];
    selectTab(next, { focus: true });
  });
}

// ---------------------------------------------------------------------------
// URL panel
// ---------------------------------------------------------------------------

for (const radio of document.querySelectorAll('input[name="url-format"]')) {
  radio.addEventListener("change", () => {
    inputs.urlOrientation.disabled = checkedValue("url-format") !== "a4";
  });
}

for (const chip of document.querySelectorAll("[data-url]")) {
  chip.addEventListener("click", () => {
    inputs.url.value = chip.dataset.url;
    inputs.url.removeAttribute("aria-invalid");
    inputs.url.focus();
  });
}

// ---------------------------------------------------------------------------
// HTML panel
// ---------------------------------------------------------------------------

const encoder = new TextEncoder();

function updateHtmlSize() {
  const bytes = encoder.encode(inputs.html.value).length;
  inputs.htmlSize.textContent = `${formatBytes(bytes)} of 20 MB`;
  inputs.htmlSize.style.color = bytes > MAX_HTML_BYTES ? "var(--danger)" : "";
  return bytes;
}

inputs.html.addEventListener("input", () => {
  updateHtmlSize();
  inputs.html.removeAttribute("aria-invalid");
});

async function loadExample(button) {
  const { example, orientation, filename } = button.dataset;
  try {
    const response = await fetch(`/static/examples/${example}.html`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    inputs.html.value = await response.text();
  } catch (error) {
    showError("Could not load the example.", String(error));
    return;
  }
  setChecked("html-orientation", orientation);
  inputs.filename.value = filename;
  inputs.html.removeAttribute("aria-invalid");
  inputs.html.scrollTop = 0;
  updateHtmlSize();
  announce(`Example “${button.textContent.trim()}” loaded.`);
}

for (const chip of document.querySelectorAll("[data-example]")) {
  chip.addEventListener("click", () => loadExample(chip));
}

// ---------------------------------------------------------------------------
// Preview states
// ---------------------------------------------------------------------------

function showView(name) {
  for (const [key, element] of Object.entries(views)) {
    element.hidden = key !== name;
  }
}

function setBusy(busy) {
  submitButton.disabled = busy;
  submitButton.querySelector(".button__label").textContent = busy ? "Generating…" : "Generate PDF";
}

function showError(message, details = "") {
  $("#error-message").textContent = message;
  $("#error-details").textContent = details;
  $("#error-details-wrap").hidden = !details;
  showView("error");
}

function showPdf(blob, filename, elapsedMs) {
  if (pdfObjectUrl) URL.revokeObjectURL(pdfObjectUrl);
  pdfObjectUrl = URL.createObjectURL(blob);

  result.frame.src = pdfObjectUrl;
  result.open.href = pdfObjectUrl;
  result.download.href = pdfObjectUrl;
  result.download.download = filename;
  result.meta.textContent = `${filename} · ${formatBytes(blob.size)} · ${(elapsedMs / 1000).toFixed(1)} s`;

  showView("result");
  announce("PDF is ready.");
}

// ---------------------------------------------------------------------------
// Request
// ---------------------------------------------------------------------------

function invalid(input, message) {
  input.setAttribute("aria-invalid", "true");
  input.focus();
  return new InputError(message);
}

/** Validate the active panel and build the API request for it. */
function buildRequest() {
  if (mode === "url") {
    const url = inputs.url.value.trim();
    if (!url) throw invalid(inputs.url, "Enter the address of the page.");
    if (!/^https?:\/\//i.test(url)) {
      throw invalid(inputs.url, "The address must start with http:// or https://.");
    }
    const width = Number(inputs.width.value);
    const height = Number(inputs.height.value);
    if (!Number.isInteger(width) || width < 1) throw invalid(inputs.width, "Width must be a whole number of pixels.");
    if (!Number.isInteger(height) || height < 1) throw invalid(inputs.height, "Height must be a whole number of pixels.");

    return {
      endpoint: "/generate-pdf",
      filename: "generated.pdf",
      body: {
        currentPage: url,
        currentLanguage: inputs.lang.value.trim() || "en",
        size: { width, height },
        format: checkedValue("url-format"),
        orientation: checkedValue("url-orientation"),
      },
    };
  }

  const html = inputs.html.value;
  if (!html.trim()) throw invalid(inputs.html, "Paste an HTML document or pick an example.");
  if (updateHtmlSize() > MAX_HTML_BYTES) throw invalid(inputs.html, "The document is larger than 20 MB.");

  const name = inputs.filename.value.trim() || "document";
  return {
    endpoint: "/generate-pdf-html",
    filename: /\.pdf$/i.test(name) ? name : `${name}.pdf`,
    body: { html, orientation: checkedValue("html-orientation"), filename: name },
  };
}

/** Turn an error response into a message for people and technical details. */
async function describeError(response) {
  let detail = null;
  try {
    detail = (await response.json()).detail;
  } catch {
    // Not JSON: fall back to the status code.
  }

  if (response.status === 422 && Array.isArray(detail)) {
    const lines = detail.map((item) => {
      const field = (item.loc || []).slice(1).join(".");
      return `${FIELD_LABELS[field] ?? field}: ${item.msg}`;
    });
    return { message: "Please check the form.", details: lines.join("\n") };
  }
  if (response.status === 429) {
    return { message: "Too many requests. Please wait a minute and try again." };
  }
  if (response.status === 503) {
    return { message: "The service is busy right now. Please try again in a moment." };
  }

  const text = typeof detail === "string" ? detail : `HTTP ${response.status}`;
  const known = KNOWN_ERRORS.find(([pattern]) => pattern.test(text));
  return { message: known ? known[1] : "Could not generate the PDF.", details: text };
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();

  let request;
  try {
    request = buildRequest();
  } catch (error) {
    if (!(error instanceof InputError)) throw error;
    showError(error.message);
    return;
  }

  setBusy(true);
  showView("loading");
  announce("Generating the PDF…");

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), CLIENT_TIMEOUT_MS);
  const started = performance.now();

  try {
    const response = await fetch(request.endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request.body),
      signal: controller.signal,
    });

    if (!response.ok) {
      const { message, details } = await describeError(response);
      showError(message, details);
      return;
    }

    showPdf(await response.blob(), request.filename, performance.now() - started);
  } catch (error) {
    if (error.name === "AbortError") {
      showError("The request took too long. Try again or use a simpler page.");
    } else {
      showError("Could not reach the service. Check your connection and try again.", String(error));
    }
  } finally {
    clearTimeout(timer);
    setBusy(false);
  }
});

for (const input of [inputs.url, inputs.width, inputs.height]) {
  input.addEventListener("input", () => input.removeAttribute("aria-invalid"));
}
