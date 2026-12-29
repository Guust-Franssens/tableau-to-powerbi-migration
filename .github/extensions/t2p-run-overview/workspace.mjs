// Display filters never turn a name match into a dependency or an approved scope.
export function selectBooks(plan, filters) {
    const { q, tier, source, project, min, max, coverage } = filters;
    const consumers = source ? new Set(plan.datasources.find(s => s.luid === source)?.consumers) : null;
    const query = q.trim().toLowerCase();
    return plan.workbooks.filter(book =>
        (!query || [book.name, book.project, book.luid].some(v => String(v ?? "").toLowerCase().includes(query))) &&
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
