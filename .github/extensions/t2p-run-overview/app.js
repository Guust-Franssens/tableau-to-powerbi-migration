// Visual-first run overview. All run-derived text goes through textContent; nothing is stored in the browser.
import { bindingHeadline, displayNames, lineageOnly, needsPanelRead, projectLabels, reconcileFilters, recordedCost, selectBooks, unitEvidence, unitNames, unscopedPackageLabel, usageCuts } from "./workspace.mjs";
import { analysisPanel } from "./analysis.mjs";
import { inventoryProjects, projectBrowser, projectIndex } from "./estate.mjs";

const key = new URLSearchParams(location.search).get("k") ?? "";
if (key) history.replaceState(null, "", location.pathname);
const root = document.getElementById("root");
const runInput = document.getElementById("run");
const picker = document.getElementById("picker");
const STAGES = ["not_started", "reported", "converted", "packaged"];
const filters = { q: "", stage: "", kind: "" };
const emptyPlan = { q: "", project: "", source: "", min: "", max: "", tier: "", coverage: "" };
const planFilters = { ...emptyPlan };
const analysisState = { view: null, get source() { return planFilters.source; } };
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
const percent = share => `${Number((100 * share).toFixed(2))}%`;
const scoreMark = book => book.complexity_understated && book.complexity != null ?
    h("sup", { class: "flag", role: "img", "aria-label": "Possibly understated", "aria-describedby": "score-note" }, "*") : null;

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
        env.next_action ? h("p", {}, `${env.next_action.headline} · ${label(env.next_action.gate)}`) : null);
}

function problemList(env) {
    const failed = env.recorded_failures ?? (env.recorded_phases ?? []).filter((p) => p.failed);
    const findings = env.findings ?? [];
    return { failed, findings, count: failed.length + findings.length };
}

function stageBar(counts) {
    const names = [...STAGES.filter((s) => counts[s]), ...Object.keys(counts).filter((s) => !STAGES.includes(s))];
    const btn = (stage, text, n, cls) => h("button", { type: "button", class: `seg ${cls}`, "aria-pressed": String(filters.stage === stage), title: `Filter: ${text}`, onclick: () => { filters.stage = filters.stage === stage ? "" : stage; selected = null; render(); } }, h("span", { class: "n" }, String(n)), h("span", {}, text));
    return h("div", { class: "stagebar", role: "group", "aria-label": "Units by recorded stage" }, names.map((s) => btn(s, label(s), counts[s], `s-${STAGES.indexOf(s) < 0 ? "x" : STAGES.indexOf(s)}`)));
}

function nextAction(env) {
    const na = env.next_action;
    if (!na?.headline) return null;
    if (na.gate === "scope_choice") return null;
    const headline = bindingHeadline(na);
    return h("div", { class: "next" }, h("span", { class: "tag" }, "Next step"), h("strong", {}, headline),
        headline !== na.headline ? h("details", {}, h("summary", {}, "Instructions"), h("code", {}, na.headline)) : null,
        na.affected_units?.length ? h("details", {}, h("summary", {}, `Affected units (${na.affected_units.length})`),
            na.affected_units.join(", ")) : null);
}

function siteNavigation(view) {
    const nav = view.navigation ?? {};
    const env = view.snapshot.envelope;
    const site = env.site_context?.site;
    if (!site) return null;
    const action = (name, text) => h("button", {type: "button", onclick: () => {
        run(() => api("/api/navigate", { action: name, run: view.run, generation: view.generation }));
    }}, text);
    return h("div", {class: "site-navigation"},
        h("strong", {}, site),
        env.planning?.assessed_at ? h("span", {class: "muted"}, `Assessed ${env.planning.assessed_at.slice(0, 10)}`) : null,
        nav.canPin ? action(nav.pinned ? "unpin" : "pin", nav.pinned ? "Unpin assessment" : "Pin assessment") : null,
        nav.assessmentDate ? action("assessment", `View assessment · ${nav.assessmentDate.slice(0, 10)}`) : null,
        nav.canReturn ? action("migration", "Back to migration") : null,
        nav.error ? banner("warn", nav.error) : null);
}

