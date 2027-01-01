// The assessment collector writes UTC seconds. Date.parse alone rolls impossible dates forward.
export function assessmentDate(value) {
    if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(value)) return false;
    const time = Date.parse(value);
    return Number.isFinite(time) && new Date(time).toISOString() === value.replace("Z", ".000Z");
}

// A directly opened batch may not belong to any saved plan. Offer the latest
// established assessment on its own site, never the configured site's default.
export function assessmentTarget(view, origin) {
    const site = view.snapshot?.envelope?.site_context?.site_key;
    if (origin && origin.target === view.run && (!site || origin.site === site)) return origin;
    if (view.snapshot?.mode !== "migration" || !/^[a-f0-9]{64}$/.test(site)) return null;
    const entry = view.library?.entries.find(row => !row.archived && row.mode === "assessment" && row.key === site && row.established);
    if (entry) return {site, date: entry.date, index: entry.index, source: "Latest"};
    const pin = view.navigation?.history?.[0];
    return pin ? {site, date: pin.date, pinned: true, source: "Pinned"} : null;
}

// Recognize named defaults only in their original, unambiguous top-level project.
// A custom dashboard in Admin Insights is still a migration candidate.
const defaults = new Map([
    ["Admin Insights", {
        type: "Platform",
        workbooks: ["Admin Insights Starter"],
        datasources: ["Groups", "Permissions", "Site Content", "Subscriptions", "TS Events", "TS Users",
            "Job Performance", "Tokens", "Viz Load Times"],
    }],
    ["Samples", {type: "Sample", workbooks: ["Superstore", "World Indicators"], datasources: ["Superstore Datasource"]}],
    ["External Assets Default Project", {type: "Platform", workbooks: [], datasources: []}],
]);

export function contentScope(snapshot, include = false) {
    const tree = snapshot.project_tree ?? [];
    const ids = counts(tree, p => p.luid);
    const roots = tree.filter(p => p.luid && !p.parent_luid && defaults.has(p.name));
    const names = counts(roots, p => p.name);
    const folders = new Map(roots.filter(p => ids.get(p.luid) === 1 && names.get(p.name) === 1)
        .map(p => [p.luid, defaults.get(p.name)]));
    const project_tree = tree.map(p => ({...p, contentType: folders.get(p.luid)?.type ?? "Business"}));
    function classify(kind) {
        const key = item => JSON.stringify([item.project_luid, item.name]);
        const occurrences = counts(snapshot[kind], key);
        return snapshot[kind].map(item => {
            const folder = folders.get(item.project_luid);
            const contentType = folder?.[kind].includes(item.name) && occurrences.get(key(item)) === 1 ?
                folder.type : "Business";
            if (kind === "datasources" || contentType === "Business") return {...item, contentType};
            return {...item, contentType, tier: `${contentType} content`,
                tier_reason: `${contentType} content · Matches a Tableau default. Review any custom changes before excluding it.`};
        });
    }
    const estate = {...snapshot, project_tree, workbooks: classify("workbooks"), datasources: classify("datasources")};
    const business = item => item.contentType === "Business";
    const workbooks = estate.workbooks.filter(business);
    const datasources = estate.datasources.filter(business);
    const excluded = estate.workbooks.length - workbooks.length;
    const excludedSources = estate.datasources.length - datasources.length;
    if (include || (!excluded && !excludedSources)) return {estate, planning: estate, excluded, excludedSources};

    // Keep the producer's rank order (including ties), sparse limit and six-decimal coverage.
    const planning = {...estate, workbooks, datasources};
    if (excluded) {
        const measured = workbooks.every(b => b.views_lifetime != null && b.rank != null && b.cumulative_share != null);
        const total = workbooks.reduce((sum, b) => sum + (b.views_lifetime ?? 0), 0);
        planning.sparse = !measured || snapshot.sparse || total < Math.max(10, workbooks.length);
        planning.coverage = {80: null, 99: null};
        let running = 0;
        for (const [i, book] of workbooks.entries()) {
            running += book.views_lifetime ?? 0;
            book.rank = measured ? i + 1 : null;
            book.cumulative_share = measured && total ? Math.round(running / total * 1e6) / 1e6 : null;
            for (const target of [80, 99]) {
                if (book.cumulative_share >= target / 100) planning.coverage[target] ??= book.rank;
            }
        }
    }
    return {estate, planning, excluded, excludedSources};
}

