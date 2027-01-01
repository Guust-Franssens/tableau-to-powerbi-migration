import {selectionSummary} from "./workspace.mjs";

const stages = [["preflight", "Tools"], ["survey", "Sources"], ["assessment", "Inventory"],
    ["harvest", "Download"], ["reference", "Capture"], ["bundle", "Build"],
    ["package", "Package"], ["readiness", "Handoff"]];
const activities = {
    preflight: "Checking local tools",
    survey: "Identifying data source dependencies",
    assessment: "Checking the workbook and its project in Tableau",
    harvest: "Downloading and parsing the workbook",
    reference: "Capturing Tableau views",
    bundle: "Converting and checking the Power BI report",
    package: "Assembling the report, model and Tableau references",
    readiness: "Checking whether Copilot can start from this package",
};
const batchActivities = {
    ...activities,
    assessment: "Checking the selected workbooks and their projects",
    harvest: "Downloading workbooks and shared data sources",
    reference: "Capturing Tableau views in parallel",
    bundle: "Building and checking the Power BI reports",
};
const remedies = {
    preflight: "Check that the required tools are installed and up to date.",
    survey: "Check Tableau access and whether this workbook still exists on the assessed site.",
    assessment: "Check the workbook ID and project in a fresh assessment.",
    harvest: "Check download permissions and the retained run’s parse results.",
    reference: "Review Tableau view access and the run’s reference capture.",
    bundle: "Migration Cockpit couldn’t finish building the Power BI project. Open the run to check what was saved before trying again.",
};
const errors = {
    scope: "The selected items or local assessment changed. Refresh and review the selection.",
    connection: "Check the saved connection for this assessment’s Tableau site before preparing.",
    storage: "Private plan storage is unavailable. Check that _runs is ignored by Git.",
    shortRoot: "Migration Cockpit couldn’t use the local preparation folder. Check write access before retrying.",
    unknownPath: "Migration Cockpit couldn’t verify the output path. Review this run before continuing.",
    path: "Conversion stopped at the Windows path limit.",
    stale: "This plan changed in another panel. Refresh to see the latest selection.",
    locked: "Another operation is using this checkout. Wait for it to finish, then refresh.",
    evidence: "A converted workbook unit could not be verified. Inspect the retained run.",
    batchBlocked: "This report passed its individual checks, but the batch did not pass. Prepare it separately before continuing with Copilot.",
    recovery: "Migration Cockpit couldn’t verify the saved inputs for a separate conversion. Inspect the original run before retrying.",
    worker: "Preparation stopped unexpectedly. Inspect the retained run before retrying.",
    unavailable: "Plan updates unavailable. Refresh to check the saved state before trying again.",
};

export function selectableBooks(books) {
    const unique = new Map();
    for (const book of books) {
        if (typeof book.luid === "string" && /^[a-z0-9][a-z0-9_-]{0,127}$/i.test(book.luid))
            unique.set(book.luid, unique.has(book.luid) ? null : book);
    }
    return new Map([...unique].filter(([, book]) => book));
}

export function planProgress(plan) {
    const results = plan.batch.map(id => plan.results[id]);
    const converted = results.filter(row => row?.state === "prepared").length;
    const prepared = results.filter(row => row?.state === "prepared" && (!row.package || canHandoff(row))).length;
    const observed = results.filter(row => row?.state === "observed").length;
    const followUp = results.filter(row => row?.state === "failed" && [3, 6, 7, 8, 13].includes(row.bundleExit)).length + observed;
    const failed = results.filter(row => row?.state === "failed").length + observed - followUp;
    return {done: converted + followUp + failed, total: results.length, prepared, followUp:followUp + converted - prepared, failed};
}

function batchCounts(state) {
    const {total, done, prepared, followUp, failed} = planProgress(state);
    const queued = state.batch.filter(id => state.results[id]?.state === "queued").length;
    const verification = state.batch.filter(id => sourceBlocked(state.results[id])).length;
    const builds = state.batch.filter(id => {
        const row = state.results[id];
        return row?.state === "failed" && (row.bundleExit ?? row.batchExit) === 1 && !row.problem;
    }).length;
    return [
        prepared && `${prepared} prepared`, followUp && `${followUp} need${followUp === 1 ? "s" : ""} follow-up`,
        verification && `${verification} blocked at source verification`,
        builds && `${quantity(builds, "build")} failed`,
        failed > verification + builds && `${failed - verification - builds} stopped`, state.running && queued && `${queued} queued`,
        !state.running && done < total && `${total - done} unfinished`,
    ].filter(Boolean).join(" · ");
}

function activeCounts(state) {
    const issues = state.batch.filter(id => {
        const row = state.results[id];
        return ["failed", "observed", "interrupted"].includes(row?.state) ||
            (row?.package && row.package.state !== "ready" && state.packaging?.id !== id &&
                !state.packaging?.active?.[id] && !state.delivery?.[id]);
    });
    const ready = state.batch.filter(id => canHandoff(state.results[id])).length;
    const remaining = state.batch.length - issues.length - ready;
    return {issues, text: [remaining && `${remaining} still in progress`, ready && `${ready} ready`].filter(Boolean).join(" · ")};
}

export function activePreparation(plan) {
    if (plan.packaging) {
        const {id, position, phase, completed, total} = plan.packaging;
        const tasks = Object.entries(plan.packaging.active ?? {[id]:phase});
        const progress = completed == null ? null : {current:completed, total};
        return {id, position, tasks, progress, key:phase, step:stages.findIndex(([key]) => key === phase) + 1, activity:activities[phase]};
    }
    const index = plan.batch.findIndex(id => plan.results[id]?.state === "running");
    const id = plan.shared ? null : plan.batch[index];
    const row = plan.shared ? plan.operation : plan.results[id];
    const step = stages.findIndex(([key]) => row?.isolating ? key === "bundle" :
        row && key !== "package" && key !== "readiness" && !row.stages[key]);
    const key = stages[step]?.[0];
    const progress = row?.progress?.[key];
    const reuse = row?.reused?.[key];
    const reusedAll = reuse?.count > 0 && reuse.count === reuse.total;
    return {id, position: plan.shared ? null : index + 1, key, step: step + 1,
        progress: progress?.total > 0 ? progress : null,
        activity: reusedAll ? (key === "harvest" ? "Checking the saved downloads" : "Checking the saved Tableau views") :
            row?.isolating && row.groupSize ? `Building and checking ${quantity(row.groupSize, "workbook")} separately` :
            row?.isolating ? "Rebuilding smaller groups and verifying their Tableau sources" :
            !row ? "Starting preparation" : key ? (plan.shared ? batchActivities : activities)[key] : "Checking the result"};
}

