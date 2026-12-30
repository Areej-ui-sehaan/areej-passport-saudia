"""Accessible core-path pages (PRD 11, PR-31 / WCAG 2.2 AA, ADR 41).

Three core paths are rendered here with the structure the acceptance test
names — a **return**, a **stop report** and an **export** — plus the **review
before signing** step and the conformance report itself.  They are written so
that the properties being claimed are visible in the markup rather than in a
policy document:

* a skip link, one ``<main>``, one ``<h1>`` and ordered headings (1.3.1, 2.4.1);
* every control has a real ``<label>``, grouped choices sit in a
  ``<fieldset>`` with a ``<legend>``, required fields say so, and help text is
  wired with ``aria-describedby`` (1.3.1, 3.3.2);
* errors land in a ``role="alert"`` summary with ``tabindex="-1"`` so focus can
  move to it, and results are announced through ``role="status"`` (3.3.1,
  4.1.3);
* focus is always visible (``:focus-visible`` with a 3px outline, 2.4.7), never
  obscured (``scroll-margin-top``, 2.4.11) and controls meet the 24px target
  size (2.5.8);
* layout reflows in single-column at 200% zoom / narrow viewports with no
  fixed-height, clipped or ``nowrap`` decision text (1.4.4, 1.4.10);
* a state is never carried by colour alone: every status is a symbol *and* a
  word *and* a bordered shape (1.4.1);
* signing is preceded by a review panel that lists exactly what is being
  signed, and the sign control stays disabled until the reviewer confirms they
  have read it (2.2.1 timing is the reviewer's, 3.3.4 review).

Progressive enhancement only: without JavaScript the pages still read, the
labels and help text still exist, and a ``<noscript>`` note says what is
unavailable.  Nothing here decides anything — every control calls the same
versioned API the tests already cover.
"""
from __future__ import annotations

from html import escape

CORE_PATHS = [
    ("/app", "Overview"),
    ("/app/return", "Return"),
    ("/app/stop-report", "Stop report"),
    ("/app/export", "Export"),
    ("/app/signing-review", "Review before signing"),
    ("/app/operations", "Operations"),
    ("/app/field", "Field receipt"),
    ("/app/pilot", "Pilot register"),
    ("/app/audit", "Conformance report"),
]


def esc(value) -> str:
    return escape("" if value is None else str(value), quote=True)


STYLE = """
:root {
  color-scheme: light;
  --ink: #12211b; --paper: #ffffff; --muted: #3c4744; --line: #5d6b66;
  --focus: #8a4b00; --band: #f3f5f4; --held: #fdecea; --ok: #e8f5ec;
  --review: #fff4d6;
}
* { box-sizing: border-box; }
html { font-size: 100%; }
body {
  margin: 0; background: var(--band); color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  line-height: 1.55;
}
.skip {
  position: absolute; left: -9999px; top: 0;
}
.skip:focus-visible {
  position: static; display: inline-block; margin: 8px;
  padding: 10px 14px; background: var(--paper); color: var(--ink);
  border: 2px solid var(--ink); font-weight: 700;
}
header.site { background: #12352a; color: #fff; padding: 16px 20px; }
header.site p.eyebrow { margin: 0 0 4px; font-size: 0.95rem; }
header.site .brand { margin: 0; font-size: 1.35rem; font-weight: 700; }
nav.core ul {
  list-style: none; display: flex; flex-wrap: wrap; gap: 4px;
  margin: 10px 0 0; padding: 0;
}
nav.core a {
  display: inline-block; padding: 10px 12px; min-height: 44px;
  color: #ffffff; text-decoration: underline; border-bottom: 3px solid transparent;
}
nav.core a[aria-current="page"] { border-bottom-color: #f2b705; font-weight: 700; }
main { max-width: 72rem; margin: 0 auto; padding: 20px; }
section {
  background: var(--paper); border: 1px solid #c8d1cd; border-radius: 8px;
  padding: 16px; margin-bottom: 16px;
}
h1 { font-size: 1.55rem; margin: 0 0 12px; }
h2 { font-size: 1.25rem; margin: 0 0 8px; }
h3 { font-size: 1.1rem; margin: 16px 0 6px; }
p, li { max-width: 60rem; }
label { display: block; font-weight: 700; margin-top: 14px; }
.hint { display: block; font-weight: 400; font-size: 0.95rem; color: var(--muted); }
input, select, textarea {
  font: inherit; min-height: 44px; padding: 8px 10px; width: 100%;
  max-width: 32rem; border: 2px solid #4a5551; border-radius: 6px;
  background: var(--paper); color: var(--ink);
}
textarea { min-height: 8rem; }
button {
  font: inherit; min-height: 44px; padding: 10px 14px; cursor: pointer;
  border: 2px solid #12352a; border-radius: 6px; background: #12352a;
  color: #ffffff; width: auto;
}
button.secondary { background: var(--paper); color: #12352a; }
button:disabled { cursor: not-allowed; }
a { color: #0b4f3a; }
a:focus-visible, button:focus-visible, input:focus-visible,
select:focus-visible, textarea:focus-visible, [tabindex]:focus-visible {
  outline: 3px solid var(--focus); outline-offset: 2px;
}
/* The dark header needs a light ring: 9.29:1 on #12352a (see the audit). */
header.site :focus-visible { outline-color: #ffd166; }
[id] { scroll-margin-top: 6rem; }
fieldset { border: 2px solid #c8d1cd; border-radius: 6px; margin: 16px 0 0; padding: 10px 14px; }
legend { font-weight: 700; padding: 0 6px; }
.row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 12px; }
.status {
  display: inline-block; padding: 2px 10px; border: 2px solid var(--ink);
  border-radius: 4px; font-weight: 700; font-size: 0.95rem;
}
.status--held { background: var(--held); }
.status--ok { background: var(--ok); }
.status--review { background: var(--review); }
.status-region { margin-top: 12px; padding: 10px 12px; border-left: 6px solid #12352a; background: var(--paper); }
.error {
  border-left: 6px solid #8a1c1c; background: var(--held);
  padding: 10px 12px; margin-top: 12px;
}
.error[hidden] { display: none; }
dl.summary { display: grid; grid-template-columns: max-content 1fr; gap: 6px 18px; }
dl.summary dt { font-weight: 700; }
dl.summary dd { margin: 0; overflow-wrap: anywhere; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #c8d1cd; padding: 8px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
th { background: #eef2f0; }
.muted { color: var(--muted); }
.visually-hidden {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  clip-path: inset(50%); border: 0;
}
footer.site { max-width: 72rem; margin: 0 auto; padding: 8px 20px 32px; color: var(--muted); }
@media (max-width: 40rem) {
  main { padding: 12px; }
  dl.summary { grid-template-columns: 1fr; }
  nav.core ul { flex-direction: column; }
}
@media (prefers-reduced-motion: reduce) {
  * { animation: none; transition: none; }
}
"""


def status_badge(state_word: str, state: str = "review", *, symbol="■") -> str:
    """A state that never depends on colour: symbol + word + border."""
    return (f'<span class="status status--{esc(state)}">'
            f'<span aria-hidden="true">{esc(symbol)}</span> '
            f"{esc(state_word)}</span>")


def _nav(current: str) -> str:
    items = []
    for href, label in CORE_PATHS:
        marker = ' aria-current="page"' if href == current else ""
        items.append(f'<li><a href="{esc(href)}"{marker}>{esc(label)}</a></li>')
    return ('<nav class="core" aria-label="Core paths"><ul>'
            + "".join(items) + "</ul></nav>")


def page(*, title: str, description: str, current: str, body: str,
         script: str = "") -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} — Batch Passport</title>
<meta name="description" content="{esc(description)}">
<style>{STYLE}</style>
</head>
<body>
<a class="skip" href="#main">Skip to main content</a>
<header class="site">
  <p class="eyebrow">Batch Passport India · pilot (fictional fixture data)</p>
  <p class="brand">Records that survive the project</p>
  {_nav(current)}
</header>
<main id="main" tabindex="-1">
<h1>{esc(title)}</h1>
<p class="muted">{esc(description)}</p>
<div id="errors" class="error" role="alert" tabindex="-1" hidden></div>
{body}
</main>
<footer class="site">
  <p>This pilot records evidence and obligations. It never grants permission to discharge water:
  official decisions stay with the competent authority through its own channel.</p>