export function scoreBreakdown(book, weights) {
    if (book.complexity == null) return null;
    const parts = Object.entries(weights).map(([field, weight]) =>
        ({field, weight, count: book[field], points: book[field] * weight}));
    // Old snapshots may have a score but not its inputs, or use a different scoring model.
    if (!parts.length || parts.some(part => part.count == null) ||
        parts.reduce((n, part) => n + part.points, 0) !== book.complexity) return null;
    return parts.sort((a, b) => b.points - a.points);
}

export function workbookUpdates(plan) {
    const rows = plan.workbooks.map(book => {
        const date = assessmentDate(book.updated_at) && assessmentDate(plan.assessed_at) &&
            book.updated_at <= plan.assessed_at ? book.updated_at : null;
        return {book, date, month: date?.slice(0, 7) ?? ""};
    });
    return rows.sort((a, b) => (b.date ?? "").localeCompare(a.date ?? "") ||
        a.book.name.localeCompare(b.book.name, undefined, {numeric: true}));
}

// assessed_at marks the inventory write, not the end of the Admin Insights check.
export function inventoryTiming(library) {
    if (!library?.configuredSite) return null;
    const minutes = library.entries
        .filter(row => row.key === library.configuredSite && row.mode === "assessment" && row.established &&
            row.created && assessmentDate(row.date))
        .map(row => (Date.parse(row.date) - Date.parse(row.created)) / 60000)
        .filter(value => value > 0 && Number.isFinite(value))
        .slice(0, 3);
    if (!minutes.length) return null;
    const low = Math.floor(Math.min(...minutes));
    const high = Math.ceil(Math.max(...minutes));
    const range = high === 1 ? "about a minute" : low && low !== high ? `${low}–${high} min` : `about ${high} min`;
    return `${minutes.length === 1 ? "Last inventory" : "Recent inventories"} on this site: ${range}`;
}

export function taskRemaining(activity, sample, updated) {
    if (!sample || !activity?.total || activity.current >= activity.total) return null;
    const completed = activity.current - sample.current;
    const duration = updated - sample.at;
    if (completed < 5 || duration < 5000) return null;
    // The survey announces the next workbook; the other counters report completed requests.
    const left = activity.total - activity.current + Number(activity.activity === "connections");
    const seconds = duration / 1000 * left / completed;
    return seconds < 60 ? "Under a minute left on this step" : `About ${Math.round(seconds / 60)} min left on this step`;
}

export function bindingHeadline(action) {
    if (action.gate === "data_binding" && action.kind === "human" && action.details?.length &&
        action.details.every(detail => detail.reason === "spec-unreadable"))
        return "Migration Cockpit can’t verify the data connection because the workbook definition is missing or unreadable. Confirm the source with its owner before repackaging.";
    if (action.gate === "not_packaged") return "Confirm what to include before creating the remaining packages.";
    if (action.gate === "START_READY") return "Check package readiness before comparing the Power BI report with Tableau.";
    if (action.gate === "reference_readiness") return "Check that the package includes the Tableau views needed for comparison.";
    return action.gate === "data_binding" && action.kind === "command" && action.command && action.details?.length === 0
        ? "Bind the retained package to its data folder" : action.headline;
}

export function affectedItems(env) {
    const ids = new Set(env.next_action?.affected_units ?? []);
    const units = env.units ?? [];
    if (!ids.size || units.length < 2) return null;
    const matched = units.filter(unit => ids.has(unit.unit));
    if (matched.length === units.length || matched.length !== ids.size ||
        new Set(matched.map(unit => unit.unit)).size !== ids.size) return null;
    const names = counts(units, unit => unit.name);
    return {
        label: matched.every(unit => unit.kind === "workbook") ? "Affected workbooks" : "Affected items",
        items: matched.map(unit => !unit.name ? unit.unit : names.get(unit.name) > 1 ? `${unit.name} · ${unit.unit}` : unit.name),
    };
}

export function unitEvidence(env, unit) {
    // Findings identify an engine unit, not a display name. Ambiguity stays at run level.
    const key = unit.unit;
    if (!key || unit.scope !== "scoped" || env.units.filter(row => row.unit === key).length !== 1) {
        return { findings: [], action: null };
    }
    const pkg = unit.package;
    const associated = pkg?.scope === "associated" && pkg.kind === unit.kind && pkg.unit === key && pkg.relative_path;
    const next = env.next_action;
    // Run-wide actions can include names of unscoped packages. Only repeat targeted guidance.
    const targeted = next?.gate === "not_packaged" ? !pkg :
        associated && ["data_binding", "reference_readiness"].includes(next?.gate);
    return {
        findings: associated ? (env.findings ?? []).filter(row => row.unit === key && row.source === pkg.relative_path) : [],
        action: targeted && next.affected_units?.includes(key) ? next : null,
    };
}