function assessmentView(env) {
    const plan = env.planning;
    if (!plan) return banner("warn", "Assessment inventory unavailable.", label(env.assessment.assessment_reason));
    const books = plan.workbooks;
    const incomplete = env.assessment.assessment === "degraded_primary";
    const cuts = incomplete ? [] : usageCuts(plan);
    const index = projectIndex(plan);
    const inventory = inventoryProjects(index, books);
    const projectNames = projectLabels({...plan, project_tree: index.items});
    const bookName = displayNames(books, projectNames);
    const sourceName = displayNames(plan.datasources, projectNames);
    const projectOf = (item, fallback = "Project unknown") => projectNames.get(item.project_luid) || item.project || fallback;
    function workbookLabel(book, cls) {
        const name = bookName(book);
        return h("span", {class: cls}, name, name === book.name ? h("small", {}, projectOf(book)) : null);
    }
    const sources = plan.datasources.filter(s => s.consumers.length).sort((a, b) => b.consumers.length - a.consumers.length);
    const projects = [...new Set(books.map(b => b.project_luid).filter(Boolean))]
        .map(id => [id, projectNames.get(id) || id]).sort((a,b) => a[1].localeCompare(b[1]));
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
    const rows = new Map();
    const activeFilters = h("div", { class: "active-filters" });
    const maxViews = books.reduce((max, b) => Math.max(max, b.views_lifetime ?? 0), 1);
    const providers = new Map();
    for (const s of sources) for (const id of s.consumers) {
        if (!providers.has(id)) providers.set(id, []);
        providers.get(id).push(sourceName(s));
    }
    const references = new Map();
    for (const ref of plan.ambiguous_references) {
        if (!references.has(ref.workbook)) references.set(ref.workbook, []);
        references.get(ref.workbook).push(ref);
    }
    function bookRow(b) {
        const complexity = b.complexity == null ? "Unknown" : show(b.complexity);
        const uncertain = plan.tiers_provisional || plan.sparse;
        const refs = references.get(b.luid);
        const { top, parent, path, showPath, identifier } = inventory.get(b);
        return h("details", { class: "book" },
            h("summary", {},
                h("span", {class: "book-project", title: path ?? parent},
                    showPath ? (path ?? parent) : [top ? h("small", {}, top) : null, h("span", {}, parent)]),
                h("span", {class: "book-name"}, show(b.name), identifier ? h("small", {}, identifier) : null),
                b.views_lifetime == null ? h("span", { class: "volume" }, "Unknown") :
                h("span", { class: "volume" }, h("span", {class: "track", "aria-hidden": "true"},
                    h("span", {style: `width:${100 * b.views_lifetime / maxViews}%`})),
                    `${b.views_lifetime.toLocaleString()}`, h("span", {class: "compact"}, " views")),
                h("span", {class: "score"}, h("span", {class: "compact"}, "Score: "), complexity, scoreMark(b)),
                h("span", {class: "tier"}, h("span", {class: "compact"}, "Tier: "), label(b.tier), uncertain ? " (unproven)" : "")),
            h("p", {}, uncertain ? "Incomplete signals. Do not rely on the proposed tier." : b.tier_reason),
            h("dl", {}, [
                ["Project path", path ?? `Path unknown · ${parent}`],
                ["Workbook ID", b.luid], ["Sources", providers.get(b.luid)?.join(", ") || "No confirmed links"],
                ...(refs ? [["Unresolved", h("div", {class: "references"}, refs.map((ref, i) =>
                    h("button", {type: "button", onclick: () => analysis.openReference(ref)},
                        `${ref.name || "Unnamed source"}${refs.length > 1 ? ` (${i + 1})` : ""} → Lineage`)))]] : []),
                ["Cumulative usage", b.cumulative_share == null ? "Unknown" : `${percent(b.cumulative_share)} at rank ${b.rank}`],
                ["Sheets / dashboards", `${show(b.sheets)} / ${show(b.dashboards)}`],
                ["Calculations", `${show(b.calcs)} total · ${show(b.lods)} LOD · ${show(b.table_calcs)} table`],
                ["Other signals", plan.degraded ? "Incomplete listings" : `${show(b.subscriptions)} subscriptions · ${show(b.alerts)} alerts · ${show(b.custom_views)} custom views`],
            ].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
    }
    function redraw() {
        for (const [button, field, value] of buttons) {
            const active = planFilters[field] === value;
            button.setAttribute("aria-pressed", String(active));
        }
        const { min, max } = planFilters;
        const advanced = ["tier", "source", "project", "min", "max"].filter(k => planFilters[k] !== "").length;
        filtersLabel.textContent = advanced ? `Filters (${advanced})` : "Filters";
        reset.hidden = !Object.values(planFilters).some(Boolean);
        const invalid = (min !== "" && max !== "" && Number(min) > Number(max)) || controls.querySelector(":invalid");
        const shown = invalid ? [] : selectBooks(plan, planFilters, projectNames);
        count.textContent = invalid ? "Invalid range" : `${shown.length} of ${books.length}`;
        rows.clear();
        for (const book of shown) rows.set(book, bookRow(book));
        list.replaceChildren(...rows.values());
        if (!shown.length) list.append(h("p", { class: "empty" }, invalid ? "Check the minimum and maximum complexity." : "No matching workbooks. Reset the filters to see all."));
        const source = sources.find(s => s.luid === planFilters.source);
        const cut = cuts.find(c => c.target === planFilters.coverage);
        activeFilters.textContent = [
            cut && `Top ${cut.rank} by lifetime views`,
            planFilters.project && `Project: ${projectNames.get(planFilters.project) || planFilters.project}`,
            source && `Source: ${sourceName(source)}`, planFilters.tier && `Tier: ${label(planFilters.tier)}`,
            min !== "" && `Score ≥ ${min}`, max !== "" && `Score ≤ ${max}`,
        ].filter(Boolean).join(" · ");
        explorer?.sync();
        analysis.update(shown);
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
    if (!cuts.some(c => c.target === planFilters.coverage)) planFilters.coverage = "";
    const search = control("q", "Search workbooks or projects");
    const sourceSelect = control("source", "All data sources", sources.map(s => [s.luid, `${sourceName(s)} (${s.consumers.length})`]));
    const projectSelect = control("project", "All projects", projects);
    controls.append(
        projectSelect,
        sourceSelect,
        h("label", {class: "range"}, "Complexity", control("min", "Min complexity"), "–", control("max", "Max complexity")));
    const tierBar = h("div", { class: "chips" }, h("strong", {}, "Proposed tiers"),
        [...tiers].map(([tier, n]) => toggle("tier", tier, `${label(tier)} · ${n}`)));
    const options = h("div", {class: "options", id: "planning-options", hidden: true}, controls, tierBar);
    function focusSource(id) {
        sourceSelect.value = planFilters.source === id ? "" : id;
        sourceSelect.dispatchEvent(new Event("input"));
    }
    function openBook(book) {
        const row = rows.get(book);
        row.open = true;
        row.querySelector("summary").focus();
        row.scrollIntoView({ block: "nearest" });
    }
    const coverage = cuts.map(({ target, rank, share }) => {
        const button = toggle("coverage", target, [
            h("span", { class: "cut-key" }, `${target}%`),
            h("span", {}, `Top ${rank}`),
            h("span", {}, percent(share)),
        ]);
        button.setAttribute("aria-label", `Filter to the top ${rank} workbooks for the ${target}% target, covering ${percent(share)} of lifetime views`);
        button.title = `Filter to the top ${rank} workbooks. Select again to clear.`;
        button.classList.add(`cut-${target}`);
        return button;
    });
    const explorer = index.root.children.length ? projectBrowser(h, index, env.site_context?.site, planFilters, (field, id) => {
        Object.assign(planFilters, emptyPlan);
        for (const input of [search, ...controls.querySelectorAll("input, select")]) input.value = "";
        if (field === "project") planFilters.project = projectSelect.value = id;
        if (field === "source") planFilters.source = sourceSelect.value = id;
        redraw();
        if (field === "workbook") openBook(books.find(book => book.luid === id));
        else list.scrollIntoView({block: "nearest"});
    }) : null;
    analysisState.view ??= "Usage";
    const analysis = analysisPanel(h, env, analysisState, {
        focusSource, openBook, bookName, sourceName, projectOf, workbookLabel, cuts, coverage, percent, scoreMark,
    });
    redraw();
    return h("section", { class: "assessment" },
        explorer?.element,
        plan.degraded ? banner("warn", plan.degraded_secondary ? "Incomplete supporting data." : "Partial listings.",
            "Counts reflect observations only. Missing data is not zero.") : null,
        analysis.element,
        h("p", { class: "totals" }, `${plan.published_views ?? "Unknown"} published views · ${plan.datasources.length} data sources · ${plan.projects} projects`),
        h("div", { class: "toolbar" }, search, filtersLabel, reset, options),
        activeFilters,
        books.some(b => b.complexity_understated && b.complexity != null) ?
            h("p", { id: "score-note", class: "muted" }, "* Workbook scores exclude calculations in published sources.") : null,
        h("div", {class: "columns"}, h("span", {class: "project-heading", title: "Top-level project and direct parent"}, "Project"),
            h("strong", {}, "Workbooks ", count), h("span", {}, "Lifetime views ↓"),
            h("span", {class: "score"}, "Complexity"), h("span", {}, "Proposed tier")),
        list,
        h("p", { class: "muted" }, "Zero views do not prove disuse. Tiers are suggestions, not approvals."));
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

function findingItem(f) {
    return h("li", {}, `⚠ ${label(f.code)}: ${show(f.reason)}`,
        f.unit ? h("span", { class: "muted" }, ` (recorded unit: ${f.unit})`) : null,
        f.source ? h("div", {}, h("code", {}, f.source)) : null);
}

function problemsPanel(p) {
    if (!showProblems) return null;
    return h("div", { class: "panel" }, h("ul", { class: "plain" },
        p.failed.map((f) => h("li", {}, `⚠ Failed phase: ${label(f.phase)}`)),
        p.findings.map(findingItem)));
}

function detail(env, u, unitName) {
    const pkg = u.package;
    const {findings: related, action} = unitEvidence(env, u);
    const facts = [["Kind", label(u.kind)], ["Scope", label(u.scope)], ["Recorded stage", label(u.stage)], ["Last unit update", "Not provided"], ["Working copy", show(u.generated_working_copy)], ["Handover", show(u.handover)], ["Package", pkg ? "associated (inventory only)" : "none recorded"]];
    if (pkg) facts.push(["Integrity", label(pkg.integrity_status)], ["Binding", label(pkg.binding_state)], ["Reference", label(pkg.reference?.status)],
        ["Model / report readiness", "Not established by packaging"], ["Current certification", show(u.current_certification)]);
    return h("aside", { class: "drawer", "aria-label": "Unit details" },
        h("button", { type: "button", class: "back", onclick: () => { selected = null; render(); } }, "← Back to units"),
        h("h2", {}, show(unitName(u))),
        action?.headline ? h("div", { class: "next" }, h("span", { class: "tag" }, "Next"), bindingHeadline(action)) : null,
        related.length ? h("ul", { class: "plain warnlist" }, related.map(findingItem)) : null,
        h("dl", {}, facts.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
        reviewPanel(env.reviews?.[pkg?.relative_path]),
        h("details", {}, h("summary", {}, "Evidence & sources"),
            h("ul", { class: "plain" }, (u.occurrences ?? []).map((o) => h("li", {}, `${show(o.source)}: ${label(o.status)}`)),
                (pkg?.stored_readiness ?? []).map(r => h("li", {}, `${label(r.source)} (stored): ${label(r.last_observed?.status)} · ${r.last_observed?.checked_at ?? r.last_observed?.recorded_at ?? "time unknown"}`)),
                pkg ? h("li", {}, h("code", {}, show(pkg.relative_path))) : null,
                (u.handover_sources ?? []).map(path => h("li", {}, h("code", {}, path))))));
}

function unitList(env, unitName, byKind) {
    const units = env.units;
    const kinds = Object.keys(byKind).sort();
    const rows = units.filter((u) => (!filters.stage || (u.stage ?? "unknown") === filters.stage) && (!filters.kind || (u.kind ?? "unknown") === filters.kind));
    const kindBtn = (k) => h("button", { type: "button", class: "chip btn", "aria-pressed": String(filters.kind === k), onclick: () => { filters.kind = filters.kind === k ? "" : k; selected = null; render(); } }, `${label(k)} (${byKind[k]})`);
    const search = h("input", { type: "search", "aria-label": "Search units", placeholder: "Search units", value: filters.q });
    search.addEventListener("input", () => {
        filters.q = search.value;
        redraw();
        if (selected && !list.querySelector('[aria-pressed="true"]')) {
            selected = null;
            const split = search.closest(".split");
            split.querySelector(".drawer")?.remove();
            split.classList.remove("has-detail");
        }
    });
    const list = h("ul", { class: "units" });
    const count = h("p", { class: "muted" });
    const redraw = () => {
        const qq = filters.q.toLowerCase();
        const shown = rows.filter((u) => !qq || `${u.name} ${u.unit} ${u.id}`.toLowerCase().includes(qq));
        count.textContent = env.inventory_scope === "unestablished"
            ? `${shown.length} of ${units.length} observed units · inventory total unknown`
            : `${shown.length} of ${units.length} units`;
        list.replaceChildren(...shown.map((u) => h("li", {}, h("button", { type: "button", class: "unit", "aria-pressed": String(selected === u), onclick: () => { selected = u; render(); } },
            h("span", { class: "name" }, show(unitName(u))), chip(label(u.kind)), chip(label(u.stage), `st-${STAGES.indexOf(u.stage)}`),
            env.reviews?.[u.package?.relative_path] ? chip(`Review: ${label(env.reviews[u.package.relative_path].state)}`) : null))));
        if (!shown.length) list.append(h("li", { class: "muted" }, "No units match these filters."));
    };
    redraw();
    return h("section", { class: "units-pane" }, h("div", { class: "row" }, search), h("div", { class: "chips" }, kinds.length > 1 ? kinds.map(kindBtn) : null), count, list);
}

function render() {
    analysisState.observer?.disconnect();
    analysisState.observer = null;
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
    if (snap.mode === "migration") {
        reconcileFilters(env.units, filters);
        if (selected && ((filters.stage && filters.stage !== selected.stage) || (filters.kind && filters.kind !== selected.kind))) selected = null;
    }
    const out = [];
    if (view.notice) out.push(banner("warn", view.notice));
    const localLineage = lineageOnly(snap);
    if (snap.state === "partial" && !localLineage) out.push(banner("warn", `Partial (exit ${snap.exitCode}).`,
        "Showing only what run_status could record."));
    const p = problemList(env);
    out.push(siteNavigation(view), h("div", {class: "eyebrow"}, snap.mode === "assessment" ? "Estate assessment · planning only" : `Migration · ${scopeText(env)} · Certification: ${label(env.current_certification).toLowerCase()}`),
        localLineage ? null : nextAction(env));
    if (p.count && !localLineage) {
        out.push(h("button", { type: "button", class: "chip btn problems has", "aria-expanded": String(showProblems),
            onclick: () => { showProblems = !showProblems; render(); } },
            `⚠ ${p.count} recorded problem${p.count > 1 ? "s" : ""} · ${showProblems ? "Hide" : "Inspect"}`),
            problemsPanel(p));
    }
    if (snap.mode === "assessment") {
        out.push(assessmentView(env));
    } else if (snap.mode === "refused") {
        out.push(banner("warn", "No units available.", "run_status refused or could not assess this path."));
    } else if (!snap.counts.total) {
        out.push(env.inventory_scope === "unestablished"
            ? banner("warn", "No units observed.", "Inventory scope could not be established (unknown, not empty).")
            : banner("", "No units recorded."));
    } else {
        out.push(stageBar(snap.counts.byStage), h("div", {class: "muted"}, "Recorded artifacts only. Packaged does not mean validated or signed off."));
    }
    if (snap.mode === "migration" && env.unscoped_packages?.length) {
        out.push(h("details", {class: "context", open: !snap.counts.total},
            h("summary", {}, `Retained packages without a unit association (${env.unscoped_packages.length})`),
            h("ul", {class: "plain"}, env.unscoped_packages.map(pkg => h("li", {}, unscopedPackageLabel(pkg))))));
    }
    if (snap.mode === "migration" && snap.counts.total) {
        const unitName = unitNames(env.units);
        const body = h("div", { class: `split ${selected ? "has-detail" : ""}` }, unitList(env, unitName, snap.counts.byKind), selected ? detail(env, selected, unitName) : null);
        out.push(body, costPanel(view.run));
    }
    root.replaceChildren(...out.filter(Boolean), statusStrip(snap));
}

function resetRun() {
    analysisState.view = null;
    filters.q = filters.stage = filters.kind = "";
    Object.assign(planFilters, emptyPlan);
    showProblems = false;
    cost = null;
    selected = null;
}

let seq = 0;
let notified = -1;
async function run(call) {
    const mine = ++seq;
    const prevRun = current?.run;
    root.inert = true;
    root.setAttribute("aria-busy", "true");
    document.getElementById("refresh").disabled = true;
    document.getElementById("when").textContent = "Reading…";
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
    root.inert = false;
    root.removeAttribute("aria-busy");
    if (current.run && document.activeElement !== runInput) runInput.value = current.run;
    render();
    if (needsPanelRead(current, notified)) {
        notified = -1;
        await run(() => api("/api/state"));
    }
}

async function watchPanel() {
    try {
        const response = await fetch("/api/updates", {headers: {"x-panel-key": key}});
        if (!response.ok) throw new Error("Panel notifications unavailable");
        const stream = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let pending = "";
        while (true) {
            const {value, done} = await stream.read();
            if (done) break;
            const lines = (pending + value).split("\n");
            pending = lines.pop();
            const last = lines.at(-1);
            if (!last) continue;
            notified = Number(last);
            if (!root.inert && needsPanelRead(current, notified)) await run(() => api("/api/state"));
        }
    } catch {
        // The header remains usable if the host stops streaming updates.
    }
    document.getElementById("connection").hidden = false;
}

document.getElementById("select").addEventListener("submit", (e) => {
    e.preventDefault();
    resetRun();
    current = { run: runInput.value, busy: true, snapshot: null };
    render();
    run(() => api("/api/select", { run: runInput.value }));
});
document.getElementById("refresh").addEventListener("click", () => run(() => api("/api/refresh", {})));
run(() => api("/api/state")).then(watchPanel);
