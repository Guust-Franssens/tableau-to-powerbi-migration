const key = new URLSearchParams(location.search).get("k");
history.replaceState(null, "", location.pathname);
const byId = id => document.getElementById(id);
const clock = new Intl.DateTimeFormat(undefined, {hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
const quantity = new Intl.NumberFormat("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
let current, sessionStart;

function amount(value, symbol = "") {
    return value > 0 && value < 0.01 ? `<${symbol}0.01` : symbol + quantity.format(value);
}

function showUsage(usage) {
    sessionStart = usage?.started;
    const partial = usage?.status === "partial";
    const available = partial || usage?.status === "complete";
    const credits = byId("credits");
    credits.toggleAttribute("data-empty", !available);
    byId("credits-label").textContent = partial ? "AI credits · partial" : "Session AI credits";
    byId("usage-details").hidden = !available || partial;
    byId("breakdown").replaceChildren();
    byId("value").textContent = "";
    if (!available) {
        credits.textContent = usage?.status === "loading" ? "Loading" : "Not reported";
        return;
    }
    credits.textContent = amount(usage.credits);
    if (partial) {
        byId("value").textContent = "Session subtotal only. Some charges are missing.";
        return;
    }
    const {usdPerCredit, usdPerEuro, rateDate, usd, eur} = usage.estimate;
    byId("value").textContent = `${eur >= 0.01 ? "≈ " : ""}${amount(eur, "€")} list value · not a bill`;
    byId("basis").textContent = `GitHub list price: $${usdPerCredit} per credit (${amount(usd, "$")}). ` +
        `Fixed ECB rate: €1 = $${usdPerEuro} on ${rateDate}.`;
    if (!usage.breakdown.length) byId("breakdown").textContent = "No confirmed breakdown by agent.";
    for (const row of usage.breakdown) {
        const line = document.createElement("div");
        line.className = "split";
        const count = document.createElement("span");
        count.textContent = amount(row.credits);
        line.append(row.role, count);
        const share = document.createElement("div");
        share.className = "share";
        const bar = document.createElement("span");
        bar.style.width = `${usage.credits ? 100 * row.credits / usage.credits : 0}%`;
        share.append(bar);
        byId("breakdown").append(line, share);
    }
}

function duration(ms) {
    const s = Math.max(0, Math.floor(ms / 1000));
    return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

function tick() {
    const now = Date.now();
    const seconds = Math.max(0, Math.floor((now - sessionStart) / 1000));
    const pad = n => String(n).padStart(2, "0");
    byId("session-time").textContent = sessionStart == null ? "–"
        : `${Math.floor(seconds / 3600)}:${pad(Math.floor(seconds / 60) % 60)}:${pad(seconds % 60)}`;
    if (!current) return;
    byId("elapsed").textContent = duration(now - current.start);
    byId("signal").textContent = `Last activity: ${current.signal} · ${duration(now - current.last)} ago`;
    if (now - current.last > 120_000) byId("signal").textContent += " · No recent signal";
}

function show({since, current: agents, recent, usage}) {
    current = agents[0];
    showUsage(usage);
    tick();
    byId("feed").removeAttribute("data-off");
    byId("feed").textContent = "Connected";
    byId("since").textContent = `Watching since ${clock.format(since)}`;
    byId("role").textContent = current?.role ?? "This session";
    const task = current?.task ?? (recent.length ? "Watching for the next handoff" : "Watching for new agents");
    if (byId("task").textContent !== task) byId("task").textContent = task;
    byId("others").textContent = agents.length > 1 ? `Also open: ${agents.slice(1).map(a => a.role).join(", ")}` : "";
    if (!current) {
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
    showUsage(null);
    tick();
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
