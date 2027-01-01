export function bindingHeadline(action) {
    return action.gate === "data_binding" && action.kind === "command" && action.command && action.details?.length === 0
        ? "Bind the retained package to its data folder" : action.headline;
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