</footer>
<noscript><p class="muted">This page works without JavaScript for reading. The
forms below need JavaScript in the pilot because they call the versioned API
with a session token.</p></noscript>
<script>{_COMMON_SCRIPT}
{script}</script>
</body>
</html>
"""


_PILOT_SCRIPT = """
const lookupForm = $("#lookup-form");
if (lookupForm) {
  lookupForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearErrors();
    const project = $("#project-id").value.trim();
    const target = $("#pilot-summary");
    if (!project) {
      target.textContent = "Name the project whose register you want to read.";
      return;
    }
    if (!token) {
      target.textContent = "Start a demo session first; the register needs one.";
      return;
    }
    try {
      const state = await api("/v1/projects/" + encodeURIComponent(project) + "/pilot");
      const open = state.open_areas.length
        ? state.open_areas.join(", ") + " are still under their §31 default."
        : "Every blocking owner has signed.";
      target.textContent = state.state.replace(/_/g, " ") + ". " + open +
        " Approved: " + (state.approved ? "yes" : "no") + ".";
      announce(target.textContent,
               {word: state.state.replace(/_/g, " "),
                kind: state.approved ? "ok" : "review"});
    } catch (error) { fail(error); }
  });
}
"""

_COMMON_SCRIPT = """
const $ = (selector) => document.querySelector(selector);
let token = null;
let projectId = null;
let myOrg = null;
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}
async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: {"Content-Type": "application/json",
              ...(token ? {Authorization: "Bearer " + token} : {})},
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(body.message || response.statusText);
    error.code = body.code || "HTTP_" + response.status;
    error.nextActions = body.next_actions || [];
    throw error;
  }
  return body;
}
function announce(text, state) {
  const region = $("#status");
  if (!region) return;
  region.innerHTML = (state ? badge(state.word, state.kind) + " " : "") + esc(text);
}
function badge(word, kind) {
  return '<span class="status status--' + kind + '"><span aria-hidden="true">■</span> ' +
         esc(word) + "</span>";
}
function fail(error) {
  const box = $("#errors");
  box.textContent = (error.code ? error.code + ": " : "") + error.message +
    (error.nextActions && error.nextActions.length
      ? " Next: " + error.nextActions.join(", ") : "");
  box.hidden = false;
  box.focus();
  announce("Not recorded. Fix the problem above and try again.",
           {word: "ERROR", kind: "held"});
}
function clearErrors() {
  const box = $("#errors");
  box.hidden = true;
  box.textContent = "";
}
async function startSession() {
  const select = $("#person");
  const option = select.options[select.selectedIndex];
  if (!option || !option.value) { throw new Error("Choose a demo person first."); }
  const session = await api("/v1/dev/sessions", {method: "POST", body: JSON.stringify({
    person_id: option.value,
    acting_org_id: option.dataset.org,
    mfa_verified: option.dataset.mfa === "true",
  })});
  token = session.token;
  const me = await api("/v1/me");
  myOrg = me.acting_organisation && me.acting_organisation.id;
  $("#me").innerHTML = "Acting as <strong>" + esc(me.display_name) + "</strong> for " +
    "<strong>" + esc(me.acting_organisation.legal_name) + "</strong> · MFA verified: " +
    (me.mfa_verified ? "yes" : "no");
  const projects = await api("/v1/projects");
  const project = projects.items.find((p) => p.programme === "IN-MH-TTC-DEMO") || projects.items[0];
  projectId = project ? project.id : null;
  if ($("#project")) {
    $("#project").value = projectId || "";
  }
  document.dispatchEvent(new Event("session-started"));
  announce("Session started. " + (projectId ? "Project " + projectId + " is in scope." : ""),
           {word: "SIGNED IN", kind: "ok"});
}
async function loadPeople() {
  const select = $("#person");
  if (!select) return;
  try {
    const data = await api("/v1/dev/users");
    select.innerHTML = '<option value="">Choose a demo person</option>' +
      data.items.map((u) => '<option value="' + esc(u.person_id) + '" data-org="' +
        esc(u.organisation_id) + '" data-mfa="' + u.mfa_enrolled + '">' +
        esc(u.display_name) + " — " + esc(u.role) + " (MFA " +
        (u.mfa_enrolled ? "enrolled" : "not enrolled") + ")</option>").join("");
  } catch (error) {
    announce("Demo identities are unavailable because the server is not in dev mode.",
             {word: "NOT AVAILABLE", kind: "review"});
  }
}
document.addEventListener("DOMContentLoaded", () => {
  loadPeople();
  const signIn = $("#sign-in");
  if (signIn) signIn.addEventListener("click", () => startSession().catch(fail));
});
"""


def _session_panel() -> str:
    return """
<section aria-labelledby="session-h">
  <h2 id="session-h">Act on the record</h2>
  <p class="muted" id="session-help">Production uses the organisation's identity
  provider with MFA. Demo sessions exist only when the server runs with
  <code>BATCH_PASSPORT_DEV_MODE=1</code>.</p>
  <label for="person">Demo person</label>
  <select id="person" aria-describedby="session-help">
    <option value="">Choose a demo person</option>
  </select>
  <div class="row">
    <button id="sign-in" type="button">Start demo session</button>
  </div>
  <p id="me" class="muted">Not signed in.</p>
</section>"""


def _status_region(initial: str) -> str:
    return (f'<div id="status" class="status-region" role="status" '
            f'aria-live="polite">{esc(initial)}</div>')


def render_index() -> str:
    body = """
<section aria-labelledby="paths-h">
  <h2 id="paths-h">Core paths</h2>
  <p>Each path is completable with a keyboard alone and announces its result
  through a status region. States are written as words, not colours.</p>
  <ul>
    <li><a href="/app/return">Record a return</a> — opens a batch, records its
      opening quantity and declaration, then shows what was recorded.</li>
    <li><a href="/app/stop-report">Report a stop</a> — places a protective stop
      on a case after a review step, and never removes one.</li>
    <li><a href="/app/export">Request an export</a> — asks for a signed package
      with a named purpose and audience.</li>
    <li><a href="/app/signing-review">Review before signing</a> — reads the
      packet first; the sign control stays disabled until the review is
      confirmed.</li>
  </ul>
</section>
<section aria-labelledby="state-h">
  <h2 id="state-h">How states are shown</h2>
  <p>
    <span class="status status--held"><span aria-hidden="true">■</span> HELD — stop in force</span>
    <span class="status status--review"><span aria-hidden="true">▲</span> REVIEW — a person must look</span>
    <span class="status status--ok"><span aria-hidden="true">●</span> READY — nothing outstanding</span>
  </p>
  <p class="muted">Every state carries a symbol, a word and a bordered shape, so
  it survives greyscale, colour-vision deficiency and a screen reader.</p>
</section>
""" + _status_region("Nothing recorded yet in this page session.")
    return page(title="Overview",
                description="Accessible core paths for the fictional pilot fixture.",
                current="/app", body=body + _session_panel())


def render_return_page() -> str:
    body = """
<section aria-labelledby="return-h">
  <h2 id="return-h">Return details</h2>
  <form id="return-form" aria-describedby="return-help">
    <p id="return-help" class="hint">A return opens a case with its opening
    quantity, state and declaration. Nothing is dispatched here.</p>

    <label for="project">Project identifier
      <span class="hint">Filled in when a demo session starts.</span>
    </label>
    <input id="project" name="project" autocomplete="off" required aria-required="true">

    <label for="return-quantity">Opening quantity
      <span class="hint" id="quantity-help">For example “12 kL” or “45000 L”.</span>
    </label>
    <input id="return-quantity" name="quantity" inputmode="text" required
           aria-required="true" aria-describedby="quantity-help">

    <fieldset>
      <legend>Opening quantity state</legend>
      <p class="hint" id="state-help">Choose the state of the measurement, not an
      estimate of its accuracy.</p>
      <label for="state-measured"><input type="radio" id="state-measured"
        name="opening_state" value="measured" checked aria-describedby="state-help"> Measured</label>
      <label for="state-estimated"><input type="radio" id="state-estimated"
        name="opening_state" value="estimated"> Estimated</label>
      <label for="state-unknown"><input type="radio" id="state-unknown"
        name="opening_state" value="unknown"> Unknown</label>
    </fieldset>

    <label for="return-purpose">Event purpose
      <span class="hint">For example “COMMISSIONING_DISCHARGE”.</span>
    </label>
    <input id="return-purpose" name="purpose" value="COMMISSIONING_DISCHARGE">

    <label for="declaration">Declaration assertion
      <span class="hint" id="declaration-help">Required before a return may be
      signed. Choose “complete” only when every additive is declared.</span>
    </label>
    <select id="declaration" name="declaration"
            aria-describedby="declaration-help">
      <option value="none">None declared</option>
      <option value="complete">Complete — every additive is declared</option>
    </select>

    <div class="row">
      <button id="return-submit" type="submit">Record the return</button>
      <button id="return-reset" class="secondary" type="reset">Clear the form</button>
    </div>
  </form>