const quantity = (n, noun) => `${n} ${noun}${n === 1 ? "" : "s"}`;
const sourceBlocked = row => row?.state === "failed" && (row.bundleExit ?? row.batchExit) === 11;
const collisionBlocked = row => row?.state === "failed" && row.batchExit === 4;

export function preparationAction(groups) {
    const retries = groups.retry.length;
    const total = groups.pending.length + retries;
    if (!retries) return `Prepare ${quantity(total, "workbook")}`;
    if (retries === total) return `Retry failed steps (${total})`;
    return `Prepare ${groups.pending.length} new · Retry ${retries}`;
}

function captureIssue(row) {
    const count = row.progress?.reference;
    const reason = {
        2: "Tableau needs a person to resolve a sign-in or data access prompt.",
        4: "No Tableau views were found for this selection.",
        5: "Tableau didn’t return the required visual references.",
    }[row.referenceExit];
    const progress = count?.total ? ` Last update: ${count.current} of ${count.total} views processed.` : "";
    return (reason ?? "Tableau view capture was incomplete.") + progress;
}

function deliveryStages(rows, total, outcomes) {
    const missing = rows.some(r => collisionBlocked(r) && r.projectGenerated == null);
    const generated = missing ? null : rows.filter(r => r.projectGenerated === true || r.package?.assembled === true ||
        ["prepared", "observed"].includes(r.state)).length;
    const packages = rows.map(r => r.package).filter(Boolean);
    const assembled = packages.filter(p => p.assembled).length;
    const ready = rows.filter(canHandoff).length;
    const result = count => count === total ? "ok" : count ? "partial" : "failed";
    if (outcomes.bundle === "failed" && (generated || rows.some(collisionBlocked))) {
        outcomes.bundle = generated === total && rows.every(r => r.state === "prepared") ? "ok" :
            generated ? "partial" : "blocked";
    }
    if (packages.length) {
        const blocked = !assembled && (packages.length < total || packages.every(p => ["delivery", "existing", "evidence"].includes(p.state)));
        outcomes.package = blocked ? "blocked" : result(assembled);
        if (assembled) outcomes.readiness = result(ready);
    }
    return {generated, assembled, ready};
}

export function batchTimeline(state) {
    const rows = state.batch.map(id => state.results[id]).filter(Boolean);
    const row = (state.shared ? state.operation : rows[0]) ?? {};
    const outcomes = {...row.stages};
    const active = state.running ? activePreparation(state) : null;
    const packages = rows.map(r => r.package).filter(Boolean);
    const delivery = active ? null : deliveryStages(rows, state.batch.length, outcomes);
    if (active?.tasks) {
        if (outcomes.bundle === "failed" && rows.some(r => r.projectGenerated || r.state === "prepared"))
            outcomes.bundle = "partial";
        if (state.packaging.assembled === state.packaging.total && state.packaging.total) outcomes.package = "ok";
    }
    const messages = [];
    const recovered = rows.some(r => r.collectionRun && !state.delivery?.[r.id]);
    const collisions = rows.filter(collisionBlocked).length;
    const ready = delivery?.ready;
    if (outcomes.reference === "failed") {
        messages.push(captureIssue(row));
        if (active?.key === "bundle") messages.push("The build can continue from the downloaded files, but packaging needs complete references.");
        else if (outcomes.bundle === "ok") messages.push("The build succeeded, but packaging was skipped because references are incomplete.");
    }
    if (!active && (recovered || collisions)) {
        if (collisions) messages.push(`Calculation name conflicts blocked ${quantity(collisions, "workbook")} as a group.`);
        else messages.push("Migration Cockpit retried smaller groups from the saved downloads.");
        const empty = rows.filter(r => r.bundleExit === 6).length;
        if (empty) messages.push(`${quantity(empty, "model")} had no usable data.`);
        const repairs = rows.filter(r => r.state === "failed" && r.package?.assembled).length;
        if (repairs) messages.push(`${quantity(repairs, "package")} saved for repair, not for Copilot handoff.`);
        if (ready && ready < state.batch.length) messages.push("You can review the ready workbooks now. Retry skips them.");
        if (errors[row.problem]) messages.push(errors[row.problem]);
    } else if (!active && row.stages?.bundle === "failed") {
        if (errors[row.problem] && row.problem !== "path") messages.push(errors[row.problem]);
        else if (row.bundleExit === 1) messages.push(packages.length ?
            "The new build failed. Migration Cockpit checked the previously built projects separately." :
            "The Power BI build failed. Packaging didn’t start.");
        else messages.push(conversionIssue({...row, state: "failed"}) ?? remedies.bundle);
    }
    if (!active && !messages.length) {
        const failed = stages.find(([key]) => outcomes[key] === "failed");
        const issue = packages.find(p => p.state !== "ready");
        const reason = errors[row.problem] ?? remedies[failed?.[0]] ?? packageNotes[issue?.state];
        if (reason) messages.push(reason);
    }
    const summary = planProgress(state);
    const interrupted = state.stopped === "interrupted";
    const attention = state.stopped || summary.failed || summary.followUp || summary.done < summary.total ||
        Object.values(outcomes).includes("failed");
    const title = interrupted ? "Preparation interrupted" : attention && ready ? "Partially ready" :
        attention ? "Batch needs attention" : "Preparation finished";
    const stopped = !active && summary.failed === summary.total && !rows.some(sourceBlocked) && !collisions;
    let headline = stopped ? `Preparation stopped for ${quantity(summary.total, "workbook")}` : batchCounts(state);
    if (delivery && collisions && delivery.generated != null) {
        headline = `${delivery.generated} of ${summary.total} projects built · ${delivery.assembled} packaged`;
    } else if (delivery && collisions) {
        headline = `${quantity(collisions, "workbook")} blocked by group checks`;
    }
    const reused = {...row.reused};
    if (!active && state.delivery) {
        const retained = rows.filter(r => state.delivery[r.id] && r.package?.state !== "changed");
        if (retained.length && state.buildIds?.length) {
            reused.bundle = {count: retained.length, total: state.batch.length};
        }
        const count = retained.filter(r => state.delivery[r.id] === "readiness" && r.package?.assembled).length;
        if (count) reused.package = {count, total: state.batch.length};
    }
    const live = active ? activeCounts(state) : null;
    return {active, outcomes, title, messages, run: row.run, progress: row.progress, delivery, reused,
        summary: live?.text ?? headline, issues: live?.issues ?? [],
        warning: !!(active ? messages.length : attention)};
}