export function needsPanelRead(current, completed) {
    return current?.generation != null &&
        (completed > current.generation || (current.busy && completed === current.generation));
}

export function reconcileFilters(units, filters) {
    for (const field of ["stage", "kind"]) {
        if (!units.some(row => (row[field] ?? "unknown") === filters[field])) filters[field] = "";
    }
}

// Localize only the assessment diagnostic we can explain inside Lineage.
export function lineageOnly(snap) {
    const { assessment, planning, findings, next_action, recorded_failures, recorded_phases } = snap.envelope;
    const lineage = finding => finding.reason === "lineage_incomplete";
    return snap.mode === "assessment" && snap.state === "partial" && snap.exitCode === 1 &&
        assessment?.assessment === "established" && assessment.assessment_reason === "lineage_incomplete" &&
        !!planning && !planning.degraded && findings?.length === 1 && lineage(findings[0]) &&
        !recorded_failures?.length && !recorded_phases?.some(p => p.failed) &&
        next_action?.gate === "evidence_unassessable" && next_action.details?.every(lineage) === true;
}

function counts(items, label) {
    const totals = new Map();
    for (const item of items) {
        const key = label(item);
        totals.set(key, (totals.get(key) ?? 0) + 1);
    }
    return totals;
}

export function unitNames(units) {
    const name = row => row.name ?? row.unit ?? row.id;
    const names = counts(units, name);
    return row => {
        const key = row.id ?? row.unit ?? (row.scope_luid ? `Tableau ID: ${row.scope_luid}` : null);
        return names.get(name(row)) > 1 && key ? `${name(row)} · ${key}` : name(row);
    };
}

export function unscopedPackageLabel(pkg) {
    return `${pkg.relative_path} · ${pkg.kind ?? "unknown kind"} · ${pkg.unit ?? "unknown unit"} · Integrity: ${pkg.integrity_status ?? "unknown"}`;
}

export function projectLabels(plan) {
    const projects = new Map();
    for (const book of plan.workbooks) {
        if (book.project_luid && book.project) projects.set(book.project_luid, book.project);
    }
    for (const row of plan.project_tree ?? []) {
        const label = row.path_label ?? row.name;
        if (row.luid && label) projects.set(row.luid, label);
    }
    const names = counts(projects.values(), name => name);
    for (const [id, name] of projects) {
        if (names.get(name) > 1) projects.set(id, `${name} · ${id}`);
    }
    return projects;
}

// Names only determine how much context to display, never which records are linked.
export function displayNames(items, projects) {
    const names = counts(items, item => item.name);
    const qualify = item => {
        const project = projects.get(item.project_luid) || item.project;
        return names.get(item.name) > 1 ? `${item.name} · ${project || item.luid}` : item.name;
    };
    const qualified = counts(items, qualify);
    return item => {
        const text = qualify(item);
        return qualified.get(text) > 1 ? `${text} · ${item.luid}` : text;
    };
}

export function usageCuts(plan) {
    if (plan.sparse || plan.workbooks.some(b => b.views_lifetime == null || b.cumulative_share == null)) return [];
    return ["80", "99"].flatMap(target => {
        const book = plan.workbooks.find(b => b.rank === plan.coverage[target]);
        return book ? [{ target, rank: book.rank, share: book.cumulative_share }] : [];
    });
}

export function assessmentGuide(plan, incomplete, pending) {
    const books = plan.workbooks.length;
    const cut = !incomplete && !plan.degraded && books ? usageCuts(plan).find(c => c.target === "80") : null;
    const concentration = cut && Number.isInteger(cut.rank) && cut.rank > 0 && cut.rank <= books &&
        cut.share >= 0.8 && cut.share <= 1 ? {rank: cut.rank, fraction: cut.rank / books, share: cut.share} : null;
    const recorded = Math.max(0, plan.unresolved - pending);
    return {books, concentration, recorded, pending};
}

export function investigations(references) {
    const groups = new Map();
    for (const ref of references) {
        const ids = ref.candidates.map(c => c.luid);
        const complete = ref.name && ids.length && ids.every(Boolean) && new Set(ids).size === ids.length;
        const key = complete ? JSON.stringify([ref.name, ids.sort()]) : ref;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(ref);
    }
    return [...groups.values()];
}