</section>
<section aria-labelledby="return-review-h">
  <h2 id="return-review-h">What will be recorded</h2>
  <dl class="summary" id="return-summary">
    <dt>Case</dt><dd id="summary-case">A new case for this project</dd>
    <dt>Opening quantity</dt><dd id="summary-quantity">As entered above</dd>
    <dt>State</dt><dd id="summary-state">As chosen above</dd>
    <dt>Declaration</dt><dd id="summary-declaration">As chosen above</dd>
  </dl>
</section>
""" + _status_region("No return recorded yet.") + _session_panel()
    script = """
const form = $("#return-form");
function refreshSummary() {
  $("#summary-quantity").textContent = $("#return-quantity").value || "As entered above";
  const state = document.querySelector('input[name="opening_state"]:checked');
  $("#summary-state").textContent = state ? state.value : "unknown";
  $("#summary-declaration").textContent = $("#declaration").value;
}
["#return-quantity", "#declaration"].forEach((selector) => {
  const field = $(selector);
  if (field) field.addEventListener("input", refreshSummary);
});
document.querySelectorAll('input[name="opening_state"]').forEach((field) =>
  field.addEventListener("change", refreshSummary));
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearErrors();
  try {
    if (!token) throw new Error("Start a demo session first.");
    const state = document.querySelector('input[name="opening_state"]:checked').value;
    const batch = await api("/v1/batches", {method: "POST", body: JSON.stringify({
      project_id: $("#project").value || projectId,
      opening_litres_raw: $("#return-quantity").value,
      opening_state: state,
      event_purpose: $("#return-purpose").value,
    })});
    const revision = batch.revisions[batch.revisions.length - 1];
    const declaration = $("#declaration").value;
    if (declaration && declaration !== "none") {
      await api("/v1/revisions/" + revision.id + "/declaration-assertion",
        {method: "POST", body: JSON.stringify({
          assertion: declaration, basis: "Return form (fictional pilot)"})});
    }
    $("#summary-case").textContent = batch.id + " · revision " + revision.revision_no;
    announce("Return recorded as case " + batch.id + ", revision " +
             revision.revision_no + ", opening quantity " +
             batch.opening_litres + " litres recorded as " + state + ".",
             {word: "RECORDED", kind: "ok"});
  } catch (error) { fail(error); }
});
"""
    return page(title="Record a return",
                description="Opens a case, records its opening quantity and declaration, and states what was recorded.",
                current="/app/return", body=body, script=script)


def render_stop_report_page() -> str:
    body = """
<section aria-labelledby="stop-h">
  <h2 id="stop-h">Stop report</h2>
  <p id="stop-help" class="hint">A stop report places a protective hold. It takes
  effect in the same transaction as the report and is never removed here — a
  release is a separate, reasoned act.</p>
  <form id="stop-form" aria-describedby="stop-help">
    <label for="stop-batch">Case identifier
      <span class="hint">The case the stop covers.</span>
    </label>
    <input id="stop-batch" name="batch" required aria-required="true"
           aria-describedby="stop-help">

    <label for="stop-scope">Scope</label>
    <select id="stop-scope" name="scope">
      <option value="BATCH">This case only</option>
      <option value="PROJECT">The whole project</option>
      <option value="EVENT_CLASS">This class of event</option>
    </select>

    <label for="stop-concern">What was observed
      <span class="hint" id="concern-help">One or two sentences, in plain words.
      This text is shown to everyone who relies on the record.</span>
    </label>
    <textarea id="stop-concern" name="concern" required aria-required="true"
              aria-describedby="concern-help"></textarea>

    <label for="stop-occurred">When it was observed
      <span class="hint">Date and time with a time zone, for example
      2026-12-27T09:30:00+05:30.</span>
    </label>
    <input id="stop-occurred" name="occurred" autocomplete="off">

    <label for="stop-issuer">Issuer reference
      <span class="hint">Who reported it, as recorded on the notice.</span>
    </label>
    <input id="stop-issuer" name="issuer" autocomplete="off">

    <fieldset>
      <legend>Review before recording</legend>
      <p class="hint" id="stop-review-hint">Read the summary below. A stop blocks
      reliance on the affected case immediately.</p>
      <dl class="summary" id="stop-review-summary">
        <dt>Case</dt><dd id="review-batch">Not entered yet</dd>
        <dt>Scope</dt><dd id="review-scope">This case only</dd>
        <dt>What was observed</dt><dd id="review-concern">Not entered yet</dd>
      </dl>
      <label for="stop-confirm">
        <input type="checkbox" id="stop-confirm" name="confirm" required
               aria-required="true" aria-describedby="stop-review-hint">
        I have read the summary above and I am reporting a protective stop.
      </label>
    </fieldset>

    <div class="row">
      <button id="stop-submit" type="submit" disabled
              aria-describedby="stop-review-hint">Record the stop</button>
    </div>
  </form>
</section>
""" + _status_region("No stop recorded yet.") + _session_panel()
    script = """
function refreshStopSummary() {
  $("#review-batch").textContent = $("#stop-batch").value || "Not entered yet";
  $("#review-scope").textContent = $("#stop-scope").options[$("#stop-scope").selectedIndex].text;
  $("#review-concern").textContent = $("#stop-concern").value || "Not entered yet";
  $("#stop-submit").disabled = !$("#stop-confirm").checked;
}
["#stop-batch", "#stop-concern"].forEach((selector) =>
  $(selector).addEventListener("input", refreshStopSummary));
$("#stop-scope").addEventListener("change", refreshStopSummary);
$("#stop-confirm").addEventListener("change", refreshStopSummary);
$("#stop-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearErrors();
  try {
    if (!token) throw new Error("Start a demo session first.");
    if (!$("#stop-confirm").checked) throw new Error("Confirm the review first.");
    const hold = await api("/v1/batches/" + encodeURIComponent($("#stop-batch").value) +
      "/holds", {method: "POST", body: JSON.stringify({
        scope_type: $("#stop-scope").value,
        concern_text: $("#stop-concern").value,
        occurred_at: $("#stop-occurred").value || undefined,
        issuer_ref: $("#stop-issuer").value,
        source: "written",
      })});
    announce("Stop " + hold.id + " recorded with state " + hold.status +
             ". The case is held until a reasoned release.",
             {word: "HELD", kind: "held"});
  } catch (error) { fail(error); }
});
"""
    return page(title="Report a stop",
                description="Places a protective stop after a review step and states the resulting state in words.",
                current="/app/stop-report", body=body, script=script)


def render_export_page() -> str:
    body = """
<section aria-labelledby="export-h">
  <h2 id="export-h">Export request</h2>
  <form id="export-form" aria-describedby="export-help">
    <p id="export-help" class="hint">An export is a signed package bounded by a
    committed sequence. It records why it was requested and who may read it.</p>

    <label for="project">Project</label>
    <select id="project" name="project" required aria-required="true"
            aria-describedby="export-help">
      <option value="">Choose a project</option>
    </select>

    <label for="export-purpose">Purpose
      <span class="hint" id="purpose-help">The documented reason written on the
      package. The list is fixed, so a purpose cannot be invented at the
      keyboard.</span>
    </label>
    <select id="export-purpose" name="purpose" required aria-required="true"
            aria-describedby="purpose-help">
      <option value="INTERNAL_REVIEW">Internal review</option>
      <option value="AUDIT">Audit</option>
      <option value="DISPUTE">Dispute</option>
      <option value="DISCLOSURE_REQUEST">Disclosure request</option>
      <option value="COURT_ORDER">Court order</option>
      <option value="EXIT">Exit</option>
    </select>

    <fieldset>
      <legend>Permitted audience</legend>
      <p class="hint" id="audience-help">Choose at least one organisation that
      may read the package. The list is the project's recorded parties; adding
      an organisation that is not a party is refused, and your own organisation
      must be included or the package cannot be assembled.</p>
      <div id="audience-options">
        <p class="hint">Parties load when a project is chosen.</p>
      </div>
    </fieldset>

    <fieldset>
      <legend>Profile</legend>
      <label for="profile-full"><input type="radio" id="profile-full"
        name="profile" value="FULL" checked> Full — all committed records</label>
      <label for="profile-redacted"><input type="radio" id="profile-redacted"
        name="profile" value="REDACTED"> Redacted — a derivative that cannot claim
        original completeness</label>
    </fieldset>

    <div class="row">
      <button id="export-submit" type="submit">Request the export</button>
    </div>
  </form>
</section>
<section aria-labelledby="export-review-h">
  <h2 id="export-review-h">What will be requested</h2>
  <dl class="summary" id="export-summary">
    <dt>Project</dt><dd id="export-summary-project">Not chosen yet</dd>
    <dt>Purpose</dt><dd id="export-summary-purpose">Internal review</dd>
    <dt>Audience</dt><dd id="export-summary-audience">No organisation chosen yet</dd>
    <dt>Profile</dt><dd id="export-summary-profile">Full</dd>
  </dl>
