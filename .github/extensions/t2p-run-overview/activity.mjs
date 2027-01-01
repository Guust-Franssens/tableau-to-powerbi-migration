// Only fixed labels and local observation times cross the panel boundary.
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

export function watchActivity(session, publish) {
    const since = Date.now();
    const calls = new Map();
    const recent = [];
    let timer;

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
    return {
        snapshot: () => ({since, current: Array.from(calls.values(), call => call.row).reverse(), recent}),
        close() {
            unsubscribe();
            clearTimeout(timer);
        },
    };
}
