// Visual-first run overview. All run-derived text goes through textContent; nothing is stored in the browser.
const key = new URLSearchParams(location.search).get("k") ?? "";
const root = document.getElementById("root");
const runInput = document.getElementById("run");
const picker = document.getElementById("picker");
const STAGES = ["not_started", "reported", "converted", "packaged"];
const filters = { q: "", stage: "", kind: "" };
let current = null;
let selected = null;
let showProblems = false;

function h(tag, props = {}, ...kids) {
    const el = document.createElement(tag);
    for (const [name, value] of Object.entries(props)) {
        if (name === "class") el.className = value;
        else if (name.startsWith("on")) el.addEventListener(name.slice(2), value);
        else if (name.startsWith("aria-") || name === "role") el.setAttribute(name, value);
        else el[name] = value;
    }
    el.append(...kids.flat().filter((kid) => kid !== null && kid !== undefined && kid !== false));
    return el;
}
const show = (v) => (v === null || v === undefined || v === "" ? "not provided" : String(v));
const label = (s) => String(s ?? "unknown").replaceAll("_", " ");
const tail = (p) => String(p ?? "").split(/[\\/]/).filter(Boolean).pop() ?? "";
const chip = (text, cls = "") => h("span", { class: `chip ${cls}` }, text);
const banner = (cls, strong, text) => h("div", { class: `banner ${cls}`, role: "status" }, h("strong", {}, strong), text ? ` ${text}` : "");