</section>
""" + _status_region("No export requested yet.") + _session_panel()
    script = """
function chosenAudience() {
  return [...document.querySelectorAll('input[name="audience"]:checked')]
    .map((input) => input.value);
}
function refreshExportSummary() {
  const select = $("#project");
  $("#export-summary-project").textContent = select.value
    ? select.options[select.selectedIndex].text : "Not chosen yet";
  $("#export-summary-purpose").textContent =
    $("#export-purpose").options[$("#export-purpose").selectedIndex].text;
  const audience = chosenAudience();
  $("#export-summary-audience").textContent = audience.length
    ? audience.join(", ") : "No organisation chosen yet";
  const profile = document.querySelector('input[name="profile"]:checked');
  $("#export-summary-profile").textContent = profile ? profile.value : "FULL";
}
async function loadProjects() {
  const select = $("#project");
  if (!select || !token) return;
  const data = await api("/v1/projects");
  select.innerHTML = '<option value="">Choose a project</option>' +
    data.items.map((p) => '<option value="' + esc(p.id) + '">' + esc(p.id) +
      " — " + esc(p.name) + "</option>").join("");
  select.value = projectId || (data.items[0] ? data.items[0].id : "");
  await loadParties();
}
async function loadParties() {
  const project = $("#project").value;
  const box = $("#audience-options");
  if (!project) {
    box.innerHTML = '<p class="hint">Parties load when a project is chosen.</p>';
    return;
  }
  const detail = await api("/v1/projects/" + encodeURIComponent(project));
  const seen = new Set();
  const options = [];
  (detail.parties || []).forEach((party) => {
    if (!party.organisation_id || seen.has(party.organisation_id)) return;
    seen.add(party.organisation_id);
    const id = "aud-" + party.organisation_id;
    options.push('<label for="' + esc(id) + '"><input type="checkbox" id="' +
      esc(id) + '" name="audience" value="' + esc(party.organisation_id) + '"> ' +
      esc(party.party_role).replace(/_/g, " ") + " — " +
      esc(party.organisation_id) + "</label>");
  });
  box.innerHTML = options.length
    ? options.join("")
    : '<p class="hint">This project records no organisation parties yet.</p>';
  box.querySelectorAll('input[name="audience"]').forEach((input) => {
    if (myOrg && input.value === myOrg) {
      input.checked = true;
      input.parentElement.appendChild(document.createTextNode(" (your organisation)"));
    }
    input.addEventListener("change", refreshExportSummary);
  });
  refreshExportSummary();
}
$("#project").addEventListener("change", () => loadParties().catch(fail));
document.addEventListener("session-started", () => loadProjects().catch(fail));
$("#export-purpose").addEventListener("change", refreshExportSummary);
document.querySelectorAll('input[name="profile"]').forEach((field) =>
  field.addEventListener("change", refreshExportSummary));
$("#export-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearErrors();
  try {
    if (!token) throw new Error("Start a demo session first.");
    const audience = chosenAudience();
    const error = new Error("Choose at least one permitted audience organisation.");
    if (!audience.length) { error.code = "AUDIENCE_REQUIRED"; throw error; }
    const project = $("#project").value || projectId;
    const profile = document.querySelector('input[name="profile"]:checked').value;
    const package_ = await api("/v1/projects/" + encodeURIComponent(project) +
      "/exports", {method: "POST", body: JSON.stringify({
        purpose: $("#export-purpose").value,
        audience: audience,
        profile: profile,
      })});
    announce("Export " + (package_.package_id || package_.id) +
             " requested for " + audience.join(", ") + ". Content digest " +
             (package_.content_digest || "recorded") + ".",
             {word: "REQUESTED", kind: "ok"});
  } catch (error) { fail(error); }
});
loadProjects().catch(fail);
"""
    return page(title="Request an export",
                description="Requests a signed package with a recorded purpose, audience and profile.",
                current="/app/export", body=body, script=script)


def render_signing_review_page() -> str:
    body = """
<section aria-labelledby="load-h">
  <h2 id="load-h">Load the packet to review</h2>
  <form id="load-form" aria-describedby="load-help">
    <p id="load-help" class="hint">The review is read-only. Signing happens after
    it, in a separate step, and only once the reviewer has confirmed they read
    this summary.</p>
    <label for="revision">Revision identifier</label>
    <input id="revision" name="revision" required aria-required="true"
           aria-describedby="load-help">

    <label for="intent">What you are signing
      <span class="hint" id="intent-help">The statement is fixed by the system;
      choosing here records which one this review covers.</span>
    </label>
    <select id="intent" name="intent" aria-describedby="intent-help">
      <option value="SUBMITTER_ATTESTATION">I attest to the submission identified below.</option>
      <option value="RECEIPT_ACKNOWLEDGEMENT">I acknowledge receipt of this revision for review.</option>
      <option value="DECISION_VERIFICATION">I confirm the external decision identified below and the scope of my verification.</option>
    </select>

    <div class="row">
      <button id="load-review" type="submit">Load review</button>
    </div>
  </form>
</section>
<section id="review" class="review" aria-labelledby="review-h" hidden>
  <h2 id="review-h">Review before signing</h2>
  <p class="hint" id="review-summary-hint">This is what will be signed: the
  revision, its quantities, declarations and the decision text. Nothing here can
  be edited from this page. A draft can be reviewed but not signed — sealing
  comes first, and a refusal is announced in plain words.</p>
  <dl class="summary" id="review-summary" aria-describedby="review-summary-hint">
    <dt>Revision</dt><dd id="review-revision">—</dd>
    <dt>Case</dt><dd id="review-batch">—</dd>
    <dt>Quantity</dt><dd id="review-quantity">—</dd>
    <dt>Declaration</dt><dd id="review-declaration">—</dd>
    <dt>Sealed</dt><dd id="review-sealed">—</dd>
    <dt>Decision on record</dt><dd id="review-decision">—</dd>
    <dt>Conditions</dt><dd id="review-conditions">—</dd>
    <dt>What you are signing</dt><dd id="review-statement">—</dd>
  </dl>
  <label for="reviewed">
    <input type="checkbox" id="reviewed" name="reviewed" aria-describedby="review-summary-hint">
    I have read the review above and I am ready to sign.
  </label>
  <div class="row">
    <button id="sign" type="submit" form="sign-form" disabled
            aria-describedby="review-summary-hint">Request the signing challenge</button>
  </div>
</section>
""" + _status_region("No packet loaded yet.") + _session_panel()
    script = """
