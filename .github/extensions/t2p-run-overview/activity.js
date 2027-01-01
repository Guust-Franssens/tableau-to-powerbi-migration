const key = new URLSearchParams(location.search).get("k");
history.replaceState(null, "", location.pathname);
const byId = id => document.getElementById(id);
const clock = new Intl.DateTimeFormat(undefined, {hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
let current;

function duration(ms) {
    const s = Math.max(0, Math.floor(ms / 1000));
    return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

function tick() {
    if (!current) return;
    const now = Date.now();
    byId("elapsed").textContent = duration(now - current.start);
    byId("signal").textContent = `Last activity: ${current.signal} · ${duration(now - current.last)} ago`;
    if (now - current.last > 120_000) byId("signal").textContent += " · No recent signal";
}

function show({since, current: agents, recent}) {
    current = agents[0];
    byId("feed").removeAttribute("data-off");
    byId("feed").textContent = "Connected";
    byId("since").textContent = `Watching since ${clock.format(since)}`;
    byId("role").textContent = current?.role ?? "This session";
    const task = current?.task ?? (recent.length ? "Watching for the next handoff" : "Watching for new agents");
    if (byId("task").textContent !== task) byId("task").textContent = task;
    byId("others").textContent = agents.length > 1 ? `Also open: ${agents.slice(1).map(a => a.role).join(", ")}` : "";
    if (current) tick();
    else {
        byId("elapsed").textContent = "";
        byId("signal").textContent = "Agents that started before this panel opened aren’t shown.";
    }
    byId("empty").hidden = recent.length > 0;
    byId("recent").replaceChildren(...recent.map(row => {
        const li = document.createElement("li");
        if (row.outcome !== "Returned") li.dataset.alert = "";
        const time = document.createElement("time");
        time.textContent = clock.format(row.end);
        const dot = document.createElement("span");
        dot.className = "marker";
        const text = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = row.role;
        const detail = document.createElement("div");
        detail.className = "note";
        detail.textContent = `${row.outcome} after ${duration(row.end - row.start)}`;
        text.append(title, detail);
        li.append(time, dot, text);
        return li;
    }));
}

async function read(path) {
    const response = await fetch(path, {headers: {"x-panel-key": key}, redirect: "error", cache: "no-store"});
    if (!response.ok) throw new Error("Activity unavailable");
    return response;
}

async function watch() {
    try {
        const stream = (await read("/api/updates")).body.getReader();
        try {
            while (!(await stream.read()).done) show(await (await read("/api/state")).json());
        } finally {
            await stream.cancel();
        }
    } catch {
        // Disconnected panels must not keep showing an agent as active.
    }
    current = null;
    byId("feed").dataset.off = "";
    byId("feed").textContent = "Reconnecting";
    byId("role").textContent = "This session";
    byId("task").textContent = "Activity unavailable";
    byId("elapsed").textContent = byId("others").textContent = "";
    byId("signal").textContent = "Check chat for updates. This does not stop the migration.";
    setTimeout(watch, 4000);
}

setInterval(tick, 1000);
watch();
