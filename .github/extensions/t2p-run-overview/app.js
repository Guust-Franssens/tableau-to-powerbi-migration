// Visual-first run overview. All run-derived text goes through textContent; nothing is stored in the browser.
import { recordedCost, selectBooks } from "./workspace.mjs";

const key = new URLSearchParams(location.search).get("k") ?? "";
const root = document.getElementById("root");
const runInput = document.getElementById("run");
const picker = document.getElementById("picker");
const STAGES = ["not_started", "reported", "converted", "packaged"];
const filters = { q: "", stage: "", kind: "" };
const emptyPlan = { q: "", project: "", source: "", min: "", max: "", tier: "", coverage: "" };
const planFilters = { ...emptyPlan };
let cost = null;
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
    const a = env.assessment;
    return h("details", { class: "context" }, h("summary", {}, "Run details"),
        h("p", {}, show(env.selected_run)), h("p", {}, `Observed ${new Date(snap.observedAt).toLocaleString()}`),
        a ? `Assessment: ${label(a.assessment)} · ${env.planning?.assessed_at ?? "date unknown"} · Admin Insights: ${label(a.admin_insights)} · HTML: ${label(a.report)}` :
            `Recorded: ${label(env.run_recorded_status)} · ${scopeText(env)} · Certification: ${show(env.current_certification)}`,
        h("p", {}, "Recorded inventory only. This does not establish readiness or live session status."),
        env.next_action ? h("p", {}, `${env.next_action.headline} · ${label(env.next_action.gate)} · ${show(env.next_action.owner)}`) : null);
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
    if (na.gate === "scope_choice") return null;
    const headline = na.gate === "data_binding" ? "Bind the retained package to its data folder" : na.headline;
    return h("div", { class: "next" }, h("span", { class: "tag" }, "Next step"), h("strong", {}, headline),
        headline !== na.headline ? h("details", {}, h("summary", {}, "Instructions"), h("code", {}, na.headline)) : null,
        na.affected_units?.length ? h("details", {}, h("summary", {}, `Affected units (${na.affected_units.length})`),
            na.affected_units.join(", ")) : null);
}