let currentRevision = null;
$("#load-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearErrors();
  try {
    if (!token) throw new Error("Start a demo session first.");
    const revisionId = $("#revision").value.trim();
    const revision = await api("/v1/revisions/" + encodeURIComponent(revisionId));
    currentRevision = revision;
    const decision = await api("/v1/revisions/" + encodeURIComponent(revisionId) + "/decisions")
      .catch(() => ({items: []}));
    const latest = (decision.items || [])[0] || null;
    $("#review-revision").textContent = revision.id + " (revision " + revision.revision_no + ")";
    $("#review-batch").textContent = revision.batch_id;
    $("#review-quantity").textContent = revision.quantity && revision.quantity.requested_litres
      ? revision.quantity.requested_litres + " L (" + revision.quantity.unit + ")"
      : "Not recorded";
    $("#review-declaration").textContent = revision.declaration_assertion
      ? revision.declaration_assertion.assertion : "None declared";
    $("#review-sealed").textContent = revision.sealed_at
      ? "yes, sealed at " + revision.sealed_at
      : "not yet — sealing is required before signing";
    $("#review-decision").textContent = latest
      ? ("External authorisation: " + (latest.is_authorisation ? "yes" : "no") +
         " · intent " + (latest.intent || "unstated") +
         " · external reference " + (latest.external_ref || "none"))
      : "No decision recorded yet";
    let conditions = [];
    try { conditions = JSON.parse((latest && latest.conditions_json) || "[]"); } catch (e) { conditions = []; }
    $("#review-conditions").textContent = conditions.length
      ? conditions.map((c) => c.text || String(c)).join("; ") : "None";
    $("#review-statement").textContent =
      $("#intent").options[$("#intent").selectedIndex].text;
    $("#review").hidden = false;
    $("#reviewed").checked = false;
    $("#sign").disabled = true;
    $("#review-h").focus();
    announce("Review loaded for revision " + revision.id + ". Confirm the review to enable signing.",
             {word: "REVIEW", kind: "review"});
  } catch (error) { fail(error); }
});
$("#reviewed").addEventListener("change", () => {
  $("#sign").disabled = !$("#reviewed").checked;
});
$("#sign").addEventListener("click", async (event) => {
  event.preventDefault();
  clearErrors();
  try {
    const challenge = await api("/v1/signing/challenges", {method: "POST",
      body: JSON.stringify({revision_id: currentRevision.id,
                            intent: $("#intent").value,
                            destination: "Utility review desk (fictional)"})});
    announce("Signing challenge " + (challenge.challenge_id || challenge.id) +
             " opened for " + $("#intent").value +
             ", expiring " + (challenge.expires_at || "shortly") +
             ". Complete the ceremony with the signatory's own device.",
             {word: "CHALLENGE OPEN", kind: "review"});
  } catch (error) { fail(error); }
});
"""
    return page(title="Review before signing",
                description="Reads the packet first; the sign control stays disabled until the review is confirmed.",
                current="/app/signing-review", body=body, script=script)


def render_audit_page(report: dict) -> str:
    manual_rows = "".join(
        f'<tr><th scope="row">{esc(item["criterion"])}</th>'
        f'<td>{esc(item["level"])}</td><td>{esc(item["name"])}</td>'
        f'<td>{esc(item["how"])}</td></tr>'
        for item in report.get("manual", []))
    limit_items = "".join(f"<li>{esc(item)}</li>"
                          for item in report.get("limits", []))
    rows = []
    for page_report in report["pages"]:
        rows.append(
            "<tr><th scope=\"row\">{source}</th><td>{passes}</td><td>{fails}</td>"
            "<td>{state}</td></tr>".format(
                source=esc(page_report["source"]),
                passes=page_report["passes"], fails=page_report["fails"],
                state=(status_badge("PASS", "ok") if page_report["passed"]
                       else status_badge("FAIL", "held"))))
    criteria = "".join(
        f"<tr><th scope=\"row\">{esc(c['criterion'])}</th><td>{esc(c['level'])}</td>"
        f"<td>{esc(c['name'])}</td><td>{esc(c['state'])}</td></tr>"
        for c in report["criteria"])
    findings = "".join(
        f"<li>{esc(f['criterion'])} — {esc(f['rule'])}: {esc(f['detail'])}</li>"
        for f in report["failures"]) or "<li>No failing checks.</li>"
    body = f"""
<section aria-labelledby="summary-h">
  <h2 id="summary-h">Conformance summary</h2>
  <p>Target: <strong>{esc(report["target"])}</strong>. Result:
    {status_badge("PASS" if report["passed"] else "FAIL",
                  "ok" if report["passed"] else "held")}
    — {esc(report["summary"])}</p>
  <table>
    <caption>Automated checks per page</caption>
    <thead><tr><th scope="col">Page</th><th scope="col">Checks passed</th>
      <th scope="col">Checks failed</th><th scope="col">State</th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table>
</section>
<section aria-labelledby="criteria-h">
  <h2 id="criteria-h">Success criteria covered</h2>
  <table>
    <caption>WCAG 2.2 criteria checked by this audit</caption>
    <thead><tr><th scope="col">Criterion</th><th scope="col">Level</th>
      <th scope="col">Name</th><th scope="col">State</th></tr></thead>
    <tbody>{criteria}</tbody>
  </table>
</section>
<section aria-labelledby="findings-h">
  <h2 id="findings-h">Findings</h2>
  <ul>{findings}</ul>
  <h3 id="manual-h">Left to manual testing</h3>
  <table aria-describedby="manual-h">
    <caption>Criteria this audit does not claim</caption>
    <thead><tr><th scope="col">Criterion</th><th scope="col">Level</th>
      <th scope="col">Name</th><th scope="col">How it is checked</th></tr></thead>
    <tbody>{manual_rows}</tbody>
  </table>
  <h3 id="limits-h">Limits of this report</h3>
  <ul id="limits">{limit_items}</ul>
  <p class="muted">An automated structural audit is not a substitute for
  testing with a screen reader and a keyboard. The manual scripts are recorded
  in docs/pr-31.md.</p>
</section>
""" + _status_region("The report is on the page; its summary has not been announced yet.")
    script = f"""
announce({report["summary"]!r} + " Result: " +
         {("PASS" if report["passed"] else "FAIL")!r} + ".",
         {{word: {"'PASS'" if report["passed"] else "'FAIL'"!r},
          kind: {"'ok'" if report["passed"] else "'held'"!r}}});
"""
    return page(title="Accessibility conformance report",
                description="Automated WCAG 2.2 AA checks over the core paths.",
                current="/app/audit", body=body, script=script)



def render_operations_page() -> str:
    body = """
<section aria-labelledby="reliance-h">
  <h2 id="reliance-h">Reliance right now</h2>
  <p id="reliance-state"><span class="status status--review"><span aria-hidden="true">▲</span> CHECKING</span>
  the dependency checks have not answered yet.</p>
  <p id="reliance-summary" class="muted">Nothing is blocked until a check
  reports itself unavailable.</p>
</section>

<section aria-labelledby="states-h">
  <h2 id="states-h">How states are shown</h2>
  <p>
    <span class="status status--ok"><span aria-hidden="true">●</span> OK — the check answered</span>
    <span class="status status--review"><span aria-hidden="true">▲</span> DEGRADED — a person must look</span>
    <span class="status status--held"><span aria-hidden="true">■</span> UNAVAILABLE — reliance is blocked</span>
  </p>
  <p class="muted">Every state carries a symbol, a word and a bordered shape, so
  it survives greyscale, colour-vision deficiency and a screen reader.</p>
</section>

<section aria-labelledby="checks-h">
  <h2 id="checks-h">Dependency checks</h2>
  <p class="muted" id="checks-help">A check that cannot answer is reported
  unavailable; it is never assumed healthy. Reliance-bearing checks block new
  reliance while they are unavailable.</p>
  <table aria-describedby="checks-help">
    <caption>What is being checked, who owns it and its tested fallback</caption>
    <thead><tr><th scope="col">Check</th><th scope="col">Owning group</th>
      <th scope="col">State</th><th scope="col">Detail</th>
      <th scope="col">Tested fallback</th></tr></thead>
    <tbody id="checks-body">
      <tr><td colspan="5">Loading the dependency checks…</td></tr>
    </tbody>
  </table>
</section>

<section aria-labelledby="signals-h">
  <h2 id="signals-h">Signals</h2>
  <h3 id="queue-h">Queue age</h3>
  <dl class="summary" aria-describedby="queue-h" id="queue-summary">
    <dt>Oldest task</dt><dd id="queue-oldest">Not loaded yet</dd>
    <dt>Threshold</dt><dd id="queue-threshold">Five minutes per normal task</dd>
    <dt>Breaches</dt><dd id="queue-breaches">Not loaded yet</dd>
  </dl>
  <h3 id="archive-h">Archive gaps</h3>
  <dl class="summary" aria-describedby="archive-h" id="archive-summary">
    <dt>Witnessed sequence</dt><dd id="archive-witnessed">Not loaded yet</dd>
    <dt>This copy</dt><dd id="archive-local">Not loaded yet</dd>
    <dt>Missing</dt><dd id="archive-missing">Not loaded yet</dd>
  </dl>
  <h3 id="grants-h">Expired grants</h3>
  <dl class="summary" aria-describedby="grants-h" id="grants-summary">
    <dt>Unrevoked and expired</dt><dd id="grants-expired">Not loaded yet</dd>
    <dt>Past the grace window</dt><dd id="grants-grace">Not loaded yet</dd>
    <dt>Expired invitations</dt><dd id="grants-invitations">Not loaded yet</dd>
  </dl>
  <h3 id="deliveries-h">Delivery failures</h3>
  <dl class="summary" aria-describedby="deliveries-h" id="deliveries-summary">
    <dt>Failed notices</dt><dd id="deliveries-failed">Not loaded yet</dd>
    <dt>Failed attempts</dt><dd id="deliveries-attempts">Not loaded yet</dd>
    <dt>Overdue acknowledgements</dt><dd id="deliveries-overdue">Not loaded yet</dd>
  </dl>
</section>

<section aria-labelledby="roster-h">
  <h2 id="roster-h">Staffed escalation contacts</h2>
  <p class="muted" id="roster-help">A group is covered only when a contact's
  staffed window covers this moment; a contact counts only after its test
  record is on file.</p>
  <table aria-describedby="roster-help">
    <caption>Groups, their staffed contacts and the last attestation</caption>
    <thead><tr><th scope="col">Group</th><th scope="col">Contact</th>
      <th scope="col">Channel</th><th scope="col">Contact reference</th>
      <th scope="col">Staffed window</th><th scope="col">State</th></tr></thead>
    <tbody id="roster-body">
      <tr><td colspan="6">Loading the roster…</td></tr>
    </tbody>
  </table>
</section>

