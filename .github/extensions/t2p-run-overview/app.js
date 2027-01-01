// Visual-first run overview. All run-derived text goes through textContent; nothing is stored in the browser.
import { affectedItems, assessmentDate, assessmentTarget, bindingHeadline, contentScope, displayNames, inventoryTiming, lineageOnly, needsPanelRead, projectLabels, reconcileFilters, recordedCost, selectBooks, selectionSummary, sortBooks, taskRemaining, unitEvidence, unitNames, unscopedPackageLabel, usageCuts } from "./workspace.mjs";
import { analysisPanel } from "./analysis.mjs";
import { migrationPlan } from "./plan.mjs";
import { inventoryProjects, projectBrowser, projectIndex } from "./estate.mjs";

const key = new URLSearchParams(location.search).get("k") ?? "";
if (key) history.replaceState(null, "", location.pathname);
const root = document.getElementById("root");
const runInput = document.getElementById("run");
const picker = document.getElementById("picker");
const runsButton = document.getElementById("runs");
const STAGES = ["not_started", "reported", "converted", "packaged"];
const filters = { q: "", stage: "", kind: "" };
const emptyPlan = { q: "", project: "", source: "", min: "", max: "", tier: "", coverage: "" };
const planFilters = { ...emptyPlan };
const assessmentVisits = new Map();
const defaultOrder = [{field: "views_lifetime", descending: true}];
let bookOrder = defaultOrder;
const analysisState = { view: null, includePlatform: false };
let cost = null;
let current = null;
let selected = null;
let showProblems = false;
let migration;
let planReturn;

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
const chip = text => h("span", {class: "chip"}, text);
const banner = (cls, strong, text) => h("div", { class: `banner ${cls}`, role: "status" }, h("strong", {}, strong), text ? ` ${text}` : "");
const percent = share => `${Number((100 * share).toFixed(2))}%`;
const scoreMark = book => book.complexity_understated && book.complexity != null ?
    h("sup", { class: "flag", role: "img", "aria-label": "Possibly understated", "aria-describedby": "score-note" }, "*") : null;