export function dispatcherRequest(row) {
    return `Continue the local Tableau migration from this existing preparation. Do not rerun the engine.
Run: ${row.run}
Workbook LUID: ${row.id}
Unit: ${row.unit}
Bundle: ${row.run}\\bundle
Handover: ${row.run}\\bundle\\handover
References: ${row.collectionRun ?? row.run}\\oracle
Package: ${row.run}\\packages\\${row.unit}
Verify the saved package, delivery and source identity. Use its generated migration brief and working copy without repackaging. Require current package-cohort START_READY and exit 0 before builder or validator work, and independent Tableau comparison before sign-off. No deployment.`;
}

export function canHandoff(row) {
    const pkg = row?.package;
    return row?.state === "prepared" && (row.batchExit ?? 0) === 0 && (row.bundleExit ?? 0) === 0 &&
        !!row.unit && pkg?.state === "ready" && pkg.assembled === true &&
        pkg.selfContained === true && pkg.hasSpec === true && pkg.assemblyExit === 0 && (pkg.bindingExit ?? 0) === 0 &&
        pkg.readiness === "START_READY" && pkg.readinessExit === 0;
}

const packageNotes = {
    ready: "The package passed its initial checks. Compare the report with Tableau before sign-off.",
    spec: "The package was saved, but the workbook definition couldn’t be generated. Data access is not verified.",
    delivery: "Migration Cockpit couldn’t confirm the source workbook and its own data model. Check the source and delivery requirements before packaging.",
    existing: "Migration Cockpit kept the existing package and any edits. Check it before continuing.",
    evidence: "Migration Cockpit couldn’t verify the files needed for packaging.",
    assembly: "Migration Cockpit couldn’t assemble this package. Check the saved run.",
    binding: "The package was saved, but Migration Cockpit couldn’t connect it to its data folder.",
    check: "The package was saved, but it didn’t pass all readiness checks.",
    interrupted: "Packaging was interrupted. Inspect the saved files before trying again.",
    changed: "Migration Cockpit couldn’t verify the saved project or package. Review it before starting fresh. No existing files were replaced.",
};

export function pathExplanation(row) {
    const limits = row.pathLimits ?? row.minimumPath;
    const detail = ["file", "directory"].filter(kind => limits?.[kind]).map(kind =>
        `${kind} ${limits[kind].length} / ${limits[kind].ceiling}`).join(" · ");
    const message = row.minimumPath ? "Even the shortest projected report path exceeds Windows limits." : errors.path;
    return detail ? `${message} Projected characters: ${detail}.` : message;
}

export function conversionIssue(row) {
    if (row?.state !== "failed") return null;
    if (collisionBlocked(row)) return "Different models use the same calculation names. The group was blocked to prevent applying a calculation to the wrong model. This workbook may not be one of the conflicts.";
    if (sourceBlocked(row)) return "This build couldn’t verify its sources after conversion. Review the saved run before retrying this workbook.";
    if (!row.problem && row.batchExit === 1 && row.collectionRun) return "Conversion failed for this workbook on its own. Open its run to investigate before retrying.";
    if (row.bundleExit === 3) return "The report didn’t pass all checks. Open the run to see what needs fixing before comparing it with Tableau.";
    if (row.bundleExit === 6) return "The generated model has no usable data. Check the data source before continuing.";
    if (row.bundleExit === 7) return "The generated report needs a structural repair before it can be reviewed.";
    if (row.bundleExit === 8) return "The Power BI report uses a Tableau calculation that still needs to be rebuilt. Some values may be blank until then.";
    if (row.bundleExit === 13) return "Migration Cockpit generated the report, but couldn’t finish checking it. Run the report check again before relying on the result.";
    if (row.problem === "path" || row.minimumPath) return pathExplanation(row);
    return null;
}

export function planGroups(rows, state) {
    const attention = [], pending = [], prepared = [], running = [], retry = [];
    const active = new Set(state.running ? state.batch : []);
    for (const book of rows) {
        const row = state.results[book.luid];
        if (active.has(book.luid) && row?.state === "prepared" &&
            (!row.package || state.packaging?.id === book.luid || state.packaging?.active?.[book.luid])) running.push(book);
        else if (!state.running && row?.stages?.reference === "failed") retry.push(book);
        else if (!state.running && row?.unit && ["assembly", "evidence", "check", "interrupted"].includes(row.package?.state)) retry.push(book);
        else if (row?.state === "prepared" && row.package && !canHandoff(row)) attention.push(book);
        else if (row?.state === "prepared") prepared.push(book);
        else if (row?.state === "running") running.push(book);
        else if ((state.running && row?.state !== "queued") || [3, 6, 7, 8, 13].includes(row?.bundleExit) ||
            ((row?.bundleExit ?? row?.batchExit) === 10 && (row.short || row.problem !== "path"))) attention.push(book);
        else if (["failed", "interrupted", "observed"].includes(row?.state) && row.problem !== "path") retry.push(book);
        else pending.push(book);
    }
    return {attention, pending, prepared, running, retry};
}