<section aria-labelledby="fallbacks-h">
  <h2 id="fallbacks-h">Tested fallback instructions</h2>
  <table>
    <caption>One instruction per dependency, with the date it was last tested</caption>
    <thead><tr><th scope="col">Check</th><th scope="col">Instruction</th>
      <th scope="col">Reference</th><th scope="col">Last tested</th>
      <th scope="col">State</th></tr></thead>
    <tbody id="fallbacks-body">
      <tr><td colspan="5">Loading the fallback instructions…</td></tr>
    </tbody>
  </table>
</section>

<section aria-labelledby="incidents-h">
  <h2 id="incidents-h">Open incidents and alerts</h2>
  <p class="muted" id="incidents-help">Dispatch is not acknowledgement: an
  incident reopens reliance only when every required recipient has acknowledged
  the alarm through a direct channel.</p>
  <ul id="incidents-list" aria-describedby="incidents-help">
    <li>No incident has been loaded yet.</li>
  </ul>
  <h3 id="alerts-h">Outstanding alerts</h3>
  <ul id="alerts-list" aria-describedby="alerts-h">
    <li>No alert has been loaded yet.</li>
  </ul>
</section>

<section aria-labelledby="interrupt-h">
  <h2 id="interrupt-h">Interrupt a dependency</h2>
  <form id="interrupt-form" aria-describedby="interrupt-help">
    <p id="interrupt-help" class="hint">Recording an interruption alerts the
    staffed groups in the same transaction and blocks new reliance while the
    check is unavailable. Closing the incident is a separate, evidenced act.</p>

    <label for="dependency">Dependency
      <span class="hint">The check that is unavailable.</span>
    </label>
    <select id="dependency" name="dependency" required aria-required="true"
            aria-describedby="interrupt-help">
      <option value="">Choose a dependency</option>
    </select>

    <fieldset>
      <legend>Severity</legend>
      <p class="hint" id="severity-help">Severity decides who is expected to
      act, not how loud the alarm is.</p>
      <label for="severity-1"><input type="radio" id="severity-1"
        name="severity" value="1" checked aria-describedby="severity-help">
        S1 — a core workflow is blocked with a safe fallback</label>
      <label for="severity-0"><input type="radio" id="severity-0"
        name="severity" value="0" aria-describedby="severity-help">
        S0 — false authority, a lost stop or exposed records</label>
      <label for="severity-2"><input type="radio" id="severity-2"
        name="severity" value="2" aria-describedby="severity-help">
        S2 — degraded, an owner and a workaround are enough</label>
    </fieldset>

    <label for="interrupt-summary">What is unavailable
      <span class="hint" id="summary-help">Plain words, shown on the alert and
      in the audit record.</span>
    </label>
    <textarea id="interrupt-summary" name="summary" required
              aria-required="true" aria-describedby="summary-help"></textarea>

    <label for="fallback-note">What is being done instead
      <span class="hint" id="fallback-note-help">Required only when the
      dependency has no tested fallback; otherwise the tested instruction is
      used.</span>
    </label>
    <input id="fallback-note" name="fallback_note" autocomplete="off"
           aria-describedby="fallback-note-help">

    <fieldset>
      <legend>Review before alerting</legend>
      <dl class="summary" id="interrupt-review">
        <dt>Dependency</dt><dd id="review-dependency">Not chosen yet</dd>
        <dt>Severity</dt><dd id="review-severity">S1</dd>
        <dt>Groups alerted</dt><dd id="review-groups">Not loaded yet</dd>
        <dt>Tested fallback</dt><dd id="review-fallback">Not loaded yet</dd>
      </dl>
      <label for="interrupt-confirm">
        <input type="checkbox" id="interrupt-confirm" name="confirm" required
               aria-required="true" aria-describedby="interrupt-help">
        I have read the review and I am raising this alarm.
      </label>
    </fieldset>

    <div class="row">
      <button id="interrupt-submit" type="submit" disabled
              aria-describedby="interrupt-help">Interrupt the dependency</button>
    </div>
  </form>
</section>
""" + _status_region("Operations view not loaded yet.") + _session_panel()
    script = """
let registry = [];

function stateBadge(state) {
  const kind = state === "OK" ? "ok" : state === "UNAVAILABLE" ? "held" : "review";
  const symbol = state === "OK" ? "●" : state === "UNAVAILABLE" ? "■" : "▲";
  return '<span class="status status--' + kind + '"><span aria-hidden="true">' +
    symbol + "</span> " + esc(state) + "</span>";
}

function cell(text) { return "<td>" + esc(text) + "</td>"; }

function renderChecks(snapshot) {
  const body = $("#checks-body");
  body.innerHTML = snapshot.checks.map((check) =>
    '<tr><th scope="row">' + esc(check.label) + "</th>" +
    cell(check.owner_group_label) + "<td>" + stateBadge(check.state) + "</td>" +
    cell(check.detail) + cell(check.fallback_state === "CURRENT"
      ? "Tested: " + check.fallback.instruction_ref
      : check.fallback_state.toLowerCase()) + "</tr>").join("");
  const reliance = snapshot.reliance;
  const blocked = reliance.blocked_by.map((item) => item.label).join(", ");
  $("#reliance-state").innerHTML = blocked
    ? stateBadge("UNAVAILABLE") + " new reliance is blocked by " + esc(blocked) + "."
    : stateBadge("OK") + " every reliance-bearing check answered; new reliance may proceed.";
  $("#reliance-summary").textContent = reliance.message;
  const q = snapshot.signals.queue;
  $("#queue-oldest").textContent = q.oldest_seconds + "s (threshold " +
    q.threshold_seconds + "s)";
  $("#queue-breaches").textContent = q.breaches
    ? q.breaches + " queue(s) past the threshold" : "none";
  const a = snapshot.signals.archive;
  $("#archive-witnessed").textContent = a.witnessed_head;
  $("#archive-local").textContent = a.local_head;
  $("#archive-missing").textContent = a.missing_sequences
    ? a.missing_sequences + " committed record(s) missing — " + a.detail
    : "none — " + a.detail;
  const g = snapshot.signals.grants;
  $("#grants-expired").textContent = g.expired;
  $("#grants-grace").textContent = g.expired_past_grace;
  $("#grants-invitations").textContent = g.expired_invitations;
  const d = snapshot.signals.deliveries;
  $("#deliveries-failed").textContent = d.failed_notices;
  $("#deliveries-attempts").textContent = d.failed_attempts;
  $("#deliveries-overdue").textContent = d.overdue_acknowledgements +
    " (after " + d.ack_overdue_minutes + " minutes)";
  const people = snapshot.contacts.people || [];
  const rows = people.map((person) =>
    '<tr><th scope="row">' + esc(person.group_label) + "</th>" +
    cell(person.display_name) + cell(person.channel) +
    cell(person.contact_ref) +
    cell(person.staffed_window + (person.staffed_now
      ? " (staffed now)" : " (outside the window)")) +
    "<td>" + stateBadge(person.attested ? "OK" : "DEGRADED") + "</td></tr>");
  const coveredGroups = new Set(people.filter((person) => person.staffed_now)
    .map((person) => person.group_key));
  snapshot.contacts.groups.forEach((group) => {
    if (coveredGroups.has(group.group_key)) return;
    rows.push('<tr><th scope="row">' + esc(group.group_label) + "</th>" +
      cell(group.active ? "Registered but outside the staffed window"
                        : "No contact registered") +
      cell("—") + cell("—") + cell("—") +
      "<td>" + stateBadge("UNAVAILABLE") + "</td></tr>");
  });
  $("#roster-body").innerHTML = rows.join("");
  $("#fallbacks-body").innerHTML = snapshot.fallbacks.map((fallback) =>
    '<tr><th scope="row">' + esc(fallback.dependency_key) + "</th>" +
    cell(fallback.instruction || "No instruction declared") +
    cell(fallback.instruction_ref || "—") +
    cell(fallback.tested_at || "never tested") +
    "<td>" + stateBadge(fallback.state === "CURRENT" ? "OK" : "DEGRADED") +
    "</td></tr>").join("");
  $("#incidents-list").innerHTML = snapshot.incidents.length
    ? snapshot.incidents.map((incident) =>
        "<li>" + stateBadge(incident.severity === 0 ? "UNAVAILABLE" : "DEGRADED") +
        " " + esc(incident.incident_id) + " — " + esc(incident.dependency_key) +
        ": " + esc(incident.summary) + " (" + esc(incident.alert_state) + ", " +
        incident.acknowledged_alerts + " of " + incident.required_alerts +
        " required alerts acknowledged)</li>").join("")
    : "<li>No open incident.</li>";
  const alerts = snapshot.incidents.flatMap((incident) => incident.alerts);
  $("#alerts-list").innerHTML = alerts.length
    ? alerts.map((alert) => "<li>" + esc(alert.alert_id) + " — " +
        esc(alert.group_label) + " via " + esc(alert.channel) + " " +
        esc(alert.contact_ref) + " (" + esc(alert.status) + ")</li>").join("")
    : "<li>No outstanding alert.</li>";
}