async function api(path, body) {
    const res = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        headers: { "x-panel-key": key, "content-type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`The panel service refused the request (${res.status}).`);
    return res.json();
}

function scopeText(env) {
    const sd = env.scope_denominator;
    if (!sd) return "Scope: unknown";
    const total = sd.status === "established" && sd.counts && [sd.counts.workbooks, sd.counts.required_datasources].every(Number.isFinite) ? sd.counts.workbooks + sd.counts.required_datasources : null;
    return `Scope: ${label(sd.status)}${total === null ? "" : ` · ${total}`}`;
}

function statusStrip(snap) {
    const env = snap.envelope;
    return h("div", { class: "strip" },
        chip(`Recorded: ${label(env.run_recorded_status)}`),
        chip(scopeText(env)),
        chip(`Certification: ${show(env.current_certification)}`),
        h("span", { class: "muted", title: "Inventory of recorded files only; not validation, readiness, liveness or deployment." }, "inventory only ⓘ"));
}

function problemList(env) {
    const failed = env.recorded_failures ?? (env.recorded_phases ?? []).filter((p) => p.failed);
    const findings = env.findings ?? [];
    return { failed, findings, count: failed.length + findings.length };
}

function stageBar(units) {
    const counts = {};
    for (const u of units) counts[u.stage ?? "unknown"] = (counts[u.stage ?? "unknown"] ?? 0) + 1;
    const names = [...STAGES.filter((s) => counts[s]), ...Object.keys(counts).filter((s) => !STAGES.includes(s))];
    const btn = (stage, text, n, cls) => h("button", { type: "button", class: `seg ${cls}`, "aria-pressed": String(filters.stage === stage), title: `Filter: ${text}`, onclick: () => { filters.stage = filters.stage === stage ? "" : stage; selected = null; render(); } }, h("span", { class: "n" }, String(n)), h("span", {}, text));
    return h("div", { class: "stagebar", role: "group", "aria-label": "Units by recorded stage" }, names.map((s) => btn(s, label(s), counts[s], `s-${STAGES.indexOf(s) < 0 ? "x" : STAGES.indexOf(s)}`)));
}

function nextAction(env) {
    const na = env.next_action;
    if (!na?.headline) return null;
    return h("div", { class: "next" }, h("span", { class: "tag" }, "Next"), h("span", {}, na.headline), na.gate ? chip(`gate: ${na.gate}`) : null);
}

function problemsPanel(env, p) {
    if (!showProblems) return null;
    return h("div", { class: "panel" }, h("ul", { class: "plain" },
        p.failed.map((f) => h("li", {}, `⚠ Failed phase: ${label(f.phase)}`)),
        p.findings.map((f) => h("li", {}, `⚠ ${label(f.code)}: ${show(f.reason)}`, f.unit ? h("span", { class: "muted" }, ` (name “${f.unit}”, may match several kinds)`) : null))));
}

function stepper(stage) {
    const at = STAGES.indexOf(stage);
    return h("ol", { class: "steps", "aria-label": `Recorded stage: ${label(stage)}` }, STAGES.map((s, i) => h("li", { class: i < at ? "done" : i === at ? "now" : "" }, `${i < at ? "✓ " : i === at ? "● " : "○ "}${label(s)}`)));
}

function detail(env, u) {
    const pkg = u.package;
    const related = (env.findings ?? []).filter((f) => f.unit === u.unit || f.unit === u.name);
    const facts = [["Kind", label(u.kind)], ["Scope", label(u.scope)], ["Working copy", show(u.generated_working_copy)], ["Handover", show(u.handover)], ["Package", pkg ? "associated (inventory only)" : "none recorded"]];
    if (pkg) facts.push(["Integrity", label(pkg.integrity_status)], ["Binding", label(pkg.binding_state)], ["Reference", label(pkg.reference?.status)]);
    const na = env.next_action;
    const nextForUnit = na?.headline && (na.affected_units ?? []).some((a) => a === u.unit || a === u.name);
    return h("aside", { class: "drawer", "aria-label": "Unit details" },
        h("button", { type: "button", class: "back", onclick: () => { selected = null; render(); } }, "← Back to units"),
        h("h2", {}, show(u.name ?? u.unit)),
        stepper(u.stage),
        nextForUnit ? h("div", { class: "next" }, h("span", { class: "tag" }, "Next"), na.headline) : null,
        related.length ? h("ul", { class: "plain warnlist" }, related.map((f) => h("li", {}, `⚠ ${label(f.code)}: ${show(f.reason)}`))) : null,
        h("dl", {}, facts.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
        h("details", {}, h("summary", {}, "Evidence & sources"),
            h("ul", { class: "plain" }, (u.occurrences ?? []).map((o) => h("li", {}, `${show(o.source)}: ${label(o.status)}`)),
                (pkg?.stored_readiness ?? []).map((r) => h("li", {}, `readiness (stored): ${typeof r === "string" ? r : JSON.stringify(r)}`)),
                pkg ? h("li", {}, h("code", {}, show(pkg.relative_path))) : null)));
}

function unitList(env, units) {
    const kinds = [...new Set(units.map((u) => u.kind ?? "unknown"))].sort();
    const rows = units.filter((u) => (!filters.stage || (u.stage ?? "unknown") === filters.stage) && (!filters.kind || (u.kind ?? "unknown") === filters.kind));
    const kindBtn = (k) => h("button", { type: "button", class: "chip btn", "aria-pressed": String(filters.kind === k), onclick: () => { filters.kind = filters.kind === k ? "" : k; selected = null; render(); } }, label(k));
    const search = h("input", { type: "search", "aria-label": "Search units", placeholder: "Search units", value: filters.q });
    search.addEventListener("input", () => { filters.q = search.value; redraw(); });
    const list = h("ul", { class: "units" });
    const count = h("p", { class: "muted" });
    const redraw = () => {
        const qq = filters.q.toLowerCase();
        const shown = rows.filter((u) => !qq || `${u.name} ${u.unit} ${u.id}`.toLowerCase().includes(qq));
        count.textContent = env.inventory_scope === "unestablished"
            ? `${shown.length} of ${units.length} observed units · inventory total unknown`
            : `${shown.length} of ${units.length} units`;
        list.replaceChildren(...shown.map((u) => h("li", {}, h("button", { type: "button", class: "unit", "aria-pressed": String(selected === u), onclick: () => { selected = u; render(); } },
            h("span", { class: "name" }, show(u.name ?? u.unit)), chip(label(u.kind)), chip(label(u.stage), `st-${STAGES.indexOf(u.stage)}`), u.package ? chip("package") : null))));
        if (!shown.length) list.append(h("li", { class: "muted" }, "No units match these filters."));
    };
    filters.q = filters.q;
    redraw();
    return h("section", { class: "units-pane" }, h("div", { class: "row" }, search), h("div", { class: "chips" }, kinds.length > 1 ? kinds.map(kindBtn) : null), count, list);
}

function render() {
    const view = current;
    document.getElementById("refresh").disabled = !view?.run;
    picker.open = !view?.run;
    document.getElementById("runname").textContent = view?.run ? tail(view.run) : "No run selected";
    document.getElementById("when").textContent = view?.snapshot?.observedAt ? `Observed ${new Date(view.snapshot.observedAt).toLocaleTimeString()}` : "";
    if (!view?.run) return root.replaceChildren(...[view?.notice ? banner("warn", view.notice) : null, banner("", "Pick one run folder.", "Nothing is discovered automatically.")].filter(Boolean));
    const snap = view.snapshot;
    if (!snap) return root.replaceChildren(banner("", view.busy ? "Reading run…" : "Not read yet."));
    if (snap.state === "error") return root.replaceChildren(banner("warn", "Could not read this run.", snap.error));
    const env = snap.envelope;
    const out = [];
    if (view.notice) out.push(banner("warn", view.notice));
    if (snap.state === "partial") out.push(banner("warn", `⚠ Partial (exit ${snap.exitCode}).`, "Showing only what run_status could record."));
    out.push(statusStrip(snap));
    if (snap.mode === "assessment") {
        out.push(h("section", {}, h("h2", {}, "Assessment evidence"), h("ul", { class: "plain" }, Object.entries(env.assessment ?? {}).map(([k, v]) => h("li", {}, `${label(k)}: ${typeof v === "string" ? label(v) : JSON.stringify(v)}`)))));
    } else if (snap.mode === "refused") {
        out.push(banner("warn", "No units available.", "run_status refused or could not assess this path."));
    } else if (!snap.counts.total) {
        out.push(env.inventory_scope === "unestablished"
            ? banner("warn", "No units observed.", "Inventory scope could not be established (unknown, not empty).")
            : banner("", "Inventory is empty.", "No units recorded (this is not the same as unknown)."));
    } else {
        out.push(stageBar(env.units));
    }
    const p = problemList(env);
    out.push(h("button", { type: "button", class: `chip btn problems ${p.count ? "has" : ""}`, "aria-expanded": String(showProblems), onclick: () => { showProblems = !showProblems; render(); } }, p.count ? `⚠ ${p.count} recorded problem${p.count > 1 ? "s" : ""}` : "No recorded problems (not proof of health)"));
    out.push(problemsPanel(env, p), nextAction(env));
    if (snap.mode === "migration" && snap.counts.total) {
        const body = h("div", { class: `split ${selected ? "has-detail" : ""}` }, unitList(env, env.units), selected ? detail(env, selected) : null);
        out.push(body);
    }
    root.replaceChildren(...out.filter(Boolean));
}

let seq = 0;
async function run(call) {
    const mine = ++seq;
    try {
        const prevRun = current?.run;
        const next = await call();
        if (mine !== seq) return;
        current = next;
        const id = (u) => (u.kind && u.unit ? `${u.kind}|${u.unit}` : null);
        const same = current.run === prevRun && selected && id(selected) ? (current.snapshot?.envelope?.units ?? []).filter((u) => id(u) === id(selected)) : [];
        selected = same.length === 1 ? same[0] : null;
    } catch (err) {
        if (mine !== seq) return;
        selected = null;
        let server = null;
        try {
            server = await api("/api/state");
        } catch {
            /* keep the error view below */
        }
        if (mine !== seq) return;
        current = server ? { ...server, notice: `Could not switch run: ${err.message}` } : { run: null, snapshot: { state: "error", error: err.message } };
    }
    if (current.run && document.activeElement !== runInput) runInput.value = current.run;
    render();
}

document.getElementById("select").addEventListener("submit", (e) => {
    e.preventDefault();
    filters.q = filters.stage = filters.kind = "";
    selected = null;
    current = { run: runInput.value, busy: true, snapshot: null };
    render();
    run(() => api("/api/select", { run: runInput.value }));
});
document.getElementById("refresh").addEventListener("click", () => run(() => api("/api/refresh", {})));
run(() => api("/api/state"));