// Source and workbook IDs are independent namespaces. Only workbook IDs enter the preparation queue.
const modelKey = id => `source:${id}`;
const selectionKeys = plan => new Set([...(plan?.ids ?? []), ...(plan?.sourceIds ?? []).map(modelKey)]);
function selectionIds(keys) {
    const ids = [], sourceIds = [];
    for (const key of keys) {
        if (key.startsWith("source:")) sourceIds.push(key.slice(7));
        else ids.push(key);
    }
    return {ids, sourceIds};
}

export function migrationPlan(h, view, estate, {bookName, projectOf, inventory, sourceName, percent, api, included, includedSources, openRun, elapsed}) {
    const books = selectableBooks(estate.workbooks);
    const models = selectableBooks(estate.datasources);
    const page = h("section", {class: "insight migration-plan"});
    const notice = h("div", {class: "plan-notice", role: "status"});
    const countBadge = h("span", {class: "plan-count"}, "–");
    const tab = h("button", {type: "button", value: "Migration plan", class: "plan-tab"}, "Migration plan ", countBadge);
    const providers = new Map();
    for (const source of estate.datasources) for (const id of new Set(source.consumers)) {
        if (!providers.has(id)) providers.set(id, []);
        providers.get(id).push(source);
    }
    let state, timer, ticker, observedAt, disposed = false, busy = null, blocked = false;
    let selected = new Set(), undo = null, undoTimer;
    const disabled = () => !state || ["prepare", "fresh", "model"].includes(busy) || blocked || state.running;
    const button = (text, onclick, cls = "") => h("button", {type: "button", class: cls, onclick}, text);
    const pauseUndo = () => clearTimeout(undoTimer);
    const toast = h("div", {class: "plan-undo", role: "status", hidden: true,
        onmouseenter: pauseUndo, onmouseleave: resumeUndo, onfocusin: pauseUndo, onfocusout: resumeUndo});

    function dismissUndo() {
        pauseUndo();
        undo = null;
        toast.hidden = true;
    }

    function resumeUndo() {
        pauseUndo();
        if (undo && !busy && !disposed) undoTimer = setTimeout(() => {
            if (!toast.matches(":hover, :focus-within")) dismissUndo();
        }, 8000);
    }

    function paint() {
        if (disposed) return;
        notice.classList.toggle("saving", !!busy);
        if (state?.modelOperation && !blocked) {
            tab.replaceChildren(h("span", {class: "scan-spinner", "aria-hidden": "true"}), "Preparing model");
            tab.title = sourceName(models.get(state.modelOperation));
        } else if (state?.running && !blocked) {
            const active = activePreparation(state);
            tab.replaceChildren(h("span", {class: "scan-spinner", "aria-hidden": "true"}),
                state.packaging ? `Packaging ${state.packaging.completed ?? active.position}/${state.packaging.total}` : state.shared ? `Preparing ${state.batch.length}` :
                    active.position ? `Preparing ${active.position}/${state.batch.length}` : "Starting…");
            tab.title = active.activity;
        } else {
            if (tab.lastChild !== countBadge) tab.replaceChildren("Migration plan ", countBadge);
            countBadge.textContent = state ? String(selected.size) : "–";
            countBadge.classList.toggle("empty", !selected.size);
            const stopped = state?.stopped && state.batch.some(id => selected.has(id));
            countBadge.classList.toggle("needs-review", !!stopped);
            tab.title = stopped ? "The last batch needs attention" : "";
        }
        for (const el of document.querySelectorAll(".plan-check, .plan-add")) el.syncPlan();
        if (page.isConnected) draw();
    }

    async function request(action, keys, sourceId) {
        if (busy || (disposed && action !== "save")) return;
        busy = action;
        if (["prepare", "fresh", "model"].includes(action)) dismissUndo();
        if (action !== "read") {
            notice.textContent = action === "save" ? "Saving selection…" : "Starting preparation…";
            paint();
        }
        let next;
        try {
            next = await api("/api/plan", {action, sourceId, ...selectionIds(keys ?? []), revision: state?.revision, generation: view.generation, run: view.run});
        } catch {
            next = {error: "unavailable"};
        }
        busy = null;
        if (next.error) {
            dismissUndo();
            selected = selectionKeys(state);
            notice.textContent = errors[next.error] ?? errors.unavailable;
            blocked = !["connection", "locked"].includes(next.error);
        } else {
            notice.textContent = "";
            const changed = !state || next.revision !== state.revision;
            state = next;
            if (state.running) observedAt ??= Date.now();
            else observedAt = null;
            // Keep clicks responsive while the previous revision is being persisted.
            if (action === "save" && (selected.size !== keys.length || keys.some(id => !selected.has(id)))) {
                return request("save", [...selected]);
            }
            selected = selectionKeys(next);
            if (action === "save" && undo && !toast.matches(":hover, :focus-within")) resumeUndo();
            if (!disposed && state.running) timer = setTimeout(() => request("read"), 2000);
            if (!changed && action === "read") return;
        }
        paint();
    }

    function replaceSelection(next, change = null) {
        if (disabled()) return;
        dismissUndo();
        if (change) {
            undo = selected;
            toast.replaceChildren(h("span", {}, change), button("Undo", undoSelection, "guide-link"),
                h("button", {type: "button", class: "plan-dismiss", "aria-label": "Dismiss", onclick: dismissUndo}, "×"));
            toast.hidden = false;
        }
        selected = next;
        if (busy === "save") paint();
        else view.savingPlan = request("save", [...next]);
    }

    function undoSelection() {
        if (undo) replaceSelection(undo);
    }

    function select(ids, add, bulk = false) {
        if (disabled()) return;
        const next = new Set(selected);
        for (const id of ids) {
            if (add) next.add(id);
            else next.delete(id);
        }
        const {ids: changed, sourceIds} = selectionIds(ids.filter(id => selected.has(id) !== add));
        const summary = [changed.length && quantity(changed.length, "workbook"), sourceIds.length && quantity(sourceIds.length, "model")].filter(Boolean);
        replaceSelection(next, bulk && summary.length ?
            `${add ? "Added" : "Removed"} ${summary.join(" and ")} ${add ? "to" : "from"} the plan.` : null);
    }

    function selectionCheckbox(ids, label, bulk) {
        const el = h("input", {type: "checkbox", class: "plan-check", "aria-label": label,
            onchange: () => select(ids, el.checked, bulk)});
        el.syncPlan = () => {
            const count = ids.filter(id => selected.has(id)).length;
            el.disabled = !ids.length || disabled();
            el.checked = count > 0 && count === ids.length;
            el.indeterminate = count > 0 && count < ids.length;
            el.title = bulk ? !ids.length ? "No eligible workbooks" :
                `${el.checked ? "Remove" : "Select"} all ${quantity(ids.length, "matching workbook")}` :
                ids.length ? "Include in migration plan" : "Unique workbook ID unavailable";
        };
        el.syncPlan();
        return h("label", {class: "plan-target"}, el);
    }

    function checkbox(book) {
        return selectionCheckbox(books.has(book.luid) ? [book.luid] : [], `Include ${bookName(book)} in migration plan`, false);
    }

    function selectAll(items) {
        const ids = items.filter(book => books.has(book.luid) && included.has(book.luid)).map(book => book.luid);
        return selectionCheckbox(ids, "Select all matching workbooks in the migration plan", true);
    }

    function addButton(items, label = "Add to plan", single = false, sources = [], project = null) {
        const ids = [...new Set([
            ...items.filter(b => books.has(b.luid) && (single || included.has(b.luid))).map(b => b.luid),
            ...sources.filter(s => models.has(s.luid) && (single || includedSources.has(s.luid))).map(s => modelKey(s.luid)),
        ])];
        const excluded = items.length + sources.length - ids.length;
        const el = button("", () => select(ids, true, !single), "plan-add");
        el.syncPlan = () => {
            const count = ids.filter(id => !selected.has(id)).length;
            el.disabled = !count || disabled();
            if (project) {
                const status = !ids.length ? "Excluded" : "In plan";
                const description = count ? `Add ${quantity(count, "item")} from ${project} to the migration plan` :
                    `${project}: ${status}`;
                el.title = excluded ? `${description} · ${excluded} excluded` : description;
                el.setAttribute("aria-label", el.title);
                el.dataset.state = count ? "add" : ids.length ? "added" : "excluded";
                el.textContent = count ? String(count) : status;
                return;
            }
            el.textContent = !ids.length ? "Excluded" : !count ? "In plan ✓" :
                single ? label : `${label} (${count})`;
            if (excluded && ids.length) el.textContent += ` · ${excluded} excluded`;
        };
        el.syncPlan();
        return el;
    }

    function handoff(text, title = "Continue with Copilot") {
        const input = h("textarea", {readOnly: true, value: text, rows: 6, "aria-label": "Copilot migration request"});
        const copy = button("Copy request", async () => {
            try {
                await navigator.clipboard.writeText(text);
                copy.textContent = "Copied ✓";
            } catch {
                input.select();
                copy.textContent = "Text selected · copy manually";
            }
        });
        return h("details", {class: "plan-handoff"}, h("summary", {}, title),
            h("p", {}, "Review this request and send it in a dedicated Copilot session to start agent work."), input, copy);
    }

    function workbook(book) {
        const row = state.results[book.luid];
        const sources = providers.get(book.luid) ?? [];
        const refs = estate.ambiguous_references.filter(ref => ref.workbook === book.luid);
        const failed = stages.find(([stage]) => row?.stages[stage] === "failed");
        const current = stages.find(([stage]) => !row?.stages[stage]);
        const issue = conversionIssue(row);
        const sameFailedBatch = !state.running && state.shared && row?.state === "failed" &&
            row.run && row.run === state.operation?.run && state.batch.includes(book.luid) &&
            !row.problem && !row.package && !issue && state.operation.stages?.reference === "failed";
        const stopped = {
            preflight: "Tool check stopped", survey: "Couldn’t check data connections", assessment: "Couldn’t verify workbook",
            harvest: "Download or parsing stopped", reference: "Couldn’t capture Tableau views", bundle: "Conversion stopped",
        };
        const status = {
            interrupted: "Interrupted",
            observed: "Built · batch blocked",
            failed: sourceBlocked(row) ? "Source verification blocked" :
                collisionBlocked(row) ? (row.projectGenerated ? "Built · group blocked" : "Group blocked") :
                row?.batchExit === 1 && row.collectionRun && !row.problem ? "Conversion failed" :
                row?.problem === "evidence" ? "Check saved results" :
                row?.bundleExit === 6 ? "Check model data" : row?.bundleExit === 7 ? "Repair report" :
                row?.bundleExit === 3 ? "Review report issues" : row?.bundleExit === 8 ? "Rebuild a calculation" :
                row?.bundleExit === 13 ? "Repeat the report check" :
                issue ? (row.short ? "Path limit reached" : "Ready to retry") : stopped[failed?.[0]] ?? "Preparation stopped",
            running: state.shared ? "" : failed ? `${failed[1]} failed` : current?.[1] ?? "Checking results",
            prepared: !row?.package ? "Converted · no package check" :
                !canHandoff(row) ? (row.package.assembled ? "Check package" : "Packaging needs attention") :
                row.translationRequests ? `${quantity(row.translationRequests, "calculation")} to review` : "Compare with Tableau",
        };
        const note = sameFailedBatch ? "" : status[row?.state] ?? (refs.length ? quantity(refs.length, "unresolved link") : "");
        const problem = ["failed", "observed"].includes(row?.state) ? issue ?? errors[row.problem] ?? remedies[failed?.[0]] ??
            "Check the connection and output location before retrying." : null;
        const previous = row?.previousRuns ?? (row?.previousRun ? [row.previousRun] : []);
        const info = h("div", {class: "plan-info"},
            sameFailedBatch ? h("p", {}, "The batch stopped before this workbook could be verified.") :
                problem ? h("p", {}, problem) : null,
            row?.views ? h("p", {class: "muted"}, quantity(row.views, "Tableau view"), row.unit ? ` · ${row.unit}` : "") : null,
            row?.state === "failed" && row.package?.assembled ?
                h("p", {}, "Repair package saved. Resolve the conversion findings before handing this workbook to Copilot.") : null,
            row?.package && !(row.state === "failed" && row.package.state === "ready") ?
                h("p", {}, packageNotes[row.package.state] ?? "Check the saved package before continuing.") : null,
            row?.package?.checkedAt ? h("small", {}, `Package checked ${new Date(row.package.checkedAt).toLocaleString()}`) : null,
            sources.length ? h("p", {}, `Uses data from ${sources.map(sourceName).join(", ")}.`) :
                row?.requiredSources ? h("p", {}, `Uses ${quantity(row.requiredSources, "shared Tableau data source")}.`) : null,
            refs.length ? h("p", {}, "Check these data connections: ", refs.map(ref => ref.name || "Unnamed source").join(", ")) : null,
            h("p", {class: "muted"}, [book.calcs != null ? quantity(book.calcs, "calculation") : null,
                book.complexity != null ? `Complexity score: ${book.complexity}` : null, book.contentType].filter(Boolean).join(" · ")),
            previous.length && !state.running ? h("div", {class: "plan-actions"}, previous.map((target, index) => {
                const number = target.split(/[\\/]/).at(-1).split("-")[0];
                return button(`${index ? "Open earlier run" : "Open previous run"} #${number}`,
                    () => openRun(target, {latest: row.run, workbook: bookName(book)}), "guide-link");
            })) : null);
        const identifier = inventory.get(book)?.identifier;
        const details = h("details", {}, h("summary", {title: bookName(book)},
            h("strong", {}, book.name), h("small", {}, projectOf(book), identifier ? ` · ${identifier}` : "")), info);
        const actions = h("div", {class: "plan-actions"},
            note ? h("span", {class: "plan-state"}, note) : null,
            row?.run && !state.running && !sameFailedBatch ? button("Open run", () => openRun(row.run), "guide-link") : null);
        return h("article", {class: "plan-item"}, details, actions,
            !state.running ? h("button", {type: "button", class: "plan-remove", disabled: disabled(), title: "Remove from plan",
                "aria-label": `Remove ${bookName(book)} from plan`, onclick: () => select([book.luid], false)}, "×") : null,
            canHandoff(row) && !state.running ? handoff(dispatcherRequest(row)) : null);
    }

    function sourceButton(source) {
        return addButton([], "Add model", true, [source]);
    }

    function linkedBooks(source) {
        return [...new Set(source.consumers)].map(id => books.get(id)).filter(Boolean);
    }

    function modelRow(source) {
        const key = modelKey(source.luid);
        const planned = selected.has(key);
        const linked = linkedBooks(source);
        const consumers = linked.filter(b => selected.has(b.luid));
        const compatible = consumers.every(b => providers.get(b.luid)?.length === 1 &&
            !estate.ambiguous_references.some(ref => ref.workbook === b.luid));
        const details = h("details", {}, h("summary", {},
            h("strong", {}, sourceName(source)),
            h("small", {}, linked.length ? `${consumers.length} of ${quantity(linked.length, "linked workbook")} in plan` : "No confirmed workbook links")),
            h("div", {class: "plan-info"},
                consumers.length ? h("p", {}, consumers.map(bookName).join(" · ")) : null,
                !compatible ? h("p", {}, "Review multiple or unresolved data sources before requesting a shared model.") : null,
                linked.length > consumers.length ? addButton(linked, "Add linked workbooks") : null));
        const row = state.modelResults?.[source.luid];
        const ready = canHandoff(row) && row.code === 0;
        const active = state.modelOperation === source.luid;
        const phase = {preflight: "Checking tools", harvest: "Verifying and downloading", bundle: "Building model",
            package: "Packaging model", readiness: "Checking handoff"}[row?.phase];
        const actions = h("div", {class: "plan-actions"});
        if (!planned) actions.append(sourceButton(source));
        else if (active) actions.append(h("span", {role: "status"}, blocked ? "Last update unavailable" : `${phase}…`));
        else if (ready) actions.append(h("span", {class: "plan-state"}, "Ready for Copilot"));
        else if (view.canPrepare && !state.running) {
            const prepare = button(row ? "Start model fresh" : "Prepare model",
                () => request("model", [...selected], source.luid), "plan-primary");
            prepare.disabled = disabled() || !!busy;
            prepare.title = "Download and package this source only. Keep earlier runs and leave linked workbooks unchanged.";
            actions.append(prepare);
        } else actions.append(h("span", {class: "plan-state"}, "Model planned"));
        if (planned && row && !active) {
            const message = ready ? "Model-only handoff passed. Data access and report bindings are not verified." :
                row.problem === "connection" ? errors.connection :
                row.problem === "path" ? `${pathExplanation(row)} ${row.short ? "The shorter folder was already used." : "Start model fresh to use a shorter folder."}` :
                row.state === "interrupted" ? "Model preparation was interrupted." :
                row.phase === "preflight" && !row.run ? "Check the source identity and refresh the site assessment." :
                row.phase === "harvest" ? "Check the connection and source revision. Refresh the assessment if the source changed." :
                `Stopped: ${phase ?? "model preparation"}. Review the saved run.`;
            details.append(h("p", {class: "muted"}, message));
            if (row.run) details.append(button("Open model run →", () => openRun(row.run), "guide-link"));
            if (!ready) actions.prepend(h("span", {class: "plan-state"}, "Needs review"));
        }
        const remove = planned && !state.running ? h("button", {type: "button", class: "plan-remove",
            disabled: disabled(), title: "Remove model from plan", "aria-label": `Remove model ${sourceName(source)} from plan`,
            onclick: () => select([key], false)}, "×") : null;
        const item = h("article", {class: "plan-item model-item"}, details, actions, remove);
        if (planned && !state.running && !busy && !blocked && (ready || !view.canPrepare)) {
            const requestText = `${ready ? `Use the existing model package at ${row.run}\\packages\\${row.unit}. Do not rerun conversion or repackage.` : `Use the saved Tableau assessment at ${view.run}.`} Verify site and current source identity before work.
Published data source LUID: ${source.luid}
Build and validate one reusable Power BI semantic model for this source only. Do not start report work or deploy.
${consumers.length ? `Downstream context only, not a report request: ${consumers.map(b => b.luid).join(", ")}.` : ""}
Review existing work first. Stop on ambiguous identity or incompatible bindings. Require current package START_READY and exit 0 before builder or validator work. Return the verified model, its package location and limitations for review before any report handoff.`;
            details.append(handoff(requestText, ready ? "Continue with Copilot" : "Prepare model with Copilot"));
        }
        return item;
    }

    function progressCard() {
        const {active, outcomes, title, messages, run, summary, progress: counts, delivery, reused, issues, warning} = batchTimeline(state);
        const total = state.batch.length;
        const clock = h("span", {class: "scan-clock", "aria-live": "off"});
        const last = h("span", {class: "muted", "aria-live": "off"});
        const start = state.startedAt ?? observedAt;
        const updated = state.updatedAt ?? start;
        function tick() {
            const now = Date.now();
            clock.textContent = `${state.startedAt ? "Elapsed" : "Watching for"} ${elapsed(now - start)}`;
            last.textContent = `Last progress update ${elapsed(Math.max(0, now - updated))} ago`;
        }
        if (active && !blocked) {
            tick();
            ticker = setInterval(() => {
                if (!clock.isConnected) clearInterval(ticker);
                else tick();
            }, 1000);
        } else if (!active && start && state.finishedAt >= start) {
            clock.textContent = `Elapsed ${elapsed(state.finishedAt - start)}`;
        }
        const book = books.get(active?.id);
        const parallel = active?.tasks?.length > 1;
        const step = active?.step ? `Step ${active.step} of ${stages.length} · ` : "";
        const number = /(?:^|[\\/])(\d+)-[^\\/]+$/.exec(run ?? "")?.[1];
        const label = !active ? `${title}${number ? ` · #${number}` : ""}` :
            blocked ? "Last known progress" : parallel ? `Packaging · ${active.tasks.length} active` :
            state.packaging ? `Package ${active.position} of ${state.packaging.total}` :
            book ? `Workbook ${active.position} of ${total}` : `Preparing ${quantity(total, "workbook")}`;
        const progress = active?.progress;
        const taskLine = ([id, phase]) => h("div", {}, h("strong", {}, phase === "readiness" ? "Handoff" : "Packaging"),
            books.has(id) ? bookName(books.get(id)) : "Workbook");
        const jobs = parallel ? h("div", {class: "plan-parallel"},
            active.tasks.slice(0, 2).map(taskLine),
            active.tasks.length > 2 ? h("details", {open: !!page.querySelectorAll(".plan-parallel details[open]").length},
                h("summary", {}, `${active.tasks.length - 2} more active`), active.tasks.slice(2).map(taskLine)) : null) : null;
        const disclosure = issues.length ? h("details", {class: "plan-live-issues",
            open: !!page.querySelectorAll(".plan-live-issues[open]").length},
            h("summary", {}, `${quantity(issues.length, "workbook")} need${issues.length === 1 ? "s" : ""} attention`),
            ...issues.map(id => {
                const row = state.results[id];
                const reason = conversionIssue(row) ?? errors[row.problem] ?? packageNotes[row.package?.state] ?? remedies.bundle;
                return h("p", {}, h("strong", {}, books.has(id) ? bookName(books.get(id)) : "Workbook"), " · ", reason);
            })) : null;
        const unit = active?.tasks ? "package" : active?.key === "harvest" ? "file" : "view";
        const recorded = ["harvest", "reference"].flatMap(key => {
            const count = counts?.[key];
            if (!count?.total || outcomes[key] !== "ok") return [];
            return [`${count.current}/${count.total} ${key === "harvest" ? "files" : "views"} processed`];
        });
        const help = h("div", {class: "score-guide", popover: "auto"},
            h("strong", {}, "Ready for Copilot?"),
            h("p", {}, "Handoff checks that the Power BI project, data connections and Tableau references are packaged together so Copilot can start work."),
            h("p", {}, "It doesn’t start Copilot or verify that the report matches Tableau."));
        const totals = delivery && {
            bundle: delivery.generated == null ? "Unverified" : `${delivery.generated}/${total} built`,
            package: `${delivery.assembled}/${total} packaged`,
            readiness: `${delivery.ready}/${total} ready`,
        };
        return h("section", {class: warning ? "plan-live needs-review" : "plan-live", "aria-label": active ? "Current batch" : "Last batch"},
            h("div", {class: "scan-status"}, h("strong", {}, label), clock),
            h("div", {class: "scan-title", role: "status"},
                active && !blocked ? h("span", {class: "scan-spinner", "aria-hidden": "true"}) : null,
                jobs ?? h("div", {}, book ? h("h3", {}, bookName(book)) : null,
                    active ? h("div", {}, step, active.activity) : h("h3", {}, summary),
                    messages.length ? h("p", {class: "plan-issue"}, messages.join(" ")) : null)),
            h("div", {class: "plan-track"}, stages.map(([key, name]) => {
                const outcome = outcomes[key];
                const current = key === active?.key || active?.tasks?.some(([,phase]) => phase === key);
                const stageCount = key === "package" ? state.packaging?.assembled :
                    key === "readiness" ? state.packaging?.checked : null;
                const meter = stageCount != null ? {current:stageCount, total:state.packaging.total} : current ? progress : null;
                const reuse = reused[key];
                const saved = reuse?.count ? (reuse.count === reuse.total ? "✓ Reused" : `${reuse.count}/${reuse.total} reused`) : null;
                const label = h("small", {}, current ? "" : outcome === "ok" ? "✓ " : outcome === "failed" ? "✕ " :
                    outcome === "partial" || outcome === "blocked" ? "! " : "", name);
                return h("div", {class: current ? "current" : outcome || ""},
                    h("div", {class: current && !blocked && !meter?.current ? "scan-meter indeterminate" : "scan-meter",
                        ...(meter ? {role: "progressbar", "aria-label": activities[key],
                            "aria-valuenow": meter.current, "aria-valuemax": meter.total} : {"aria-hidden": "true"})},
                        meter?.current ? h("span", {style: `width:${100 * meter.current / meter.total}%`}) :
                            current || outcome ? h("span") : null),
                    key === "readiness" ? h("div", {class: "insight-title"}, label,
                        h("button", {type: "button", class: "insight-help", "aria-label": "About Copilot handoff",
                            popoverTargetElement: help}, h("sup", {}, "?")), help) : label,
                    saved || totals?.[key] ? h("span", {class: "stage-total"}, saved ?? (outcome ? totals[key] : "Not run")) : null);
            })),
            h("div", {class: "scan-readout"},
                progress ? h("strong", {}, `${progress.current} of ${quantity(progress.total, unit)} processed`) :
                    h("span", {}, active ? summary : recorded.join(" · ")),
                disclosure,
                active ? last : run ? button("Open saved run →", () => openRun(run), "guide-link") : null));
    }

    function draw() {
        clearInterval(ticker);
        const heading = h("h2", {}, "Migration plan");
        if (!state) {
            page.replaceChildren(heading, h("p", {}, blocked ? "Refresh to load the saved plan." : "Loading selection…"));
            return page;
        }
        const {ids, sourceIds} = selectionIds(selected);
        const rows = ids.map(id => books.get(id));
        if (!selected.size) {
            page.replaceChildren(heading);
            page.append(h("p", {}, "Add workbooks or published data sources from Projects or Lineage. You can also select workbooks in Usage or Complexity."));
            return page;
        }
        const {share, ambiguous} = selectionSummary(estate, rows);
        const planned = sourceIds.map(id => models.get(id));
        const projects = new Set([...rows, ...planned].map(book => book.project_luid).filter(Boolean));
        const sources = new Set([...planned, ...rows.flatMap(book => providers.get(book.luid) ?? [])]);
        const groups = planGroups(rows, state.modelOperation ? {...state, running: false} : state);
        const pending = groups.pending.length + groups.retry.length;
        const actions = h("div", {class: "plan-actions"});
        if (!disabled()) {
            const clear = button("Clear all", () => replaceSelection(new Set(), "Plan cleared. Saved runs and packages are unchanged."), "plan-clear");
            clear.title = "Remove all workbooks and models from the plan without deleting files";
            actions.append(clear);
        }
        if (!state.running && pending && view.canPrepare) {
            const start = button(busy === "prepare" ? "Starting…" : preparationAction(groups),
                () => request("prepare", [...selected]), "plan-primary");
            start.disabled = disabled() || !!busy;
            actions.append(start);
        }
        if (!state.running && view.canPrepare && ids.some(id => state.results[id]?.run)) {
            const fresh = button(busy === "fresh" ? "Starting…" : `Start fresh (${rows.length})`,
                () => request("fresh", [...selected]), "plan-clear");
            fresh.title = "Run every step again for all selected workbooks, including ready ones. Keep prior runs.";
            fresh.disabled = disabled() || !!busy;
            actions.append(fresh);
        }
        const opened = new Set([...page.querySelectorAll(".plan-item > details:first-child[open]")].map(el => el.parentElement.dataset.id));
        const card = !state.modelOperation && (state.running || state.batch.some(id => selected.has(id))) ? progressCard() : null;
        const sections = [[blocked ? "Last known activity" : "In this batch", blocked || state.shared ? groups.running : []], ["Needs follow-up", groups.attention],
            ["To retry", groups.retry], [state.running ? "Queued" : "To prepare", groups.pending], ["Ready for review", groups.prepared]];
        const items = sections.flatMap(([name, group]) => {
            if (!group.length) return [];
            return [h("h3", {class: "plan-group"}, name, h("span", {}, group.length)), ...group.map(book => {
                const el = workbook(book);
                el.dataset.id = book.luid;
                el.firstElementChild.open = opened.has(book.luid);
                return el;
            })];
        });
        const description = state.running ? (blocked ? "Live updates unavailable. Refresh to check progress." : "You can keep exploring or close this panel.") :
            !view.canPrepare ? "Planning only. Preparation requires a local site assessment." :
            !rows.length ? "Prepare one model at a time. Linked workbooks won’t run." :
            groups.retry.length ? "Retry reuses verified work. Start fresh repeats all steps for every selected workbook. Earlier files are kept." :
            sources.size ? "Workbook preparation collects dependencies. Prepare a model separately to work on it first." :
            pending ? `Downloads from ${view.snapshot.envelope.site_context.site}, converts and packages locally. No AI agents or deployment.` :
            groups.attention.length ? "Expand a workbook to see what needs attention." :
            "Prepared locally. Visual and data checks are still required.";
        const header = h("div", {class: "insight-header"}, h("div", {}, heading, h("p", {class: "muted"}, description)), actions);
        page.replaceChildren(header);
        if (card) page.append(card);
        if (!state.running) page.append(h("div", {class: "plan-metrics"}, [
                [rows.length, "Workbooks"], [planned.length, "Models planned"], [projects.size, "Projects"],
                [!rows.length || share == null ? "—" : percent(share), "Site lifetime views"], [ambiguous, "Unresolved links"],
            ].map(([value, name]) => h("div", {}, h("strong", {}, value), name))));
        if (state.running || groups.retry.length) page.append(...items);
        if (sources.size) {
            page.append(h("h3", {class: "plan-group"}, "Published data sources", h("span", {}, sources.size)),
                h("p", {class: "muted"}, "Prepare and verify each shared model before handing off its reports. Model requests are separate from workbook preparation."));
            for (const source of sources) {
                const el = modelRow(source);
                el.dataset.id = modelKey(source.luid);
                el.firstElementChild.open = opened.has(el.dataset.id);
                page.append(el);
            }
        }
        if (!state.running && !groups.retry.length) page.append(...items);
        return page;
    }

    Promise.resolve(view.savingPlan).then(() => request("read"));
    return {checkbox, selectAll, addButton, sourceButton, linkedBooks, tab, draw, notice, toast, paint,
        dispose() { disposed = true; dismissUndo(); clearTimeout(timer); clearInterval(ticker); }};
}
