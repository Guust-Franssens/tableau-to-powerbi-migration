// Only fixed labels, times and aggregate credit amounts cross the panel boundary.
const roles = new Map([
    ["tableau-migrator", ["Migration coordinator", "Coordinating the workbook migration"]],
    ["pbi-semantic-builder", ["Model builder", "Preparing the data model and calculations"]],
    ["pbi-report-builder", ["Report builder", "Refining the Power BI report"]],
    ["pbi-migration-validator", ["Independent reviewer", "Reviewing migration evidence"]],
]);
const signals = new Map([
    ["view", "Inspecting files or images"],
    ["rg", "Looking up project details"],
    ["grep", "Looking up project details"],
    ["glob", "Locating project files"],
    ["apply_patch", "Editing project files"],
    ["create", "Creating project files"],
    ["edit", "Editing project files"],
    ["skill", "Consulting authoring guidance"],
    ["powershell", "Running a local command"],
    ["read_powershell", "Checking command output"],
    ["task", "Delegating work"],
]);

const validAmount = value => Number.isSafeInteger(value) && value >= 0;
// Published GitHub list price and a dated ECB reference, not a live exchange rate (see README).
const price = {usdPerCredit: 0.01, usdPerEuro: 1.0585, rateDate: "31 Dec 2026"};

function roleCredits(metrics, total) {
    if (!metrics || typeof metrics !== "object" || Array.isArray(metrics)) return [];
    const amounts = new Map();
    let remaining = total;
    for (const [key, item] of Object.entries(metrics)) {
        const amount = item?.totalNanoAiu;
        if (!validAmount(amount) || amount > remaining) return [];
        if (Object.values(item.modelMetrics ?? {}).some(model =>
            model?.aiCreditsStatus !== undefined && model.aiCreditsStatus !== "complete")) return [];
        // Older hosts can use private invocation IDs as keys and repeat a role.
        const label = key === "main" ? "Main chat" : roles.get(item.agentName)?.[0] ?? "Other agents";
        amounts.set(label, (amounts.get(label) ?? 0) + amount);
        remaining -= amount;
    }
    if (remaining !== 0) return [];
    return Array.from(amounts, ([role, amount]) => ({role, credits: amount / 1e9}))
        .sort((a, b) => b.credits - a.credits);
}

export function sessionUsage(metrics) {
    const start = typeof metrics?.sessionStartTime === "string" ? Date.parse(metrics.sessionStartTime) : NaN;
    const started = Number.isFinite(start) && start <= Date.now() ? start : null;
    const status = metrics?.aiCreditsStatus;
    const amount = metrics?.totalNanoAiu;
    if (!validAmount(amount) || !["complete", "partial"].includes(status)) {
        return {started, status: "unavailable"};
    }
    // SDK session.usage.getMetrics is cumulative, including delegates and pre-open work.
    const credits = amount / 1e9;
    if (status === "partial") return {started, status, credits, breakdown: []};
    const usd = credits * price.usdPerCredit;
    return {started, status, credits, breakdown: roleCredits(metrics.agentMetrics, amount),
        estimate: {...price, usd, eur: usd / price.usdPerEuro}};
}

export function watchActivity(session, publish) {
    const since = Date.now();
    const calls = new Map();
    const recent = [];
    let timer;
    let usage = {status: "loading"};
    let closed = false, polling, deadline;

    function updateUsage(next) {
        if (closed || JSON.stringify(next) === JSON.stringify(usage)) return;
        usage = next;
        publish();
    }

    async function readUsage() {
        // Do not block the event stream or accumulate RPCs if a host stops responding.
        deadline = setTimeout(() => updateUsage({status: "unavailable"}), 5000);
        let next;
        try {
            next = sessionUsage(await session.rpc.usage.getMetrics());
        } catch {
            next = {status: "unavailable"};
        } finally {
            clearTimeout(deadline);
        }
        updateUsage(next);
        if (!closed) polling = setTimeout(readUsage, 10000);
    }

    function finish(id, outcome) {
        const call = calls.get(id);
        if (!call) return;
        calls.delete(id);
        recent.unshift({role: call.row.role, start: call.row.start, end: Date.now(), outcome});
        recent.length = Math.min(recent.length, 6);
    }

    const unsubscribe = session.on(({type, agentId, data, checkpoint}) => {
        if (checkpoint) return;
        if (type === "tool.execution_start" && agentId) {
            for (const call of calls.values()) {
                if (call.agentId !== agentId) continue;
                call.row.signal = signals.get(data.toolName) ?? "Agent activity";
                call.row.last = Date.now();
                timer ??= setTimeout(() => { timer = null; publish(); }, 750);
            }
            return;
        }
        if (type === "subagent.started") {
            const role = roles.get(data.agentName);
            if (!role || !data.toolCallId || calls.has(data.toolCallId)) return;
            const start = Date.now();
            calls.set(data.toolCallId, {agentId, row: {role: role[0], task: role[1], start, last: start, signal: "Started"}});
        } else if (type === "subagent.completed" || type === "subagent.failed") {
            if (!calls.has(data.toolCallId)) return;
            finish(data.toolCallId, type === "subagent.failed" ? "Failed" : data.cancelled ? "Interrupted" : "Returned");
        } else if ((type === "abort" && agentId) || type === "session.shutdown") {
            // A root turn can stop while its background migration continues.
            for (const [id, call] of calls) {
                if (type === "session.shutdown" || !agentId || call.agentId === agentId) finish(id, "Interrupted");
            }
        } else return;
        publish();
    });
    if (typeof session.rpc?.usage?.getMetrics === "function") void readUsage();
    else usage = {status: "unavailable"};
    return {
        snapshot: () => ({since, current: Array.from(calls.values(), call => call.row).reverse(), recent, usage}),
        close() {
            closed = true;
            unsubscribe();
            clearTimeout(timer);
            clearTimeout(polling);
            clearTimeout(deadline);
        },
    };
}