async function api(path, body, binary = false) {
    const res = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        cache: "no-store", redirect: "error", referrerPolicy: "strict-origin",
        headers: { "x-panel-key": key, "content-type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`The panel service refused the request (${res.status}).`);
    return binary ? res.blob() : res.json();
}

function scopeText(env) {
    const sd = env.scope_denominator;
    if (!sd) return "unknown";
    const total = sd.status === "established" && sd.counts && [sd.counts.workbooks, sd.counts.required_datasources].every(Number.isFinite) ? sd.counts.workbooks + sd.counts.required_datasources : null;
    return `${label(sd.status)}${total === null ? "" : ` · ${total}`}`;
}

function runDetails(snap) {
    const env = snap.envelope;
    const a = env.assessment;
    const rows = a ? [
        ["Assessment", label(a.assessment)],
        ["Assessed", assessmentDate(env.planning?.assessed_at) ? new Date(env.planning.assessed_at).toLocaleString() : "Date unknown"],
        ["Admin Insights", a.admin_insights_reason === "vds_unavailable" ? "Event history unavailable · Tableau returned 404" :
            [label(a.admin_insights), a.admin_insights_reason && label(a.admin_insights_reason)].filter(Boolean).join(" · ")],
        ["HTML report", label(a.report)],
    ] : [["Recorded status", label(env.run_recorded_status)], ["Scope", scopeText(env)],
        ["Certification", show(env.current_certification)]];
    if (env.next_action) rows.push(["Next step", bindingHeadline(env.next_action)],
        ["Check", label(env.next_action.gate)]);
    return h("section", {class: "run-details"}, h("h2", {}, "Run details"),
        h("dl", {}, [["Folder", show(env.selected_run)], ...rows].flatMap(([name, value]) =>
            [h("dt", {}, name), h("dd", {}, value)])),
        h("p", {class: "muted"}, "Saved evidence only. This does not establish readiness or live session status."));
}

function problemList(env) {
    const failed = env.recorded_failures ?? (env.recorded_phases ?? []).filter((p) => p.failed);
    const findings = env.findings ?? [];
    return { failed, findings, count: failed.length + findings.length };
}

function stageBar(counts) {
    const names = [...STAGES.filter((s) => counts[s]), ...Object.keys(counts).filter((s) => !STAGES.includes(s))];
    return h("div", {class: "stagebar", role: "group", "aria-label": "Units by recorded stage"},
        names.map(stage => h("button", {type: "button", class: "seg", "aria-pressed": String(filters.stage === stage),
            title: `Filter: ${label(stage)}`, onclick: () => {
                filters.stage = filters.stage === stage ? "" : stage;
                selected = null;
                render();
            }}, h("span", {class: "n"}, String(counts[stage])), h("span", {}, label(stage)))));
}

function nextAction(env) {
    const na = env.next_action;
    if (!na?.headline) return null;
    if (na.gate === "scope_choice") return null;
    const headline = bindingHeadline(na);
    const affected = affectedItems(env);
    return h("div", { class: "next" }, h("span", { class: "tag" }, "Next step"), h("strong", {}, headline),
        headline !== na.headline && na.gate === "data_binding" && na.kind === "command" ? h("details", {}, h("summary", {}, "Instructions"), h("code", {}, na.headline)) : null,
        affected ? h("details", {}, h("summary", {}, `${affected.label} (${affected.items.length})`),
            affected.items.join(", ")) : null);
}

function showPicker(open) {
    picker.hidden = !open;
    runsButton.setAttribute("aria-expanded", String(open));
}

function breadcrumb(steps, shortcut) {
    const nav = h("nav", {class: "atlas-path", "aria-label": "Migration navigation"});
    for (const [text, action] of steps) {
        if (nav.childElementCount) nav.append(h("span", {"aria-hidden": "true"}, "›"));
        nav.append(action ? h("button", {type: "button", onclick: action}, text) :
            h("strong", {"aria-current": "page"}, text));
    }
    if (shortcut) nav.append(shortcut);
    return nav;
}

function goUp(view, target, tab) {
    return run(() => {
        if (target.assessment) return api("/api/select", {run: target.assessment});
        if (target.pinned) return api("/api/navigate", {run: view.run, generation: view.generation,
            action: "assessment", revision: view.navigation.revision, index: 0});
        return api("/api/library", {generation: view.generation, index: target.index});
    }, {tab, target, batch: view.run});
}

function batchPath(view) {
    const target = assessmentTarget(view, planReturn);
    const steps = [];
    if (target) {
        steps.push(["Assessment", () => goUp(view, target, "Assessment")]);
        if (view.canOpenPlan || target.assessment) steps.push(["Migration plan", () => goUp(view, target, "Migration plan")]);
    } else {
        steps.push(["Workspace", () => { showPicker(true); runsButton.focus(); }]);
    }
    steps.push(["Preparation batch", selected ? () => {
        selected = null;
        render();
        root.querySelector(".units-pane input")?.focus({preventScroll: true});
    } : null]);
    if (selected) {
        const kind = selected.kind === "datasource" ? "Data source" : "Workbook";
        steps.push([`${kind}: ${show(unitNames(view.snapshot.envelope.units)(selected))}`]);
    }
    const hint = target?.source ? h("small", {},
        `${target.source} site assessment · ${target.date.slice(0, 10)}`) : null;
    return breadcrumb(steps, hint);
}

const historyErrors = {
    locked: "Migration Cockpit is busy. Wait for preparation or assessment to finish, then try again.",
    changed: "The saved files or history changed. Refresh and review them again.",
    dependency: "Another batch uses files from this run. Archive it instead to keep those files available.",
    plan: "A saved migration plan links to this run. Archive it instead to keep the plan working.",
    provider: "This run may supply a shared model to other reports. Archive it instead.",
    unsafe: "Check for linked, tracked or locked files. Converted runs can contain hard-linked inputs. Archive these runs instead.",
    unverified: "Migration Cockpit couldn’t verify all local dependencies. Keep the files and archive this item instead.",
    partial: "Deletion stopped. Some files may have been removed. Check the local folder before continuing.",
};

function historyDialog(row, description, request, commit) {
    const modal = h("dialog", {class: "history-dialog", "aria-labelledby": "history-title"});
    const cancel = h("button", {type: "button", onclick: () => modal.close()}, "Cancel");
    const actions = h("div", {class: "history-buttons"}, cancel);
    const details = h("div", {role: "status"}, "Checking files and dependencies…");
    modal.append(h("h2", {id: "history-title"}, `Delete ${row.mode} #${row.number}?`),
        h("p", {}, description), details, actions);
    modal.addEventListener("close", () => modal.remove(), {once: true});
    document.body.append(modal);
    modal.showModal();
    request("preview").then(result => {
        if (!modal.open) return;
        const info = result.preview;
        if (!info) {
            details.textContent = historyErrors[result.error] ?? "Couldn’t check the files. Refresh and try again.";
            cancel.textContent = "Close";
            return;
        }
        const size = info.bytes < 1024 ? `${info.bytes} bytes` : info.bytes < 1048576 ?
            `${Math.ceil(info.bytes / 1024)} KB` : `${(info.bytes / 1048576).toFixed(1)} MB`;
        details.replaceChildren(h("strong", {}, `${info.files.toLocaleString()} local ${info.files === 1 ? "file" : "files"} · ${size}`),
            h("p", {class: "muted"}, h("code", {}, `_runs\\${info.folder}`)),
            h("details", {}, h("summary", {}, "Included files and folders"),
                h("ul", {}, info.areas.map(area => h("li", {}, area)))),
            ...(info.plan ? [h("p", {}, "This also deletes the saved migration plan and its history links. Separate migration folders stay on disk.")] : []),
            h("p", {}, "Everything in this folder, including local edits, will be permanently deleted. This cannot be undone. Published content on Tableau and Power BI stays unchanged."));
        actions.append(h("button", {type: "button", class: "history-delete", onclick: () => {
            modal.close();
            commit("delete", result.confirmation);
        }}, "Delete permanently"));
    });
}

function historyMenu(row, description, view, mode) {
    const menu = h("div", {class: "history-menu", popover: "auto"});
    const more = h("button", {type: "button", class: "history-more",
        "aria-label": `Manage ${row.mode} #${row.number}`, title: "Manage saved work"}, "⋯");
    more.popoverTargetElement = menu;
    menu.addEventListener("toggle", () => {
        if (!menu.matches(":popover-open")) return;
        const anchor = more.getBoundingClientRect();
        menu.style.left = `${Math.max(8, anchor.right - menu.offsetWidth)}px`;
        menu.style.top = `${anchor.bottom + menu.offsetHeight < innerHeight ? anchor.bottom : Math.max(8, anchor.top - menu.offsetHeight)}px`;
    });
    async function request(action, confirmation) {
        await view.savingPlan;
        try {
            return await api("/api/history", {generation: view.generation, index: row.index, action, confirmation});
        } catch {
            return {error: "unavailable"};
        }
    }
    async function commit(action, confirmation) {
        menu.hidePopover();
        const messages = {archive: "Archived. Your files are unchanged.", restore: "Restored to history.", delete: "Deleted from this computer."};
        await run(async () => {
            const result = await request(action, confirmation);
            const state = await api("/api/state");
            if (result.done && row.current && action !== "restore") planReturn = null;
            state.libraryFocus = {site: row.key, mode: action === "restore" && result.done ? row.mode : mode,
                message: result.done ? messages[action] : historyErrors[result.error] ?? "Couldn’t confirm the change. Refresh history before retrying."};
            return state;
        }, null, {archive: "Archiving…", restore: "Restoring…", delete: "Deleting local files…"}[action]);
        showPicker(true);
        picker.querySelector(".analysis-nav [aria-pressed=true]")?.focus({preventScroll: true});
    }
    menu.append(h("button", {type: "button", onclick: () => commit(row.archived ? "restore" : "archive")},
        row.archived ? "Restore to history" : "Archive"),
    h("button", {type: "button", class: "history-danger", onclick: () => {
        menu.hidePopover();
        historyDialog(row, description, request, commit);
    }}, "Delete permanently…"));
    return [more, menu];
}

function renderLibrary(view) {
    const library = document.getElementById("library");
    const {entries = [], configuredSite, skipped, error} = view?.library ?? {};
    const sites = new Map(entries.map(row => [row.key, `${row.site} · ${row.origin}`]));
    const focus = view?.libraryFocus;
    const active = focus?.site ?? view?.snapshot?.envelope?.site_context?.site_key ?? configuredSite;
    const site = h("select", {"aria-label": "Saved Tableau site", onchange: draw},
        [...sites].map(([key, name]) => h("option", {value: key}, name)));
    if (sites.has(active)) site.value = active;
    const list = h("div", {class: "library-list"});
    let mode = focus?.mode ?? (view?.snapshot?.mode === "migration" ? "migration" : "assessment");
    const notice = h("div", {class: "history-notice", role: "status"}, focus?.message);
    const tabs = h("div", {class: "analysis-nav", role: "group", "aria-label": "Saved work"},
        [["assessment", "Assessment history"], ["migration", "Migrations"], ["archived", "Archived"]].map(([value, text]) =>
            h("button", {type: "button", value, onclick: () => { mode = value; notice.textContent = ""; draw(); }}, text)));
    function draw() {
        for (const tab of tabs.children) tab.setAttribute("aria-pressed", String(tab.value === mode));
        const rows = entries.filter(row => row.key === site.value && (row.archived ? "archived" : row.mode) === mode);
        const items = rows.map(row => {
            const time = row.date || row.created;
            const date = time ? new Date(time).toLocaleString("en-GB", {dateStyle: "medium", timeStyle: "short"}) : "Date unknown";
            const detail = row.mode === "assessment" ?
                `${row.workbooks} ${row.workbooks === 1 ? "workbook" : "workbooks"}${row.partial ? " · Partial" : ""}` :
                row.kind === "workbook_batch" ? "Workbook batch" : `${label(row.kind)} migration`;
            const open = h("button", {type: "button", class: "history-open", disabled: row.current || row.archived, onclick: () =>
                run(() => api("/api/library", {generation: view.generation, index: row.index}))},
                h("strong", {}, date), h("span", {}, row.archived && row.mode === "assessment" ? `Assessment · ${detail}` : detail),
                h("small", {}, `#${row.number}${row.current ? " · Open" : ""}`));
            return h("div", {class: `history-row${row.current ? " current" : ""}`}, open,
                row.manageable ? historyMenu(row, `${row.site} · ${date} · ${detail}`, view, mode) : null);
        });
        list.replaceChildren(...(items.length ? items : [h("p", {class: "muted"},
            mode === "archived" ? "Nothing archived for this site." :
                mode === "assessment" ? "No saved assessments for this site." : "No migrations recorded for this site.")]));
    }
    site.addEventListener("change", () => { notice.textContent = ""; });
    draw();
    library.replaceChildren(...(sites.size ? [site] : []), tabs, notice, list);
    if (error || skipped) library.append(h("p", {class: "muted"}, error ||
        `${skipped} saved ${skipped === 1 ? "folder could" : "folders could"} not be listed. Inspect individually under Advanced.`));
}

function renderHeader(view) {
    const snap = view?.snapshot;
    const env = snap?.envelope;
    const site = env?.site_context?.site;
    const name = view?.run ? tail(view.run) : "No run selected";
    const date = env?.planning?.assessed_at;
    const assessed = assessmentDate(date) ?
        new Date(date).toLocaleDateString("en-GB", {day: "numeric", month: "short", year: "numeric", timeZone: "UTC"}) : "unknown";
    const identity = document.getElementById("identity");
    const saved = view?.library?.entries.find(entry => entry.current);
    const batchNumber = saved?.number ?? /^(\d+)-/.exec(name)?.[1];
    const context = snap?.mode === "assessment" ? (assessed === "unknown" ? "Assessment date unknown" : `Assessed ${assessed}`) :
        batchNumber ? `Preparation batch #${batchNumber}` : site ? name : null;
    identity.textContent = view?.run ? [site || name, context].filter(Boolean).join(" · ") : "Tableau → Power BI";
    identity.title = [identity.textContent, view?.run].filter(Boolean).join("\n");
    const refresh = document.getElementById("refresh");
    refresh.disabled = (!view?.run && !view?.canAssess) || !!view?.busy || !!view?.setup?.checking;
    refresh.title = !view?.run && !view?.setup?.running ? "Refresh local settings without signing in" : "Re-read local evidence, not Tableau";
    const reassess = document.getElementById("new-assessment");
    reassess.hidden = !view?.run;
    reassess.textContent = snap?.mode === "assessment" && view.library?.configuredSite &&
        view.library.configuredSite === env?.site_context?.site_key ? "Reassess site" : "New assessment";
    runsButton.disabled = !!view?.setup?.running || !!view?.setup?.checking;
    document.getElementById("runname").textContent = name;
    document.getElementById("when").textContent = snap?.observedAt ? `Local files read ${new Date(snap.observedAt).toLocaleString()}` : "";
    const actions = document.getElementById("site-actions");
    actions.replaceChildren();
    if (env) actions.append(runDetails(snap));
    if (site) actions.append(siteNavigation(view));
    renderLibrary(view);
    const diagnostics = snap?.state === "error" || Boolean(view?.navigation?.error);
    document.getElementById("advanced").open = diagnostics;
    showPicker(diagnostics);
}

function siteNavigation(view) {
    const nav = view.navigation ?? {};
    const navigate = (action, index) => run(() => api("/api/navigate", {
        action, index, run: view.run, generation: view.generation, revision: nav.revision,
    }));
    const action = (name, text) => h("button", {type: "button", onclick: () => navigate(name)}, text);
    const history = nav.history ?? [];
    return h("div", {class: "site-navigation"},
        nav.canPin ? action(nav.pinned ? "unpin" : "pin", nav.pinned ? "Unpin assessment" : "Pin assessment") : null,
        history.length > 1 || (history.length && nav.canPin && !nav.pinned) ?
            h("select", {"aria-label": "Pinned assessments", onchange: e => {
                if (e.target.value !== "") navigate("assessment", Number(e.target.value));
            }}, h("option", {value: ""}, `Pinned assessments (${history.length})`),
            history.map((entry, i) => h("option", {value: String(i), disabled: entry.current},
                `${entry.date} · ${tail(entry.run)}`))) :
            nav.assessmentDate ? action("assessment", `View assessment · ${nav.assessmentDate.slice(0, 10)}`) : null,
        nav.canReturn ? action("migration", "Back to migration") : null,
        nav.error ? banner("warn", nav.error) : null);
}

function assessmentView(env) {
    if (!env.planning) return banner("warn", "Assessment inventory unavailable.", label(env.assessment.assessment_reason));
    const {estate, planning: plan, excluded, excludedSources} = contentScope(env.planning, analysisState.includePlatform);
    const books = plan.workbooks;
    const included = new Set(books.map(book => book.luid));
    const fullSite = estate === plan;
    const scope = excluded || excludedSources ? h("div", {class: "planning-scope"},
        h("span", {}, fullSite ? "All site content" : "Business content",
            h("small", {}, ` · ${excluded} ${excluded === 1 ? "workbook" : "workbooks"} and ${excludedSources} data ${excludedSources === 1 ? "source" : "sources"} ${fullSite ? "included" : "excluded"}`)),
        h("label", {}, h("input", {type: "checkbox", checked: analysisState.includePlatform, onchange: event => {
            analysisState.includePlatform = event.target.checked;
            render();
            root.querySelector(".planning-scope input")?.focus({preventScroll: true});
        }}), "Include platform and sample content")) : null;
    const incomplete = env.assessment.assessment === "degraded_primary";
    const cuts = incomplete ? [] : usageCuts(plan);
    const index = projectIndex(estate);
    const inventory = inventoryProjects(index, estate.workbooks);
    const projectNames = projectLabels({...estate, project_tree: index.items});
    const bookName = displayNames(estate.workbooks, projectNames);
    const sourceName = displayNames(estate.datasources, projectNames);
    const projectOf = (item, fallback = "Project unknown") => projectNames.get(item.project_luid) || item.project || fallback;
    if (current.canPlan) migration = migrationPlan(h, current, estate, {
        bookName, sourceName, projectOf, inventory, included, includedSources: new Set(plan.datasources.map(s => s.luid)),
        percent, api, elapsed,
        openRun: (target, previous) => {
            planReturn = {assessment: current.run, target, ...previous, site: env.site_context.site_key, date: env.planning.assessed_at};
            run(() => api("/api/select", {run: target}));
        },
    });
    const sources = estate.datasources.filter(s => s.consumers.length).sort((a, b) => b.consumers.length - a.consumers.length);
    const projects = [...new Set(books.map(b => b.project_luid).filter(Boolean))]
        .map(id => [id, projectNames.get(id) || id]).sort((a,b) => a[1].localeCompare(b[1]));
    const tiers = new Map();
    for (const b of books) if (b.tier) tiers.set(b.tier, (tiers.get(b.tier) ?? 0) + 1);
    const controls = h("div", { class: "filters" });
    const list = h("div", { class: "books" });
    const count = h("span", { class: "muted" });
    const exportResult = h("div", {class: "muted", role: "status"});
    const selectAll = migration ? h("div", {class: "plan-select-all"}) : null;
    const indices = new Map(estate.workbooks.map((book, i) => [book, i]));
    let shown = [];
    const exportButton = h("button", { type: "button", title: "Save visible workbooks to this private session", onclick: async () => {
        exportButton.disabled = true;
        try {
            const result = await api("/api/export", { generation: current.generation, run: current.run, indices: shown.map(b => indices.get(b)) });
            exportResult.textContent = result.error || `Private CSV · ${result.count} workbooks · ${result.path}`;
        } catch (error) {
            exportResult.textContent = `Export failed. ${error.message}`;
        } finally {
            exportButton.disabled = !shown.length;
        }
    }}, "Export CSV");
    const fields = [["project", "Project"], ["name", "Workbook"], ["views_lifetime", "Lifetime views"],
        ["complexity", "Complexity"], ["tier", "Proposed tier"]];
    const numeric = field => field === "views_lifetime" || field === "complexity";
    const thenBy = h("select", { "aria-label": "Then by", title: "Break ties or Shift-click a second heading",
        onchange: () => {
            const [field, direction] = thenBy.value.split(":");
            bookOrder = field ? [bookOrder[0], {field, descending: direction === "desc"}] : [bookOrder[0]];
            updateSortControls();
            redraw();
        } });
    function updateSortControls() {
        const [primary, secondary] = bookOrder;
        thenBy.replaceChildren(h("option", {value: ""}, secondary ? "Clear second sort" : "Then by…"));
        for (const [i, [field, text]] of fields.entries()) {
            const first = primary.field === field;
            const key = first ? primary : secondary?.field === field ? secondary : null;
            const button = sortButtons[i];
            const priority = secondary ? first ? "¹" : "²" : "";
            button.textContent = text + (key ? ` ${priority}${key.descending ? "↓" : "↑"}` : "");
            button.setAttribute("aria-label", `Sort by ${text}` + (key ?
                `, ${first ? "primary" : "secondary"}, ${key.descending ? "descending" : "ascending"}` : ""));
            if (!first) {
                for (const desc of [numeric(field), !numeric(field)]) {
                    thenBy.append(h("option", {value: `${field}:${desc ? "desc" : "asc"}`}, `${text} ${desc ? "↓" : "↑"}`));
                }
            }
        }
        thenBy.value = secondary ? `${secondary.field}:${secondary.descending ? "desc" : "asc"}` : "";
    }
    const sortButtons = fields.map(([field, text]) =>
        h("button", {type: "button", class: `sort-${field}`, title: "Click to sort · Shift-click to sort within ties", onclick: event => {
            const [primary, secondary] = bookOrder;
            if (primary.field === field) bookOrder = [{field, descending: !primary.descending}, ...bookOrder.slice(1)];
            else if (event.shiftKey) bookOrder = [primary, {field, descending: secondary?.field === field ? !secondary.descending : numeric(field)}];
            else bookOrder = [{field, descending: numeric(field)}];
            updateSortControls();
            redraw();
        }}, text));
    const columns = h("div", {class: "columns"}, selectAll, sortButtons);
    updateSortControls();
    const filtersLabel = h("button", { type: "button", class: "advanced", "aria-expanded": "false",
        "aria-controls": "planning-options", onclick: () => {
            options.hidden = !options.hidden;
            filtersLabel.setAttribute("aria-expanded", String(!options.hidden));
        } });
    function resetFilters() {
        Object.assign(planFilters, emptyPlan);
        bookOrder = defaultOrder;
        render();
    }
    const reset = h("button", { type: "button", class: "clear", onclick: resetFilters }, "Reset");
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
        const uncertain = b.contentType === "Business" && (plan.tiers_provisional || plan.sparse);
        const { top, parent, path, showPath, identifier } = inventory.get(b);
        return h("details", { class: "book", id: `workbook-${indices.get(b)}` },
            h("summary", {},
                h("span", {class: showPath ? "book-project full-path" : "book-project", title: path ?? parent},
                    showPath ? (path ?? parent) : [top ? h("small", {}, top) : null, h("span", {}, parent)]),
                h("span", {class: "book-name", title: bookName(b)}, show(b.name), identifier ? h("small", {}, identifier) : null),
                b.views_lifetime == null ? h("span", { class: "volume" }, "Unknown") :
                h("span", { class: "volume" }, h("span", {class: "track", "aria-hidden": "true"},
                    h("span", {style: `width:${100 * b.views_lifetime / maxViews}%`})),
                    `${b.views_lifetime.toLocaleString()}`, h("span", {class: "compact"}, " views")),
                h("span", {class: "score"}, h("span", {class: "compact"}, "Score: "), complexity, scoreMark(b)),
                h("span", {class: "tier"}, h("span", {class: "compact"}, "Tier: "), label(b.tier), uncertain ? " (unproven)" : "")),
            bookDetails(b));
    }
    function bookDetails(b) {
        const refs = references.get(b.luid);
        const {parent, path} = inventory.get(b);
        return [
            h("p", {}, b.contentType !== "Business" ? b.tier_reason :
                plan.tiers_provisional || plan.sparse ? "Incomplete signals. Do not rely on the proposed tier." :
                    `${fullSite ? "" : "Original site recommendation: "}${b.tier_reason}`),
            h("dl", {}, [
                ["Project path", path ?? `Path unknown · ${parent}`],
                ["Workbook ID", b.luid], ["Data sources", providers.get(b.luid)?.join(", ") || "No confirmed links"],
                ...(refs ? [["Unresolved", h("div", {class: "references"}, refs.map((ref, i) =>
                    h("button", {type: "button", onclick: () => analysis.openReference(ref)},
                        `${ref.name || "Unnamed data source"}${refs.length > 1 ? ` (${i + 1})` : ""} → Lineage`)))]] : []),
                ["Cumulative usage", !included.has(b.luid) ? "Outside the current planning scope" :
                    b.cumulative_share == null ? "Unknown" : `${percent(b.cumulative_share)} at rank ${b.rank}`],
                ["Sheets / dashboards", `${show(b.sheets)} / ${show(b.dashboards)}`],
                ["Calculations", `${show(b.calcs)} total · ${show(b.lods)} LOD · ${show(b.table_calcs)} table`],
                ["Other signals", plan.degraded ? "Incomplete listings" : `${show(b.subscriptions)} subscriptions · ${show(b.alerts)} alerts · ${show(b.custom_views)} custom views`],
            ].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]))];
    }
    function redraw() {
        for (const [button, field, value] of buttons) {
            const active = planFilters[field] === value;
            button.setAttribute("aria-pressed", String(active));
        }
        const { min, max } = planFilters;
        const advanced = ["tier", "source", "project", "min", "max"].filter(k => planFilters[k] !== "").length;
        filtersLabel.textContent = advanced ? `Filters (${advanced})` : "Filters";
        reset.hidden = !Object.values(planFilters).some(Boolean) && bookOrder.length === 1 &&
            bookOrder[0].field === "views_lifetime" && bookOrder[0].descending;
        const invalid = (min !== "" && max !== "" && Number(min) > Number(max)) || controls.querySelector(":invalid");
        shown = invalid ? [] : sortBooks(selectBooks({...plan, datasources: sources}, planFilters, projectNames), bookOrder, projectNames);
        const { views, share, unknown, ambiguous } = selectionSummary(plan, shown);
        count.textContent = invalid ? "Invalid range" : [
            `${shown.length} of ${books.length} workbooks`,
            share != null && !incomplete ? `${percent(share)} of lifetime views` :
                views == null ? "Views unknown" : `${views.toLocaleString()} known views`,
            unknown ? `${unknown} with unknown views` : null,
            `${ambiguous} ambiguous ${ambiguous === 1 ? "reference" : "references"}`,
        ].filter(Boolean).join(" · ");
        exportButton.disabled = !shown.length;
        if (migration) selectAll.replaceChildren(migration.selectAll(shown));
        exportResult.textContent = "";
        rows.clear();
        list.replaceChildren(...shown.map(book => {
            const row = bookRow(book);
            rows.set(book, row);
            return migration ? h("div", {class: "book-row"}, migration.checkbox(book), row) : row;
        }));
        if (!shown.length) list.append(h("p", { class: "empty" }, invalid ? "Check the minimum and maximum complexity." : "No matching workbooks. Reset the filters to see all."));
        const source = sources.find(s => s.luid === planFilters.source);
        const cut = cuts.find(c => c.target === planFilters.coverage);
        activeFilters.textContent = [
            cut && `Top ${cut.rank} by lifetime views`,
            planFilters.project && `Project: ${projectNames.get(planFilters.project) || planFilters.project}`,
            source && `Data source: ${sourceName(source)}`, planFilters.tier && `Tier: ${label(planFilters.tier)}`,
            min !== "" && `Score ≥ ${min}`, max !== "" && `Score ≤ ${max}`,
        ].filter(Boolean).join(" · ");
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
    const sourceSelect = control("source", "All data sources", sources.flatMap(s => {
        const linked = s.consumers.filter(id => included.has(id)).length;
        return linked ? [[s.luid, `${sourceName(s)} (${linked})`]] : [];
    }));
    const projectSelect = control("project", "All projects", projects);
    controls.append(
        projectSelect,
        sourceSelect,
        h("label", {class: "range"}, "Complexity", control("min", "Min complexity"), "–", control("max", "Max complexity")));
    const tierBar = h("div", { class: "chips" }, h("strong", {}, "Proposed tiers"),
        [...tiers].map(([tier, n]) => toggle("tier", tier, `${label(tier)} · ${n}`)));
    const options = h("div", {class: "options", id: "planning-options", hidden: true}, controls, tierBar);
    function openBook(book) {
        if (!included.has(book.luid)) {
            analysisState.includePlatform = true;
            Object.assign(planFilters, emptyPlan);
            render();
            reveal(document.getElementById(`workbook-${indices.get(book)}`));
            return;
        }
        if (!rows.has(book)) {
            Object.assign(planFilters, emptyPlan);
            for (const input of [search, ...controls.querySelectorAll("input, select")]) input.value = "";
            redraw();
        }
        reveal(rows.get(book));
    }
    function reveal(row) {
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
    function inspectInUsage(field, id) {
        Object.assign(planFilters, emptyPlan);
        const source = field === "source" && sources.find(s => s.luid === id);
        if (!fullSite && (source && source.consumers.some(key => !included.has(key)) ||
            field === "project" && estate.workbooks.some(b => b.project_luid === id && !included.has(b.luid)))) {
            analysisState.includePlatform = true;
            analysisState.view = "Usage";
            planFilters[field] = id;
            render();
            root.querySelector(".workbook-inventory").scrollIntoView({block: "start"});
            return;
        }
        for (const input of [search, ...controls.querySelectorAll("input, select")]) input.value = "";
        if (field === "project") planFilters.project = projectSelect.value = id;
        if (field === "source") planFilters.source = sourceSelect.value = id;
        redraw();
        analysis.showUsage();
        if (field === "workbook") openBook(estate.workbooks.find(book => book.luid === id));
        else inventorySection.scrollIntoView({block: "start"});
    }
    const explorer = model => projectBrowser(h, index, model, sourceName, inspectInUsage, bookDetails, migration);
    const inventorySection = h("section", {class: "workbook-inventory", "aria-label": "Workbook inventory"},
        fullSite ? h("p", {class: "totals"}, `Whole site: ${estate.published_views ?? "Unknown"} published views · ${estate.datasources.length} data sources · ${estate.projects} projects`) : null,
        h("div", { class: "toolbar" }, search, filtersLabel, reset, options),
        activeFilters,
        books.some(b => b.complexity_understated && b.complexity != null) ?
            h("p", { id: "score-note", class: "muted" }, "* Workbook scores exclude calculations in published data sources.") : null,
        h("div", {class: "selection-summary"}, count, thenBy, current.canExport ? exportButton : null),
        exportResult, columns,
        list,
        h("p", { class: "muted" }, "Zero views do not prove disuse. Tiers are suggestions, not approvals."));
    analysisState.view ??= "Assessment";
    const analysis = analysisPanel(h, env, analysisState, {
        focusSource: id => inspectInUsage("source", id), openBook, bookName, sourceName, projectOf, cuts, coverage, percent, scoreMark,
        resetFilters, estate, planning: plan, scope,
        review: current.navigation?.review, index, explorer, inventory: inventorySection, migration,
        planPath: showAssessment => breadcrumb([["Assessment", showAssessment], ["Migration plan"]]),
    });
    redraw();
    return h("section", { class: "assessment" },
        plan.degraded ? banner("warn", plan.degraded_secondary ? "Incomplete supporting data." : "Partial listings.",
            "Counts reflect observations only. Missing data is not zero.") : null,
        analysis.element, inventorySection);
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

function batchDiagnostics(env, problems) {
    return h("details", {class: "context batch-diagnostics"},
        h("summary", {}, "Technical details"),
        h("p", {class: "muted"}, `Scope: ${scopeText(env)} · Certification: ${label(env.current_certification).toLowerCase()}`),
        h("ul", {class: "plain"},
            problems.failed.map(f => h("li", {}, `Phase: ${label(f.phase)} · ${label(f.status)}`)),
            problems.findings.map(findingItem)));
}

function emptyBatch(view, problems) {
    const env = view.snapshot.envelope;
    const missing = problems.findings.some(f => f.source === "bundle/report.json" && f.reason === "missing");
    const target = assessmentTarget(view, planReturn);
    const later = target?.latest && target.latest !== view.run ? target.latest : null;
    const tab = view.canOpenPlan || target?.assessment ? "Migration plan" : "Assessment";
    const go = later ? () => {
        planReturn = {...target, target: later, latest: null};
        run(() => api("/api/select", {run: later}));
    } : target ? () => goUp(view, target, tab) : () => { showPicker(true); runsButton.focus(); };
    const number = /^(\d+)-/.exec(tail(later))?.[1];
    return h("section", {class: "batch-empty"},
        h("h2", {}, missing ? "Conversion results unavailable" : "No workbooks to show"),
        h("p", {}, missing && later ? `This attempt has no saved conversion report. There’s a newer attempt for ${target.workbook}.` :
            missing ? "Migration Cockpit couldn’t find the report that lists which workbooks were converted." :
            env.inventory_scope === "unestablished" ? "Migration Cockpit couldn’t verify the contents of this batch." :
                "This batch has no recorded workbooks or data sources."),
        h("button", {type: "button", class: "guide-link", onclick: go},
            later ? `Open newer attempt${number ? ` #${number}` : ""} →` : target ? `View ${tab.toLowerCase()} →` : "Browse saved work →"),
        batchDiagnostics(env, problems));
}

function captureFrame(content) {
    const spinner = h("span", {class: "scan-spinner", "aria-hidden": "true"});
    const text = h("span", {});
    const notice = h("div", {class: "capture-feedback", role: "status"}, spinner, text);
    return {
        element: h("div", {class: "capture-frame"}, content, notice),
        feedback(busy, message) {
            content.setAttribute("aria-busy", String(busy));
            spinner.hidden = !busy;
            text.textContent = message;
            notice.hidden = !message;
        },
    };
}

function workbookFiles(unit, heading) {
    const generation = current.generation;
    const views = unit.tableauViews ?? [];
    if (!unit.canOpenPackage && !views.length) return null;
    const section = h("section", {class: "workbook-files"});
    const error = h("p", {class: "muted", role: "status"});
    if (unit.canOpenPackage) {
        const open = h("button", {type: "button", class: "plan-primary folder-action", onclick: async () => {
            open.disabled = true;
            error.textContent = "";
            try {
                await api("/api/artifact", {generation, unit: unit.id, action: "folder", digest: null});
            } catch {
                error.textContent = "Couldn’t open the package folder. Refresh to check the saved files.";
            } finally {
                open.disabled = false;
            }
        }}, "Open package folder");
        heading.append(open);
        section.append(error);
    }
    if (!views.length) return section;
    let position = 0, url, requestId = 0;
    const title = h("strong", {}, "Tableau reference");
    const counter = h("span", {class: "muted"});
    const image = h("img", {});
    const viewer = h("dialog", {class: "capture-dialog", "aria-label": "Tableau reference"});
    const enlarge = h("button", {type: "button", class: "capture-image", disabled: true,
        "aria-label": "Enlarge Tableau reference", title: "Enlarge Tableau reference"}, image);
    const full = h("img", {});
    const pick = h("select", {"aria-label": "Captured Tableau view", onchange: () => load(pick.selectedIndex)},
        views.map((view, i) => h("option", {value: String(i)}, `${view.name} · ${view.kind}`)));
    const move = (direction, text, name) => h("button", {type: "button", "aria-label": name,
        onclick: () => load((position + direction + views.length) % views.length)}, text);
    const controls = h("div", {class: "capture-controls"}, views.length > 1 ? move(-1, "‹", "Previous view") : null,
        pick, views.length > 1 ? move(1, "›", "Next view") : null);
    const header = h("div", {class: "capture-heading"}, title, counter);
    const inlineFrame = captureFrame(enlarge);
    const fullFrame = captureFrame(full);
    const preview = h("div", {class: "capture-preview"}, header, controls, inlineFrame.element);
    const close = h("button", {type: "button", onclick: () => viewer.close()}, "Close");
    viewer.append(close, fullFrame.element);
    viewer.addEventListener("close", () => {
        preview.prepend(header, controls);
        preview.style.minHeight = "";
        enlarge.focus({preventScroll: true});
    });
    viewer.addEventListener("keydown", event => {
        if (event.target === pick || views.length < 2) return;
        if (event.key === "ArrowRight") controls.lastElementChild.click();
        if (event.key === "ArrowLeft") controls.firstElementChild.click();
    });
    enlarge.addEventListener("click", () => {
        // Moving the controls into the dialog must not shorten a scrolled page.
        preview.style.minHeight = `${preview.offsetHeight}px`;
        viewer.prepend(header, controls);
        viewer.showModal();
    });
    function release() {
        if (url) URL.revokeObjectURL(url);
        url = null;
    }
    function feedback(busy, message) {
        inlineFrame.feedback(busy, message);
        fullFrame.feedback(busy, message);
    }
    async function load(index) {
        const mine = ++requestId;
        position = pick.selectedIndex = index;
        const {digest, name} = views[index];
        counter.textContent = `${index + 1} of ${views.length}`;
        enlarge.disabled = true;
        feedback(true, "Loading preview…");
        image.style.visibility = full.style.visibility = "hidden";
        try {
            const blob = await api("/api/artifact", {generation, unit: unit.id, action: "image", digest}, true);
            if (mine !== requestId || !section.isConnected) return;
            release();
            url = URL.createObjectURL(blob);
            image.alt = full.alt = `Tableau: ${name}`;
            image.src = full.src = url;
            await Promise.all([image.decode(), full.decode()]);
            if (mine !== requestId) return;
            feedback(false, "");
            enlarge.disabled = false;
            image.style.visibility = full.style.visibility = "visible";
        } catch {
            if (mine === requestId) feedback(false, "Image unavailable. Refresh the run.");
        }
    }
    section.append(preview, viewer);
    const observer = new MutationObserver(() => {
        if (section.isConnected) return;
        observer.disconnect();
        requestId++;
        release();
    });
    observer.observe(root, {childList:true, subtree:true});
    void load(0);
    return section;
}

function detail(env, u, unitName, single = false) {
    const pkg = u.package;
    const {findings: related, action} = unitEvidence(env, u);
    const facts = [["Kind", label(u.kind)], ["Scope", label(u.scope)], ["Recorded stage", label(u.stage)], ["Last unit update", "Not provided"], ["Working copy", show(u.generated_working_copy)], ["Handover", show(u.handover)], ["Package", pkg ? "associated (inventory only)" : "none recorded"]];
    if (pkg) facts.push(["Integrity", label(pkg.integrity_status)], ["Binding", label(pkg.binding_state)], ["Reference", label(pkg.reference?.status)],
        ["Model / report readiness", "Not established by packaging"], ["Current certification", show(u.current_certification)]);
    const summary = h("div", {class: "workbook-heading"},
        h("div", {}, h("h2", {}, show(unitName(u))),
            h("span", {class: "muted"}, u.stage === "packaged" ? "Package recorded" :
                u.stage === "converted" ? "Power BI project created" : label(u.stage))));
    const files = workbookFiles(u, summary);
    return h("aside", { class: single ? "drawer single-workbook" : "drawer", "aria-label": u.kind === "datasource" ? "Data source details" : "Workbook details" },
        summary,
        !single && action?.headline ? h("div", { class: "next" }, h("span", { class: "tag" }, "Next"), bindingHeadline(action)) : null,
        files,
        env.artifact_error ? banner("warn", "Some workbook files could not be verified.") : null,
        reviewPanel(env.reviews?.[pkg?.relative_path]),
        h("details", {class:"context"}, h("summary", {}, "Evidence & sources"),
            related.length ? h("ul", { class: "plain" }, related.map(findingItem)) : null,
            h("dl", {}, facts.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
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
    const noun = kinds.length > 1 ? "items" : kinds[0] === "workbook" ? "workbooks" : kinds[0] === "datasource" ? "data sources" : "items";
    const search = h("input", { type: "search", "aria-label": `Search ${noun}`, placeholder: `Search ${noun}`, value: filters.q });
    search.addEventListener("input", () => {
        filters.q = search.value;
        redraw();
        if (selected && !list.querySelector('[aria-pressed="true"]')) {
            selected = null;
            const split = search.closest(".split");
            split.querySelector(".drawer")?.remove();
            split.classList.remove("has-detail");
            root.querySelector(".atlas-path")?.replaceWith(batchPath(current));
        }
    });
    const list = h("ul", { class: "units" });
    const count = h("p", { class: "muted" });
    const redraw = () => {
        const qq = filters.q.toLowerCase();
        const shown = rows.filter((u) => !qq || `${unitName(u)} ${u.unit} ${u.id}`.toLowerCase().includes(qq));
        count.textContent = env.inventory_scope === "unestablished"
            ? `${shown.length} of ${units.length} recorded ${noun} · batch total unknown`
            : `${shown.length} of ${units.length} ${noun}`;
        list.replaceChildren(...shown.map((u) => h("li", {}, h("button", { type: "button", class: "unit", "aria-pressed": String(selected === u), onclick: () => { selected = u; render(); } },
            h("span", { class: "name" }, show(unitName(u))), kinds.length > 1 ? chip(label(u.kind)) : null, chip(label(u.stage)),
            env.reviews?.[u.package?.relative_path] ? chip(`Review: ${label(env.reviews[u.package.relative_path].state)}`) : null))));
        if (!shown.length) list.append(h("li", { class: "muted" }, `No ${noun} match these filters.`));
    };
    redraw();
    return h("section", { class: "units-pane" }, h("div", { class: "row" }, search), h("div", { class: "chips" }, kinds.length > 1 ? kinds.map(kindBtn) : null), count, list);
}

function tokenGuide(autoplay) {
    const image = h("div", {class: "token-animation"});
    const autoStart = autoplay && !matchMedia("(prefers-reduced-motion: reduce)").matches;
    let mediaUrl;
    function clearMedia() {
        image.querySelector("video")?.pause();
        image.replaceChildren();
        if (mediaUrl) URL.revokeObjectURL(mediaUrl);
        mediaUrl = null;
    }
    const observer = new MutationObserver(() => {
        if (image.isConnected) return;
        observer.disconnect();
        clearMedia();
    });
    observer.observe(root, {childList: true});
    async function animate(preferVideo = true) {
        clearMedia();
        try {
            const video = document.createElement("video");
            const useVideo = preferVideo && video.canPlayType("video/mp4");
            const response = await fetch(useVideo ? "/api/token-video" : "/api/token-guide", {headers: {"x-panel-key": key}});
            if (!response.ok) throw new Error("Guide unavailable");
            const data = await response.blob();
            if (!image.isConnected) return;
            mediaUrl = URL.createObjectURL(data);
            const description = "Tableau profile menu, My Account Settings and the Personal Access Tokens form.";
            if (data.type === "video/mp4") {
                video.setAttribute("aria-label", description);
                video.onerror = () => {
                    if (image.isConnected) void animate(false);
                };
                Object.assign(video, {muted: true, loop: true, controls: true, playsInline: true, autoplay: autoStart, src: mediaUrl});
                image.append(video, h("small", {class: "muted"}, "Tableau Cloud · Example final dialog"));
            } else {
                const play = () => image.replaceChildren(h("img", {src: mediaUrl, alt: description, onerror: () => {
                    image.textContent = "Animation unavailable. Follow the instructions below.";
                }}));
                if (autoStart) play();
                else image.append(h("button", {type: "button", class: "guide-link", onclick: play}, "Play walkthrough"));
            }
        } catch {
            image.textContent = "Animation unavailable. Follow the instructions below.";
        }
    }
    void animate();
    return h("div", {class: "token-guide"},
        h("h3", {}, "Create a Tableau token"),
        h("div", {class: "guide-location"}, "Profile → My Account Settings"),
        image,
        h("p", {}, "Scroll past Connected Clients to ", h("strong", {}, "Personal Access Tokens"),
            ". Name your token and select ", h("strong", {}, "Create Token"), "."),
        h("p", {}, "Select ", h("strong", {}, "Copy Secret"), " and paste it into ", h("strong", {}, "Token secret"),
            " here. Tableau only shows the secret once."));
}

function settingsForm(view) {
    const previous = root.querySelector(".connection-form")?.elements;
    const field = (name, props) => h("input", {name, value: previous?.namedItem(name)?.value ?? "", ...props});
    const replace = !!view.setup?.saved;
    const server = field("server", {type: "url", required: true, maxLength: 265, placeholder: "https://10ay.online.tableau.com"});
    const site = field("site", {type: "text", maxLength: 255, placeholder: "Site URL name"});
    if (view.setup?.server) {
        server.value = view.setup.server;
        site.value = view.setup.site;
    }
    const tokenName = field("tokenName", {type: "text", required: true, maxLength: 128, placeholder: "Migration Cockpit"});
    const secret = h("input", {type: "password", required: true, autocomplete: "off", spellcheck: false,
        maxLength: 2048, placeholder: "Paste the secret from Tableau"});
    const problem = h("div", {class: "muted", role: "alert"});
    const create = () => {
        const url = server.value.trim().replace(/\/$/, "");
        const slug = site.value.trim();
        const name = tokenName.value.trim();
        if (!/^https:\/\/[a-z0-9.-]+(:\d{1,5})?$/i.test(url)) return "Enter the HTTPS server only, without a path.";
        if (/\.online\.tableau\.com(:\d+)?$/i.test(url) && !slug) return "Tableau Cloud requires a site URL name.";
        if (!/^[a-zA-Z0-9_-]{0,100}$/.test(slug)) return "Use the site URL name after /site/. Migration Cockpit supports up to 100 letters (A-Z), digits, underscores or hyphens.";
        if (!/^[\p{L}\p{N}_.][\p{L}\p{N} ._-]*$/u.test(name)) return "Use a token name such as Migration Cockpit.";
        if (!/^[!-~]+$/.test(secret.value) || [url, slug, name].some(v => v.includes(secret.value)))
            return "Check that you copied the secret, not its name.";
        run(() => {
            const request = api("/api/connection", {generation: view.generation, server: url, site: slug, tokenName: name,
                secret: secret.value, replace});
            secret.value = "";
            return request;
        });
        return "";
    };
    return h("form", {class: "connection-form", autocomplete: "off", onsubmit: e => {
        e.preventDefault();
        problem.textContent = create();
    }},
    h("h3", {}, replace ? "Replace this connection" : "Connect this site"),
    h("label", {}, "Tableau server", server),
    h("label", {}, "Site URL name", site, h("small", {}, "After /site/. Leave blank only for Tableau Server’s default site.")),
    h("label", {}, "Token name", tokenName),
    h("label", {}, "Token secret", secret),
    h("p", {}, "Stored in Windows Credential Manager. Never paste the secret in chat."),
    replace ? h("label", {class: "replace-connection"},
        h("input", {type: "checkbox", required: true}), "Replace the saved connection for this workspace") : null,
    problem, h("button", {type: "submit", class: "guide-primary"}, "Save connection"));
}

const scanStages = [
    ["preflight", "Local tools", "Checking local tools", "Migration Cockpit checks that this computer has the tools it needs before contacting Tableau."],
    ["survey", "Data source links", "Connecting to Tableau", "Signing in and looking for workbooks and published data sources you can access."],
    ["assessment", "Inventory and access", "Reading the site inventory", "Collecting project folders, workbook usage and access rules."],
    ["admin_insights", "Activity history", "Checking activity history", "Looking for additional usage data in Tableau Admin Insights. Some sites don’t provide it."],
];
const scanActivities = {
    listingBooks: ["Finding workbooks", "Listing the workbooks available to your Tableau account."],
    listingSources: ["Finding data sources", "Looking up published data sources before matching them to workbooks."],
    connections: ["Tracing workbook connections", "Checking which workbooks rely on shared Tableau data sources.", "Workbook"],
    workbooks: ["Reading workbook details", "Collecting workbook names, sizes and project locations."],
    views: ["Reading view counts", "Looking up how often people have opened each Tableau view."],
    datasources: ["Reading data source details", "Checking which data sources are published on the site."],
    projects: ["Mapping project folders", "Finding projects and their parent folders."],
    groups: ["Finding user groups", "Looking up the groups used to grant access."],
    flows: ["Finding Tableau flows", "Checking the site for published data preparation flows."],
    members: ["Reading group membership", "Checking the size of each group used for access.", "Groups checked"],
    subscriptions: ["Reading subscriptions", "Checking for scheduled deliveries that view counts can miss."],
    alerts: ["Reading alerts", "Looking for views that people rely on for notifications."],
    custom_views: ["Finding custom views", "Looking for saved versions of Tableau views."],
    structure: ["Inspecting workbook structure", "Tableau is returning details about sheets, dashboards and calculations."],
    projectAccess: ["Checking project permissions", "Reading access rules for each project. Some workbooks inherit these rules.", "Projects checked"],
    workbookAccess: ["Checking workbook permissions", "Reviewing workbooks that can have their own access rules.", "Workbooks checked"],
    writing: ["Preparing your assessment", "Calculating complexity and saving the results locally."],
    retry: ["Waiting to retry Tableau", "A request didn’t complete. Migration Cockpit will retry it automatically."],
};

const elapsed = ms => {
    const seconds = Math.max(0, Math.floor(ms / 1000));
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
};

const updateAge = silence => silence >= 30000 ? `Waiting for an update · ${elapsed(silence)} since last report` :
    silence < 2000 ? "Just updated" : `Last update ${Math.floor(silence / 1000)}s ago`;

// Keep the same elements throughout a scan so incoming counts don't reset the animation or focus.
function scanProgress(job, timing) {
    const clock = h("span", {class: "scan-clock", "aria-live": "off"});
    const last = h("span", {class: "muted", "aria-live": "off"});
    const heading = h("h2", {"aria-live": "polite"});
    const explanation = h("p", {});
    const detail = h("strong", {});
    const estimate = h("span", {class: "scan-estimate"});
    const fill = h("span", {});
    const meter = h("div", {class: "scan-meter", role: "progressbar", "aria-labelledby": "scan-task"}, fill);
    heading.id = "scan-task";
    const counts = h("div", {class: "scan-counts"});
    const steps = h("ul", {class: "scan-steps"}, scanStages.map(([, name]) =>
        h("li", {}, h("span", {}, name), h("small", {}))));
    const section = h("section", {class: "welcome"},
        h("div", {class: "scan-status"}, h("span", {class: "site-label"}, h("strong", {}, job.site || "Default site"),
            h("small", {}, job.server)), clock),
        h("div", {class: "scan-grid"},
            h("div", {class: "scan-task"}, h("div", {class: "scan-title"}, h("span", {class: "scan-spinner", "aria-hidden": "true"}), heading),
                explanation, meter, h("div", {class: "scan-readout"}, detail, estimate, last)),
            steps),
        counts,
        h("p", {class: "scan-note"}, "Keep this panel open. Your assessment will appear here when the scan finishes."));
    let updated, previousTask, previousStage, previousCounts, remaining;
    function tick() {
        const now = Date.now();
        const silence = now - updated;
        clock.textContent = `Elapsed ${elapsed(now - job.started)}`;
        estimate.textContent = silence >= 30000 ? "" : remaining || "";
        last.textContent = updateAge(silence);
    }
    function update(next) {
        updated = next.updated ?? next.started;
        const stage = next.stages.length;
        const latest = next.stages.at(-1);
        const outcome = latest?.state;
        const failed = ["failed", "launch_failed", "interrupted"].includes(outcome);
        const skipHistory = latest?.stage === "assessment" && outcome === "cannot_establish";
        const task = failed ? "stopping" : skipHistory ? "partial" : next.activity?.activity ?? scanStages[stage]?.[0] ?? "opening";
        const [title, description, unit] = scanActivities[task] ?? (failed ?
            ["Finishing the scan", "A check stopped. Migration Cockpit is looking for any usable results."] :
            skipHistory ? ["Checking partial results", "The inventory was incomplete, so Migration Cockpit skipped activity history."] :
            scanStages[stage]?.slice(2) ?? ["Opening your assessment", "Reading the saved results and checking for gaps."]);
        const {current: position, total} = next.activity ?? {};
        remaining = total ? taskRemaining(next.activity, next.sample, updated) : !failed && stage < 3 ? timing : null;
        if (task !== previousTask) {
            heading.textContent = title;
            explanation.textContent = description;
            previousTask = task;
        }
        meter.classList.toggle("indeterminate", !total);
        if (total) {
            const done = task === "connections" ? position - 1 : position;
            detail.textContent = `${unit} ${position.toLocaleString()} of ${total.toLocaleString()}`;
            fill.style.width = `${done / total * 100}%`;
            meter.setAttribute("aria-valuemax", total);
            meter.setAttribute("aria-valuenow", done);
            meter.setAttribute("aria-valuetext", detail.textContent);
        } else {
            detail.textContent = "";
            fill.style.removeProperty("width");
            for (const key of ["aria-valuemax", "aria-valuenow", "aria-valuetext"]) meter.removeAttribute(key);
        }
        if (previousStage !== stage) {
            for (const [i, row] of [...steps.children].entries()) {
                const event = next.stages[i];
                row.className = event ? event.state === "ok" ? "finished" : "issue" :
                    i === stage && !failed && !skipHistory ? "current" : "";
                row.lastElementChild.textContent = event ? event.state === "ok" ? "Done" :
                    event.state === "cannot_establish" ? "Incomplete" : "Stopped" :
                    skipHistory || failed ? "Skipped" : row.className ? "In progress" : "Pending";
            }
            previousStage = stage;
        }
        const inventory = Object.entries(next.inventory ?? {});
        if (previousCounts !== inventory.length) {
            counts.replaceChildren(...inventory.map(([name, n]) => h("span", {},
                h("strong", {}, n.toLocaleString()), ` ${name === "datasources" ? "data sources" : name}`)));
            previousCounts = inventory.length;
        }
        tick();
    }
    const timer = setInterval(tick, 1000);
    return {section, update, stop: () => clearInterval(timer)};
}
let progressDisplay;

function assessmentStart(view) {
    const job = view.setup;
    const timing = inventoryTiming(view.library);
    const change = h("details", {class: "saved-site", ontoggle: () => {
        if (change.open) {
            change.append(h("div", {class: "setup-help"}, h("div", {class: "setup-columns"}, tokenGuide(false), settingsForm(view))));
        } else {
            change.querySelector(".setup-help")?.remove();
        }
    }}, h("summary", {},
        h("span", {class: "site-label"}, h("strong", {}, job.site || "Default site"), h("small", {}, job.server)),
        h("span", {class: "site-edit"}, "Change connection")));
    const start = h("button", {type: "button", class: "guide-primary",
        onclick: () => run(() => api("/api/assess", {generation: view.generation}))}, "Assess entire site");
    return h("section", {class: "welcome"},
        change,
        h("div", {class: "scan-intro"},
            h("div", {class: "scan-copy"},
                h("h2", {}, "Assess your Tableau site"),
                h("p", {}, "Find the most viewed workbooks and see which data sources they share. Migration Cockpit saves the results in Assessment history."),
                start,
                h("p", {class: "scan-scope"}, timing ? `${timing}. Activity history is checked afterward.` :
                    "Larger sites can take several minutes. Each project and eligible workbook needs a permission check."),
                h("p", {class: "scan-scope"}, "Reads metadata only. No workbooks are downloaded or migrated.")),
            document.getElementById("assessment-illustration").content.cloneNode(true)),
        h("p", {class: "scan-note"}, job.saved ? "Connection saved. " : "",
            "Migration Cockpit checks your sign-in when you start. If another task uses this token, signing in can interrupt it."));
}

function welcome(view) {
    const job = view?.setup;
    if (job?.checking) return h("p", {role: "status"}, "Reading local settings…");
    if (job?.server && !job.error) return assessmentStart(view);
    const needsSetup = !!view?.canAssess;
    const reasons = {
        invalid: "Check the server, site and token details. Your connection wasn’t saved.",
        vault: "Couldn’t access Windows Credential Manager. Check your Windows account and refresh before trying again.",
        unsafe: "Local settings or storage could not be used safely. Check your workspace setup.",
        target: job?.saved ? "The saved connection is no longer supported. Confirm its replacement to use a different connection." :
            "Use the HTTPS server address without a path, and put the site URL name in the site field.",
        changed: "Settings changed. Select Refresh to review the current site before starting.",
        locked: "This workspace is saving a connection or assessing a site. Wait for it to finish, then refresh.",
        unavailable: "Could not complete this step. Check Python, toolkit setup and access to the selected site.",
    };
    if (job?.started && job.error) {
        return h("section", {class: "welcome guide-start"},
            h("h2", {}, "Assessment stopped"),
            banner("warn", reasons[job.error] ?? reasons.unavailable, job.run ? `Run folder: ${job.run}` : null),
            h("button", {type: "button", class: "guide-primary",
                onclick: () => run(() => api("/api/setup", {generation: view.generation}))}, "Review connection"));
    }
    return h("section", {class: "welcome"},
        h("div", {class: "guide-start"},
            h("h2", {}, needsSetup ? "Set up Tableau access" : "Explore your Tableau site"),
            h("p", {}, needsSetup ? "Connect your site to see which workbooks people use and what they depend on." :
                "Find out which workbooks people use and what they depend on. An assessment doesn’t download workbooks or start a migration."),
            job?.error && job.error !== "configuration" ? banner("warn", reasons[job.error] ?? reasons.unavailable,
                job.run ? `Run folder: ${job.run}` : null) : null),
        needsSetup ? h("section", {class: "setup-help"}, h("div", {class: "setup-columns"}, tokenGuide(true), settingsForm(view))) :
            h("p", {}, "To start a new assessment, ask Copilot to assess your Tableau site without starting a migration."));
}

function render() {
    migration?.dispose();
    migration = null;
    analysisState.observer?.disconnect();
    analysisState.observer = null;
    const view = current;
    renderHeader(view);
    root.classList.toggle("scan-arrival", !!progressDisplay && !!view?.snapshot?.scan);
    if (view?.setup?.running) {
        if (!progressDisplay) {
            progressDisplay = scanProgress(view.setup, inventoryTiming(view.library));
            root.replaceChildren(progressDisplay.section);
        }
        progressDisplay.update(view.setup);
        return;
    }
    progressDisplay?.stop();
    progressDisplay = null;
    if (!view?.run) return root.replaceChildren(...[view?.notice || view?.library?.error ?
        banner("warn", view.notice || view.library.error) : null, welcome(view)].filter(Boolean));
    const snap = view.snapshot;
    if (!snap) return root.replaceChildren(banner("", view.busy ? "Reading run…" : "Not read yet."));
    if (snap.state === "error") return root.replaceChildren(batchPath(view), banner("warn", "Could not read this run.", snap.error));
    const env = snap.envelope;
    if (snap.mode === "migration") {
        reconcileFilters(env.units, filters);
        if (selected && ((filters.stage && filters.stage !== selected.stage) || (filters.kind && filters.kind !== selected.kind))) selected = null;
    }
    const out = [snap.mode === "assessment" ? null : batchPath(view)];
    if (view.notice) out.push(banner("warn", view.notice));
    if (snap.mode === "migration" && env.unscoped_packages?.length) {
        out.push(h("details", {class: "context", open: !snap.counts.total},
            h("summary", {}, `Retained packages without a unit association (${env.unscoped_packages.length})`),
            h("ul", {class: "plain"}, env.unscoped_packages.map(pkg => h("li", {}, unscopedPackageLabel(pkg))))));
    }
    if (snap.mode === "migration" && !snap.counts.total) {
        root.replaceChildren(...out.filter(Boolean), emptyBatch(view, problemList(env)));
        return;
    }
    const localLineage = lineageOnly(snap);
    if (snap.scan) {
        const text = snap.scan.partial ? "Partial assessment saved" : "Assessment saved";
        const links = env.planning.unresolved;
        out.push(h("div", {class: "scan-result", role: "status"},
            h("strong", {}, `${text} in ${elapsed(snap.scan.duration)}`),
            localLineage && links ? `${links} data source ${links === 1 ? "link needs" : "links need"} review` :
                snap.scan.partial ? "Only the available evidence is shown." : null));
    }
    if (snap.mode !== "migration" && snap.state === "partial" && !localLineage) out.push(banner("warn", "Some information is missing.",
        "Review the recorded problems before making a decision."));
    const p = problemList(env);
    if (!localLineage) out.push(nextAction(env));
    if (p.count && !localLineage && snap.mode !== "migration") {
        out.push(h("button", { type: "button", class: "chip btn problems has", "aria-expanded": String(showProblems),
            onclick: () => { showProblems = !showProblems; render(); } },
            `⚠ ${p.count} recorded problem${p.count > 1 ? "s" : ""} · ${showProblems ? "Hide" : "Inspect"}`),
            problemsPanel(p));
    }
    if (snap.mode === "assessment") {
        out.push(assessmentView(env));
    } else if (snap.mode === "refused") {
        out.push(banner("warn", "No units available.", "run_status refused or could not assess this path."));
    } else {
        const unitName = unitNames(env.units);
        out.push(h("div", {class: "muted"}, "Recorded artifacts only. Packaged does not mean validated or signed off."));
        if (snap.counts.total === 1) {
            out.push(detail(env, env.units[0], unitName, true));
        } else {
            out.push(stageBar(snap.counts.byStage));
            out.push(h("div", { class: `split ${selected ? "has-detail" : ""}` }, unitList(env, unitName, snap.counts.byKind), selected ? detail(env, selected, unitName) : null));
        }
    }
    if (snap.mode === "migration") out.push(batchDiagnostics(env, p), costPanel(view.run));
    root.replaceChildren(...out.filter(Boolean));
}

function visitKey(view) {
    const env = view?.snapshot?.envelope;
    return view?.snapshot?.mode === "assessment" && assessmentDate(env.planning?.assessed_at) ?
        JSON.stringify([view.run, env.site_context?.site_key, env.planning.assessed_at]) : null;
}

function resetRun(visit) {
    analysisState.view = visit?.view ?? null;
    analysisState.includePlatform = visit?.includePlatform ?? false;
    bookOrder = visit?.order ?? defaultOrder;
    filters.q = filters.stage = filters.kind = "";
    Object.assign(planFilters, emptyPlan, visit?.filters);
    showProblems = false;
    cost = null;
    selected = null;
}

let seq = 0;
let notified = -1;
async function run(call, destination, progress = "Reading local files…") {
    const mine = ++seq;
    const prevRun = current?.run;
    const previous = visitKey(current);
    if (previous) assessmentVisits.set(previous, {view: analysisState.view, includePlatform: analysisState.includePlatform,
        filters: {...planFilters}, order: bookOrder});
    root.inert = true;
    picker.inert = true;
    root.setAttribute("aria-busy", "true");
    document.getElementById("refresh").disabled = true;
    const loading = document.getElementById("reading");
    loading.lastChild.textContent = progress;
    const timer = setTimeout(() => { if (mine === seq) loading.hidden = false; }, 250);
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
    } finally {
        clearTimeout(timer);
        if (mine === seq) loading.hidden = true;
    }
    const next = visitKey(current);
    if (prevRun !== current.run || previous !== next) resetRun(assessmentVisits.get(next));
    if (destination && next) {
        const {target, tab, batch} = destination;
        const env = current.snapshot.envelope;
        if (env.site_context?.site_key === target.site && env.planning.assessed_at === target.date) {
            analysisState.view = tab;
            planReturn = {assessment: current.run, target: batch, site: target.site, date: target.date, source: target.source};
        } else {
            analysisState.view = "Assessment";
            current.notice = "This assessment changed. Check the site and date before opening its plan.";
        }
    }
    root.inert = false;
    picker.inert = false;
    root.removeAttribute("aria-busy");
    if (current.run && document.activeElement !== runInput) runInput.value = current.run;
    render();
    if (destination && next) {
        root.querySelector(".analysis-nav [aria-pressed=true]")?.focus({preventScroll: true});
        window.scrollTo(0, 0);
    }
    if (needsPanelRead(current, notified)) {
        notified = -1;
        await run(() => api("/api/state"));
    }
}

async function watchPanel() {
    try {
        const response = await fetch("/api/updates", {headers: {"x-panel-key": key}});
        if (!response.ok) throw new Error("Panel notifications unavailable");
        document.getElementById("connection").hidden = true;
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
    setTimeout(watchPanel, 4000);
}

runsButton.addEventListener("click", () => showPicker(picker.hidden));
document.getElementById("new-assessment").addEventListener("click", () => run(() => api("/api/select", {run: ""})));
document.getElementById("select").addEventListener("submit", (e) => {
    e.preventDefault();
    run(() => api("/api/select", { run: runInput.value }));
});
document.getElementById("refresh").addEventListener("click", () => run(() => {
    if (current?.setup?.running) return api("/api/state");
    if (!current?.run && current?.canAssess) return api("/api/setup", {generation: current.generation});
    return api("/api/refresh", {});
}));
run(() => api("/api/state")).then(watchPanel);