function assessmentView(env) {
    const plan = env.planning;
    if (!plan) return banner("warn", "Assessment inventory unavailable.", label(env.assessment.assessment_reason));
    const books = plan.workbooks;
    const incomplete = env.assessment.assessment === "degraded_primary";
    const sources = plan.datasources.filter(s => s.consumers.length).sort((a, b) => b.consumers.length - a.consumers.length);
    const projects = new Map(books.filter(b => b.project_luid).map(b => [b.project_luid, b.project]));
    const tiers = new Map();
    for (const b of books) if (b.tier) tiers.set(b.tier, (tiers.get(b.tier) ?? 0) + 1);
    const controls = h("div", { class: "filters" });
    const list = h("div", { class: "books" });
    const count = h("span", { class: "muted" });
    const filtersLabel = h("button", { type: "button", class: "advanced", "aria-expanded": "false",
        "aria-controls": "planning-options", onclick: () => {
            options.hidden = !options.hidden;
            filtersLabel.setAttribute("aria-expanded", String(!options.hidden));
        } });
    const reset = h("button", { type: "button", class: "clear", onclick: () => {
        Object.assign(planFilters, emptyPlan);
        render();
    } }, "Reset");
    const buttons = [];
    const maxViews = books.reduce((max, b) => Math.max(max, b.views_lifetime), 1);
    const providers = new Map();
    for (const s of sources) for (const id of s.consumers) {
        if (!providers.has(id)) providers.set(id, []);
        providers.get(id).push(s.name);
    }
    function bookRow(b) {
        const complexity = b.complexity == null ? "Unknown" : show(b.complexity);
        const uncertain = plan.tiers_provisional || plan.sparse;
        return h("details", { class: "book" },
            h("summary", {}, h("span", { class: "book-name" }, show(b.name), h("small", {}, b.project || "Project unknown")),
                h("span", { class: "volume" }, h("span", {class: "track", "aria-hidden": "true"},
                    h("span", {style: `width:${100 * b.views_lifetime / maxViews}%`})),
                    `${b.views_lifetime.toLocaleString()}`, h("span", {class: "compact"}, " views")),
                h("span", {class: "score"}, complexity, b.complexity_understated ? h("span", {class: "flag", title: "May be understated"}, " *") : null),
                h("span", {class: "tier"}, h("span", {class: "compact"}, "Tier: "), label(b.tier), uncertain ? " (unproven)" : "")),
            h("p", {}, uncertain ? "Incomplete signals. Do not rely on the proposed tier." : b.tier_reason),
            b.complexity_understated ? banner("warn", "Complexity may be understated.", "Check published sources.") : null,
            h("dl", {}, [
                ["Workbook ID", b.luid], ["Sources", providers.get(b.luid)?.join(", ") || "No confirmed links"],
                ["Complexity", complexity],
                ["Cumulative usage", `${(100 * b.cumulative_share).toFixed(1)}% at rank ${b.rank}`],
                ["Sheets / dashboards", `${show(b.sheets)} / ${show(b.dashboards)}`],
                ["Calculations", `${show(b.calcs)} total · ${show(b.lods)} LOD · ${show(b.table_calcs)} table`],
                ["Other signals", plan.degraded ? "Incomplete listings" : `${show(b.subscriptions)} subscriptions · ${show(b.alerts)} alerts · ${show(b.custom_views)} custom views`],
            ].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
    }
    function redraw() {
        for (const [button, field, value] of buttons) {
            const active = planFilters[field] === value;
            button.setAttribute("aria-pressed", String(active));
            if (field === "coverage") button.textContent = active ? "Clear focus" : `Focus on top ${plan.coverage[value]}`;
        }
        const { min, max } = planFilters;
        const advanced = ["tier", "source", "project", "min", "max"].filter(k => planFilters[k] !== "").length;
        filtersLabel.textContent = advanced ? `Filters (${advanced})` : "Filters";
        reset.hidden = !Object.values(planFilters).some(Boolean);
        const invalid = (min !== "" && max !== "" && Number(min) > Number(max)) || controls.querySelector(":invalid");
        const shown = invalid ? [] : selectBooks(plan, planFilters);
        count.textContent = invalid ? "Invalid range" : `${shown.length} of ${books.length}`;
        list.replaceChildren(...shown.map(bookRow));
        if (!shown.length) list.append(h("p", { class: "empty" }, invalid ? "Check the minimum and maximum complexity." : "No matching workbooks. Reset the filters to see all."));
    }
    function toggle(field, value, text) {
        const button = h("button", { type: "button", class: field === "coverage" ? "focus" : "slice", onclick: () => {
            planFilters[field] = planFilters[field] === value ? "" : value;
            redraw();
        } }, text);
        buttons.push([button, field, value]);
        return button;
    }
    function control(field, title, options) {
        const el = options ? h("select", {}, h("option", { value: "" }, title),
            options.map(([value, text]) => h("option", { value }, text))) :
            h("input", { type: field === "q" ? "search" : "number", placeholder: title, min: "0", step: "any" });
        el.setAttribute("aria-label", title);
        if (el.type === "number") el.placeholder = title.startsWith("Min") ? "Min" : "Max";
        el.value = planFilters[field];
        planFilters[field] = el.value;
        el.addEventListener("input", () => { planFilters[field] = el.value; redraw(); });
        return el;
    }
    if (!tiers.has(planFilters.tier)) planFilters.tier = "";
    if (plan.sparse || incomplete || !plan.coverage[planFilters.coverage]) planFilters.coverage = "";
    const search = control("q", "Search workbooks or projects");
    controls.append(
        control("project", "All projects", [...projects].map(([id, name]) => [id, `${name || "Unknown"} · ${id}`])),
        control("source", "All data sources", sources.map(s => [s.luid, `${s.name} (${s.consumers.length}) · ${s.luid}`])),
        h("label", {class: "range"}, "Complexity", control("min", "Min complexity"), "–", control("max", "Max complexity")));
    const tierBar = h("div", { class: "chips" }, h("strong", {}, "Proposed tiers"),
        [...tiers].map(([tier, n]) => toggle("tier", tier, `${label(tier)} · ${n}`)));
    const first = plan.coverage["80"];
    const cut = books.find(b => b.rank === first);
    const share = cut ? Number((cut.cumulative_share * 100).toFixed(1)) : 0;
    const insight = first === 1 ? `One workbook accounts for ${share}% of views` :
        `${first} of ${books.length} workbooks account for ${share}% of views`;
    const usage = plan.sparse || incomplete || !cut ? banner("warn", "Usage is sparse or incomplete.", "Choose scope manually. Tiers are unproven.") :
        h("div", { class: "insight" },
            h("div", { class: "ring", style: `--share:${share}%`, "aria-hidden": "true" }, h("b", {}, `${share}%`)),
            h("div", {}, h("div", { class: "tag" }, "Lifetime usage"),
                h("h2", {}, insight),
                first < books.length ? toggle("coverage", "80", "") : null));
    const extra = plan.coverage["99"];
    const secondCut = !plan.sparse && !incomplete && extra && extra !== first && extra < books.length ? toggle("coverage", "99", "") : null;
    const options = h("div", {class: "options", id: "planning-options", hidden: true}, controls, tierBar,
        secondCut ? h("div", {}, "99% coverage ", secondCut) : null);
    redraw();
    return h("section", { class: "assessment" },
        plan.degraded ? banner("warn", plan.degraded_secondary ? "Incomplete supporting data." : "Partial listings.",
            "Counts reflect observations only. Missing data is not zero.") : null,
        usage,
        h("p", { class: "totals" }, `${plan.published_views} published views · ${plan.datasources.length} data sources · ${plan.projects} projects`),
        h("div", { class: "toolbar" }, search, filtersLabel, reset, options),
        h("div", {class: "columns"}, h("strong", {}, "Workbooks ", count), h("span", {}, "Lifetime views ↓"),
            h("span", {class: "score"}, "Complexity"), h("span", {}, "Proposed tier")),
        list,
        h("details", { class: "context" }, h("summary", {}, "Dependencies, activity & access"),
            h("p", {}, `Partial lineage · ${plan.unresolved} unresolved records. Only confirmed IDs link workbooks. Missing links do not prove no use.`),
            sources.map(s => h("p", {}, `${s.name} · ${s.consumers.length} linked · ${s.luid}`)),
            h("p", {}, plan.events == null ? `Admin Insights: ${label(env.assessment.admin_insights_reason)}` :
                `${plan.events} Admin Insights events · ${plan.window.first_day ?? "unknown"} to ${plan.window.last_day ?? "unknown"} · ${plan.unmapped} unmapped. Events are not people; collector not live-qualified.`),
            h("p", {}, `${plan.permissions[0]} ${plan.permissions[1]}. No permission mapping.`),
            h("p", {}, `Locked projects: ${plan.locked_projects.join(", ") || "none recorded"}. Access issues: ${plan.iam_cases.map(label).join(", ") || "none recorded"}.`)),
        h("p", { class: "muted" }, "* Complexity may be understated. Zero views do not prove disuse. Tiers are suggestions, not approvals."));
}

function reviewPanel(review) {
    if (!review) return null;
    if (review.state === "unassessable") return banner("warn", "Review evidence unavailable.", "Inspect the recorded receipt.");
    return h("section", {}, h("h2", {}, `Recorded ${label(review.mode)} · ${review.iteration}`),
        banner(review.revision === "matches" ? "" : "warn", `${label(review.state)} · revision ${label(review.revision)}`,
            `${label(review.scope)}. Historical evidence, not current sign-off.`),
        review.open_findings != null ? h("p", {}, `Open findings: ${review.open_findings}`) : null,
        review.pages.map(page => h("details", {},
            h("summary", {}, `Capture ${page.ordinal} · ${label(page.whole_page_status)} · numeric: ${label(page.numeric_status)}`),
            page.fidelity_score == null ? null : `Fidelity ${page.fidelity_score}/5 · `,
            Object.entries(page.visual_counts).map(([k, n]) => `${label(k)}: ${n}`).join(" · "))));
}

function costPanel(runPath) {
    const input = h("input", { type: "file", accept: ".json", "aria-label": "Local cost report JSON" });
    const result = h("div", { role: "status" });
    const display = () => {
        result.textContent = !cost ? "No report selected." : cost.warning ||
            `Run total (${cost.attribution}): ${cost.aiu} AIU · ${cost.calls} calls · ${cost.modelSeconds}s model time · ${cost.spanSeconds}s between first and last call.`;
    };
    input.addEventListener("change", async () => {
        const file = input.files[0];
        if (!file) return;
        let next;
        try {
            next = recordedCost(JSON.parse(await file.text()), runPath);
        } catch {
            next = { warning: "Cannot read this JSON report." };
        }
        if (!input.isConnected || file !== input.files[0]) return;
        cost = next;
        display();
    });
    display();
    return h("details", { class: "context" }, h("summary", {}, "Recorded cost & effort"),
        h("p", {}, "Select a local migration_cost_report.py JSON export. Only this run is shown; nothing is uploaded."), input, result,
        h("p", { class: "muted" }, "Snapshot, not live billing. Partial attribution omits descendants. Call span is not total migration time."));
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
    if (pkg) facts.push(["Integrity", label(pkg.integrity_status)], ["Binding", label(pkg.binding_state)], ["Reference", label(pkg.reference?.status)],
        ["Model / report readiness", "Not established by packaging"], ["Current certification", show(u.current_certification)]);
    const na = env.next_action;
    const nextForUnit = na?.headline && (na.affected_units ?? []).some((a) => a === u.unit || a === u.name);
    return h("aside", { class: "drawer", "aria-label": "Unit details" },
        h("button", { type: "button", class: "back", onclick: () => { selected = null; render(); } }, "← Back to units"),
        h("h2", {}, show(u.name ?? u.unit)),
        stepper(u.stage),
        nextForUnit ? h("div", { class: "next" }, h("span", { class: "tag" }, "Next"), na.headline) : null,
        related.length ? h("ul", { class: "plain warnlist" }, related.map((f) => h("li", {}, `⚠ ${label(f.code)}: ${show(f.reason)}`))) : null,
        h("dl", {}, facts.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
        reviewPanel(env.reviews?.[pkg?.relative_path]),
        h("details", {}, h("summary", {}, "Evidence & sources"),
            h("ul", { class: "plain" }, (u.occurrences ?? []).map((o) => h("li", {}, `${show(o.source)}: ${label(o.status)}`)),
                (pkg?.stored_readiness ?? []).map(r => h("li", {}, `${label(r.source)} (stored): ${label(r.last_observed?.status)} · ${r.last_observed?.checked_at ?? r.last_observed?.recorded_at ?? "time unknown"}`)),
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
            h("span", { class: "name" }, show(u.name ?? u.unit)), chip(label(u.kind)), chip(label(u.stage), `st-${STAGES.indexOf(u.stage)}`),
            env.reviews?.[u.package?.relative_path] ? chip(`Review: ${label(env.reviews[u.package.relative_path].state)}`) : null))));
        if (!shown.length) list.append(h("li", { class: "muted" }, "No units match these filters."));
    };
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
    const p = problemList(env);
    out.push(h("div", {class: "eyebrow"}, snap.mode === "assessment" ? "Estate assessment · planning only" : `Migration · ${scopeText(env)} · Certification: ${label(env.current_certification).toLowerCase()}`),
        nextAction(env));
    if (p.count) {
        out.push(h("button", { type: "button", class: "chip btn problems has", "aria-expanded": String(showProblems),
            onclick: () => { showProblems = !showProblems; render(); } },
            `⚠ ${p.count} recorded problem${p.count > 1 ? "s" : ""} · ${showProblems ? "Hide" : "Inspect"}`),
            problemsPanel(env, p));
    }
    if (snap.mode === "assessment") {
        out.push(assessmentView(env));
    } else if (snap.mode === "refused") {
        out.push(banner("warn", "No units available.", "run_status refused or could not assess this path."));
    } else if (!snap.counts.total) {
        out.push(env.inventory_scope === "unestablished"
            ? banner("warn", "No units observed.", "Inventory scope could not be established (unknown, not empty).")
            : banner("", "Inventory is empty.", "No units recorded (this is not the same as unknown)."));
    } else {
        out.push(stageBar(env.units), h("div", {class: "muted"}, "Recorded artifacts only. Packaged does not mean validated or signed off."));
    }
    if (snap.mode === "migration" && snap.counts.total) {
        const body = h("div", { class: `split ${selected ? "has-detail" : ""}` }, unitList(env, env.units), selected ? detail(env, selected) : null);
        out.push(body, costPanel(view.run));
    }
    root.replaceChildren(...out.filter(Boolean), statusStrip(snap));
}

function resetRun() {
    filters.q = filters.stage = filters.kind = "";
    Object.assign(planFilters, emptyPlan);
    showProblems = false;
    cost = null;
    selected = null;
}

let seq = 0;
async function run(call) {
    const mine = ++seq;
    const prevRun = current?.run;
    try {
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
    if (prevRun !== current.run) resetRun();
    if (current.run && document.activeElement !== runInput) runInput.value = current.run;
    render();
}

document.getElementById("select").addEventListener("submit", (e) => {
    e.preventDefault();
    resetRun();
    current = { run: runInput.value, busy: true, snapshot: null };
    render();
    run(() => api("/api/select", { run: runInput.value }));
});
document.getElementById("refresh").addEventListener("click", () => run(() => api("/api/refresh", {})));
run(() => api("/api/state"));