async function loadOperations() {
  if (!token) return;
  const snapshot = await api("/v1/operations/checks");
  renderChecks(snapshot);
  announce(snapshot.summary, {word: snapshot.reliance.blocked ? "BLOCKED" : "OPERATIONS",
                              kind: snapshot.reliance.blocked ? "held" : "ok"});
  return snapshot;
}

async function loadRegistry() {
  const data = await api("/v1/operations/dependencies");
  registry = data.checks;
  $("#dependency").innerHTML = '<option value="">Choose a dependency</option>' +
    registry.map((check) => '<option value="' + esc(check.key) + '">' +
      esc(check.label) + " — " + esc(check.owner_group_label) + "</option>").join("");
  refreshInterruptReview();
}

function chosenCheck() {
  return registry.find((check) => check.key === $("#dependency").value) || null;
}

function refreshInterruptReview() {
  const check = chosenCheck();
  $("#review-dependency").textContent = check ? check.label : "Not chosen yet";
  const severity = document.querySelector('input[name="severity"]:checked');
  $("#review-severity").textContent = severity ? "S" + severity.value : "S1";
  $("#review-groups").textContent = check
    ? check.owner_group_label + ", escalating to " + check.escalation_group_label
    : "Not loaded yet";
  $("#review-fallback").textContent = check ? check.fallback_ref : "Not loaded yet";
  $("#interrupt-submit").disabled = !$("#interrupt-confirm").checked;
}

["#dependency", "#fallback-note"].forEach((selector) => {
  const field = $(selector);
  if (field) field.addEventListener("input", refreshInterruptReview);
});
document.querySelectorAll('input[name="severity"]').forEach((field) =>
  field.addEventListener("change", refreshInterruptReview));
$("#interrupt-confirm").addEventListener("change", refreshInterruptReview);
$("#interrupt-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearErrors();
  try {
    if (!token) throw new Error("Start a demo session first.");
    if (!$("#interrupt-confirm").checked) throw new Error("Confirm the review first.");
    const severity = document.querySelector('input[name="severity"]:checked').value;
    const result = await api("/v1/operations/dependencies/" +
      encodeURIComponent($("#dependency").value) + "/interrupt", {method: "POST",
      body: JSON.stringify({
        severity: Number(severity),
        summary: $("#interrupt-summary").value,
        fallback_note: $("#fallback-note").value,
      })});
    const incident = result.incident;
    const recipients = incident.alerts.length
      ? incident.alerts.map((alert) => alert.group_label + " via " + alert.channel +
        " " + alert.contact_ref).join("; ")
      : "no staffed contact — the incident is recorded as unalerted";
    announce("INTERRUPTED " + incident.dependency_key + " at severity " +
             incident.severity + ". Alerts: " + recipients + ". New reliance " +
             (result.reliance.blocked ? "is blocked." : "may proceed."),
             {word: result.reliance.blocked ? "BLOCKED" : "INTERRUPTED",
              kind: result.reliance.blocked ? "held" : "review"});
    $("#interrupt-confirm").checked = false;
    $("#interrupt-submit").disabled = true;
    await loadOperations();
  } catch (error) { fail(error); }
});

document.addEventListener("session-started", () => {
  loadRegistry().catch(fail);
  loadOperations().catch(fail);
});
"""
    return page(title="Operations",
                description="Dependency health, queue age, archive gaps, expired "
                            "grants, delivery failures, the staffed roster and the tested fallbacks.",
                current="/app/operations", body=body, script=script)



def render_field_page() -> str:
    body = """
<section aria-labelledby="field-h">
  <h2 id="field-h">Receipt for the field</h2>
  <p id="field-help" class="hint">A receipt is what a phone shows at the gate:
  the case, the quantity, the status on record and who to call. It never
  carries a permission of its own, and with no connection it drops every
  indicator of current permission while keeping the duty contact.</p>
  <form id="field-form" aria-describedby="field-help">
    <label for="field-case">Case identifier
      <span class="hint" id="field-case-help">The case whose receipt you need,
      for example the identifier on the return screen.</span>
    </label>
    <input id="field-case" name="case" required aria-required="true"
           aria-describedby="field-case-help">

    <label for="field-locale">Language
      <span class="hint" id="field-locale-help">Every word on the receipt is
      written in the chosen language; nothing falls back to English silently.</span>
    </label>
    <select id="field-locale" name="locale" aria-describedby="field-locale-help">
      <option value="en-IN">English (India)</option>
      <option value="mr-IN">मराठी (Marathi)</option>
    </select>

    <fieldset>
      <legend>Connection</legend>
      <label for="field-offline"><input type="checkbox" id="field-offline"
        name="offline" aria-describedby="field-offline-help"> This device has no
        connection</label>
      <p class="hint" id="field-offline-help">With no connection the receipt is
      rendered from what the device already had: the status, the quantity, the
      duty contact and the official channels — and no current permission.</p>
    </fieldset>

    <div class="row">
      <button id="field-load" type="submit">Show the receipt</button>
    </div>
  </form>

  <p id="status" class="status-region" role="status" aria-live="polite">No
  receipt has been loaded yet.</p>

  <section id="receipt" aria-labelledby="receipt-h" hidden>
    <h2 id="receipt-h">Receipt</h2>
    <p class="hint" id="receipt-disclaimer-hint">This receipt records evidence.
    It does not grant permission to discharge water.</p>
    <dl class="summary" id="receipt-summary" aria-describedby="receipt-disclaimer-hint">
      <dt>Case</dt><dd id="receipt-case">—</dd>
      <dt>Revision</dt><dd id="receipt-revision">—</dd>
      <dt>Quantity</dt><dd id="receipt-quantity">—</dd>
      <dt>Status on record</dt><dd id="receipt-leading">—</dd>
      <dt>Basis on file</dt><dd id="receipt-basis">—</dd>
      <dt>Connection</dt><dd id="receipt-connection">—</dd>
    </dl>

    <h3 id="permission-h">Current permission</h3>
    <ul id="receipt-permission" aria-describedby="permission-h">
      <li>Nothing is shown until a receipt is loaded.</li>
    </ul>

    <h3 id="contact-h">Duty contact</h3>
    <ul id="receipt-contact" aria-describedby="contact-h">
      <li>No contact is loaded yet.</li>
    </ul>

    <table id="receipt-channels">
      <caption>Official channels for this site</caption>
      <thead><tr><th scope="col">Purpose</th><th scope="col">Channel</th>
        <th scope="col">Reference</th><th scope="col">Version and date</th></tr></thead>
      <tbody><tr><td>—</td><td>—</td><td>Nothing is loaded yet.</td><td>—</td></tr></tbody>
    </table>
  </section>
</section>
"""
    script = """
function fill(selector, value) {
  const node = $(selector);
  if (node) { node.textContent = value === null || value === undefined || value === ""
    ? "Not recorded" : String(value); }
}