export function selectionSummary(plan, shown) {
    const ids = new Set(shown.map(b => b.luid));
    const ambiguous = plan.ambiguous_references.filter(ref => ids.has(ref.workbook)).length;
    const sum = books => books.reduce((total, b) => total + (b.views_lifetime ?? 0), 0);
    const total = sum(plan.workbooks);
    const unknown = shown.filter(b => b.views_lifetime == null).length;
    const views = shown.length && unknown === shown.length ? null : sum(shown);
    const share = total && !plan.degraded && plan.workbooks.every(b => b.views_lifetime != null) ? views / total : null;
    return { ambiguous, views, share, unknown };
}

export function sortBooks(books, order, projects) {
    const value = (b, field) => field === "project" ? projects.get(b.project_luid) || b.project : b[field];
    return [...books].sort((a, b) => {
        for (const {field, descending} of order) {
            const left = value(a, field), right = value(b, field);
            if (left == null && right == null) continue;
            if (left == null || right == null) return left == null ? 1 : -1;
            const diff = typeof left === "number" ? left - right : left.localeCompare(right, undefined, {numeric: true});
            if (diff) return descending ? -diff : diff;
        }
        return 0;
    });
}

export function scatterLayout(books, width, height) {
    const measured = books.filter(b => b.complexity != null && b.views_lifetime != null);
    const highest = measured.reduce((high, b) => Math.max(high, b.complexity), 0);
    const mostViews = measured.reduce((high, b) => Math.max(high, b.views_lifetime), 0);
    const logMax = Math.log1p(mostViews);
    const y = views => Math.log1p(views) / (logMax || 1);
    const ticks = [{ views: 0, y: 0 }];
    for (let i = 1; i < 5; i++) {
        const views = Math.round(Math.expm1(logMax * i / 5));
        if ((y(views) - ticks.at(-1).y) * height >= 20 && (1 - y(views)) * height >= 20)
            ticks.push({ views, y: y(views) });
    }
    if (mostViews) ticks.push({ views: mostViews, y: 1 });
    const groups = [];
    for (const book of measured) {
        const x = book.complexity / (highest || 1);
        const bottom = y(book.views_lifetime);
        // Keep the first real point as the anchor. Never move a count to a bin centre.
        const group = groups.find(g => Math.abs(x - g.x) * width < 24 && Math.abs(bottom - g.y) * height < 24);
        if (group) group.books.push(book);
        else groups.push({ x, y: bottom, books: [book] });
    }
    return { highest, ticks, groups };
}

// Display filters never turn a name match into a dependency or an approved scope.
export function selectBooks(plan, filters, projects = projectLabels(plan)) {
    const { q, tier, source, project, min, max, coverage } = filters;
    const consumers = source ? new Set(plan.datasources.find(s => s.luid === source)?.consumers) : null;
    const query = q.trim().toLowerCase();
    return plan.workbooks.filter(book =>
        (!query || [book.name, projects.get(book.project_luid), book.project, book.luid].some(v => String(v ?? "").toLowerCase().includes(query))) &&
        (!tier || book.tier === tier) &&
        (!project || book.project_luid === project) &&
        (!consumers || consumers.has(book.luid)) &&
        (!coverage || (plan.coverage[coverage] != null && book.rank <= plan.coverage[coverage])) &&
        (min === "" || (book.complexity != null && book.complexity >= Number(min))) &&
        (max === "" || (book.complexity != null && book.complexity <= Number(max))));
}

// An operator-selected export stays in the panel. Never open the session database or scan sibling runs.
export function recordedCost(report, run) {
    const path = value => value.replaceAll("\\", "/").replace(/\/+$/, "");
    const matches = Array.isArray(report?.units) ? report.units.filter(row =>
        typeof row?.run_json === "string" && path(row.run_json) === `${path(run)}/run.json`) : [];
    if (matches.length !== 1) return { warning: "No unique match for this run in the report." };
    const [row] = matches;
    if (row.polluted !== false || !Array.isArray(row.shared_anchors) || row.shared_anchors.length || row.read_error)
        return { warning: "Attribution unavailable: shared, unrelated or incomplete records." };
    const data = row.incurred;
    const fields = ["event_count", "total_nano_aiu", "duration_ms", "wall_span_ms"];
    if (!["measured", "inferred", "partial"].includes(row.attribution_status) ||
        !fields.every(k => Number.isSafeInteger(data?.[k]) && data[k] >= 0) || !data.event_count)
        return { warning: "No attributable usage recorded. Cost is unknown." };
    return {
        attribution: row.attribution_status,
        aiu: data.total_nano_aiu / 1e9,
        calls: data.event_count,
        modelSeconds: data.duration_ms / 1000,
        spanSeconds: data.wall_span_ms / 1000,
    };
}