async function loadReceipt(event) {
  event.preventDefault();
  const caseId = $("#field-case").value.trim();
  if (!caseId) {
    fail({code: "CASE_REQUIRED", message: "Enter the case identifier first.",
          nextActions: []});
    return;
  }
  const locale = $("#field-locale").value;
  const offline = $("#field-offline").checked;
  try {
    const data = await api("/v1/field/receipts/" + encodeURIComponent(caseId) +
      "?locale=" + encodeURIComponent(locale) +
      "&online=" + (offline ? "false" : "true"));
    $("#receipt").hidden = false;
    fill("#receipt-case", data.batch_id);
    fill("#receipt-revision", data.revision_no);
    fill("#receipt-quantity", data.quantity_litres ? data.quantity_litres + " L" : "");
    // A21: offline, the status is a record and the screen must say so — the
    // value alone would read as permission to discharge.
    fill("#receipt-leading", data.status_state === "RECORDED_ONLY"
      ? data.strings.recorded_only_label + ": " + data.status : data.status);
    fill("#receipt-basis", data.basis_label);
    fill("#receipt-connection", data.stale ? data.strings.offline_notice
                                           : "Connected");
    $("#receipt-h").textContent = data.strings.receipt_title;
    const permission = $("#receipt-permission");
    permission.innerHTML = "";
    if (data.permission_indicators.length) {
      for (const item of data.permission_indicators) {
        const li = document.createElement("li");
        li.className = "status status--ok";
        li.innerHTML = '<span aria-hidden="true">●</span> ' +
          esc(item.label + ": " + item.basis);
        permission.appendChild(li);
      }
    } else {
      const li = document.createElement("li");
      li.className = "status status--review";
      li.innerHTML = '<span aria-hidden="true">▲</span> ' +
        esc(data.permission_withheld || "No current permission is shown.");
      permission.appendChild(li);
    }
    const contact = $("#receipt-contact");
    contact.innerHTML = "";
    const li = document.createElement("li");
    if (data.duty_contact.available) {
      li.textContent = data.strings.duty_contact_label + ": " +
        data.duty_contact.group_label + " — " + data.duty_contact.channel +
        " " + data.duty_contact.contact_ref;
    } else if (data.duty_contact.next) {
      // Nobody is staffed, but the user can still find someone: name the
      // window rather than leaving the line empty.
      li.textContent = data.strings.next_window_label + ": " +
        data.duty_contact.next.opens_at_local + " — " +
        data.duty_contact.next.contact.group_label + " " +
        data.duty_contact.next.contact.channel + " " +
        data.duty_contact.next.contact.contact_ref;
    } else {
      li.textContent = data.strings.no_duty_contact;
    }
    contact.appendChild(li);
    const rows = data.official_channels.map((row) =>
      '<tr><th scope="row">' + esc(row.purpose) + "</th><td>" +
      esc(row.channel) + "</td><td>" + esc(row.reference) + "</td><td>" +
      esc(row.version_label + " · " + row.checked_at) +
      (row.stale ? " (" + esc(data.strings.channel_checked_label) +
        " — stale)" : "") + "</td></tr>");
    $("#receipt-channels tbody").innerHTML = rows.length ? rows.join("") :
      '<tr><td>—</td><td>—</td><td>No channel is declared.</td><td>—</td></tr>';
    announce((offline ? "OFFLINE " : "RECEIPT ") + data.strings.receipt_title +
      " for case " + data.batch_id + ". " +
      (data.permission_indicators.length
        ? "A current permission is shown."
        : "No current permission is shown."));
  } catch (error) {
    fail({code: error.code || "RECEIPT_FAILED",
          message: error.message || "The receipt could not be loaded.",
          nextActions: error.nextActions || []});
  }
}

const form = $("#field-form");
if (form) { form.addEventListener("submit", loadReceipt); }
"""
    return page(
        title="Field receipt",
        description="The receipt a phone shows, in the reader's language, with "
                    "or without a connection.",
        current="/app/field", body=body, script=script)


def render_pilot_page(state: dict | None = None) -> str:
    """§31's register as a page: who signs off, and what remains open.

    The page renders the baseline itself — the six owners, the artefacts each needs,
    the default that holds until they sign, and the ADR log with its reopen
    triggers — from `pilot_signoff`'s own data, so the page cannot drift from the
    register the API serves.  The *live* state (evidence, decisions, approvals) is
    deliberately not read here: the UI exposes no data of its own, and the page is
    served without a session.  Pass a `pilot_state(...)` result to render the live
    register, which is what the tests audit alongside the baseline render.
    """
    from . import pilot_signoff as signoff

    rows = []
    for area in signoff.AREAS:
        state_word = ""
        if state:
            live = {row["area"]: row for row in state["areas"]}[area["key"]]
            state_word = (f'<br><span class="status status--{esc(_pilot_tone(live))}">'
                          f"<span aria-hidden=\"true\">■</span> "
                          f"{esc(live['state'].replace('_', ' '))}</span>")
        rows.append(
            "<tr>"
            f'<th scope="row">{esc(area["owner"])}{state_word}</th>'
            f"<td>{esc(', '.join(area['artefacts']))}</td>"
            f"<td>{esc(area['default'])}</td>"
            f"<td>{esc(', '.join(area['capabilities']))}</td>"
            "</tr>")
    baseline = state["baseline"] if state else None
    version = (f'version {baseline["version_no"]}: {baseline["reason"]}'
               if baseline else "version 0: the PRD as issued")
    gate = state["current_decision_display"] if state else None
    gate_note = ""
    if gate and not gate["authorised"]:
        gate_note = (
            f'<p>{esc(gate["default"])} The live state below is a historical '
            f'replay until the owner signs over present evidence.</p>')
    adr_rows = "".join(
        "<tr>"
        f'<th scope="row">{esc(row["adr"])}</th>'
        f"<td>{esc(row['title'])}</td>"
        f"<td>{esc(row['default'])}</td>"
        f"<td>{esc(row['reopen_when'])}</td>"
        "</tr>" for row in signoff.decision_log())
    live_section = ""
    if state:
        live_section = (
            '<section aria-labelledby="live-h">'
            '<h2 id="live-h">This baseline as it stands</h2>'
            f'<p>State: <strong>{esc(state["state"].replace("_", " "))}</strong>. '
            f'Approved: <strong>{"yes" if state["approved"] else "no"}</strong>. '
            f'Participation: <strong>{esc(state["participation"]["mode"])}</strong>. '
            f'Open blocking areas: {esc(", ".join(state["open_areas"]) or "none")}.</p>'
            + gate_note +
            "</section>")
    body = f"""
<section aria-labelledby="owners-h">
  <h2 id="owners-h">Who signs off</h2>
  <p class="muted" id="owners-help">Each owner signs their own row over evidence
  that is present. Until they do, the default beside their name is the answer,
  not a promise about what the product will do next.</p>
  <table aria-describedby="owners-help">
    <caption>The six decision owners, the artefacts they need and the default
    that holds while they are unsigned</caption>
    <thead><tr><th scope="col">Owner</th>
      <th scope="col">Artefacts required before use</th>
      <th scope="col">Default while unsigned</th>
      <th scope="col">Withholds</th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table>
</section>

<section aria-labelledby="baseline-h">
  <h2 id="baseline-h">The baseline</h2>
  <p>{esc(version)}. A baseline update — a role, reporting route, policy, retention
  obligation or external dependency that changed — puts the affected owners back
  to sign-off and the affected acceptance tests back on the run list.</p>
</section>
{live_section}
<section aria-labelledby="adr-h">
  <h2 id="adr-h">The initial decision log</h2>
  <p class="muted">Every decision the baseline is built on is provisional; the
  sentence beside it is what reopens it.</p>
  <table>
    <caption>ADR-01 to ADR-06, with the default and what reopens each</caption>
    <thead><tr><th scope="col">Decision</th><th scope="col">Subject</th>
      <th scope="col">Default</th><th scope="col">Reopens when</th></tr></thead>
    <tbody>{adr_rows}</tbody>
  </table>
</section>

<section aria-labelledby="where-h">
  <h2 id="where-h">Where the live register lives</h2>
  <p>This page renders the baseline. The evidence, the decisions, the approvals
  and the participation mode are served by the API at
  <code>GET /v1/projects/{{project_id}}/pilot</code>, which needs a session, and
  by <code>python3 -m app.pilot_signoff report</code>. Nothing on this page
  approves a pilot: an approval is a recorded decision, taken after every owner
  has signed over evidence that is present. {esc(signoff.RULE)}</p>
</section>

<section aria-labelledby="lookup-h">
  <h2 id="lookup-h">Open a project's live register</h2>
  <p class="muted" id="lookup-help">This page renders the baseline. With a demo
  session and a project identifier, the same register is read from the API —
  the six rows as they stand, with any defaults still in force.</p>
  <form id="lookup-form" aria-describedby="lookup-help">
    <label for="project-id">Project identifier</label>
    <input id="project-id" name="project_id" type="text" autocomplete="off"
           spellcheck="false" placeholder="PRJ-…">
    <div class="row">
      <button id="lookup" type="submit">Read the live register</button>
    </div>
  </form>
  <div id="pilot-summary" class="status-region" role="status" aria-live="polite">
    Not read yet. Sign in above, then name a project.
  </div>
</section>
"""
    initial = ("The register is read-only on this page; nothing is approved by "
               "opening it.")
    return page(title="Pilot register",
                description=("PRD §31: the six decision owners, their defaults, "
                             "and what remains open."),
                current="/app/pilot", body=body + _session_panel()
                + _status_region(initial), script=_PILOT_SCRIPT)


def _pilot_tone(row: dict) -> str:
    if row["state"] == "AUTHORISED":
        return "ok"
    if row["state"] in ("RE_SIGNATURE_REQUIRED", "DECISION_LIVE_EVIDENCE_MISSING"):
        return "review"
    return "held"


PAGES = {
    "/app": render_index,
    "/app/return": render_return_page,
    "/app/stop-report": render_stop_report_page,
    "/app/export": render_export_page,
    "/app/signing-review": render_signing_review_page,
    "/app/operations": render_operations_page,
    "/app/field": render_field_page,
    "/app/pilot": render_pilot_page,
}
