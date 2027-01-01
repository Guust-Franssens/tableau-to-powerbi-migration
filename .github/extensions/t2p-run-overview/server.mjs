// One loopback panel per instance. Only confirmed local history actions may remove a run.
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { once } from "node:events";
import { lstatSync, readFileSync, renameSync, rmSync, unlinkSync, unwatchFile, watchFile, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { join, relative } from "node:path";
import { readRun as defaultReadRun, localRun, manageHistory, runPathProblem, summarize, workbookArtifact } from "./status.mjs";
import { projectIndex } from "./estate.mjs";
import { assessmentDate, contentScope, projectLabels } from "./workspace.mjs";
import { configurationFile, planRequest, runAssessment, saveConnection } from "./assessment.mjs";
import { watchActivity } from "./activity.mjs";

const STATIC = {
    "/": ["index.html", "text/html; charset=utf-8"],
    "/app.js": ["app.js", "text/javascript; charset=utf-8"],
    "/workspace.mjs": ["workspace.mjs", "text/javascript; charset=utf-8"],
    "/plan.mjs": ["plan.mjs", "text/javascript; charset=utf-8"],
    "/analysis.mjs": ["analysis.mjs", "text/javascript; charset=utf-8"],
    "/access.mjs": ["access.mjs", "text/javascript; charset=utf-8"],
    "/access.css": ["access.css", "text/css; charset=utf-8"],
    "/lineage.mjs": ["lineage.mjs", "text/javascript; charset=utf-8"],
    "/estate.mjs": ["estate.mjs", "text/javascript; charset=utf-8"],
    "/estate.css": ["estate.css", "text/css; charset=utf-8"],
    "/style.css": ["style.css", "text/css; charset=utf-8"],
};
const ACTIVITY_STATIC = {
    "/": ["activity.html", "text/html; charset=utf-8"],
    "/activity.js": ["activity.js", "text/javascript; charset=utf-8"],
    "/style.css": STATIC["/style.css"],
};
const MAX_BODY = 4096;

const asset = (name) => readFileSync(new URL(`./${name}`, import.meta.url));

function csvCell(value) {
    const text = String(value ?? "");
    const guard = typeof value === "string" && /^(?:\s*[=+\-@＝＋－＠]|[\t\r\n])/.test(text) ? "'" : "";
    return `"${guard}${text.replaceAll('"', '""')}"`;
}

function inventoryCsv(snapshot, indices) {
    const {estate: plan} = contentScope(snapshot, true);
    const projects = projectLabels({...plan, project_tree: projectIndex(plan).items});
    const rows = [["Project path", "Workbook", "Workbook ID", "Lifetime views", "Complexity", "Proposed tier",
        "Tier provisional", "Complexity may be understated", "Ambiguous references", "Content type"]];
    const refs = new Map();
    for (const ref of plan.ambiguous_references) refs.set(ref.workbook, (refs.get(ref.workbook) ?? 0) + 1);
    for (const i of indices) {
        const book = plan.workbooks[i];
        rows.push([projects.get(book.project_luid) || book.project, book.name, book.luid, book.views_lifetime,
            book.complexity, book.tier, book.contentType === "Business" && (plan.tiers_provisional || plan.sparse),
            book.complexity_understated, refs.get(book.luid) ?? 0, book.contentType]);
    }
    return "\uFEFF" + rows.map(row => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

// Observations are annotations, never a replacement for surveyed links or migration authority.
function recordedReview(workspacePath, site, run, plan) {
    if (!plan?.ambiguous_references?.length) return null;
    const invalid = {warning: "Recorded investigation is invalid or belongs to another assessment."};
    try {
        const report = JSON.parse(readFileSync(join(workspacePath, `t2p-lineage-${site}.json`), "utf8"));
        if (report?.version !== 1 || report.run !== run || report.site !== site || report.assessed_at !== plan.assessed_at ||
            typeof report.date !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(report.date) ||
            !Number.isFinite(Date.parse(report.date)) ||
            Date.parse(report.date) < Date.parse(plan.assessed_at) || !Array.isArray(report.rows) ||
            report.rows.length !== plan.ambiguous_references.length) return invalid;
        const key = (ref, ids) => JSON.stringify([ref.workbook, ref.name, [...ids].sort()]);
        const byKey = new Map(report.rows.map(row => [key(row, row.candidates), row]));
        const rows = [];
        for (const ref of plan.ambiguous_references) {
            const ids = ref.candidates.map(c => c.luid);
            const id = key(ref, ids);
            const row = byKey.get(id);
            if (!ref.workbook || !ref.name || !row || ids.length < 2 || !ids.every(Boolean) || new Set(ids).size !== ids.length) return invalid;
            byKey.delete(id);
            if (row.state === "matched" && ids.includes(row.provider)) rows.push({state: "matched", provider: row.provider});
            else if (["timestamp", "route"].includes(row.state) && !row.provider) rows.push({state: row.state});
            else return invalid;
        }
        return {date: new Date(report.date).toISOString(), rows};
    } catch (error) {
        return error.code === "ENOENT" ? null : invalid;
    }
}

function siteKey(snapshot) {
    const site = snapshot?.envelope?.site_context;
    if (!site || !/^[0-9a-f]{64}$/.test(site.site_key) || !["site", "catalogue"].includes(site.assessment_scope)) return null;
    if (snapshot.mode === "assessment") {
        if (site.assessment_scope !== "site" || !assessmentDate(snapshot.envelope.planning?.assessed_at)) return null;
    } else if (snapshot.mode !== "migration") return null;
    return site.site_key;
}

function guideAsset(workspacePath, preferVideo) {
    for (const format of workspacePath ? (preferVideo ? ["mp4", "gif"] : ["gif"]) : []) {
        const path = join(workspacePath, "files", `tableau-cloud-guide.${format}`);
        try {
            const file = lstatSync(path);
            if (file.isFile() && file.nlink === 1 && file.size <= (format === "mp4" ? 8_000_000 : 2_000_000)) {
                const data = readFileSync(path);
                if (format === "mp4" && data.subarray(4, 8).toString() === "ftyp") return [data, "video/mp4"];
                if (format === "gif" && data.subarray(0, 6).toString() === "GIF89a") return [data, "image/gif"];
            }
        } catch (error) {
            if (error.code !== "ENOENT") throw error;
        }
    }
    return [asset("docs/tableau-token-guide.gif"), "image/gif"];
}

export async function createPanel({ run = null, readRun = defaultReadRun, workspacePath, sessionId, activitySession, assess = runAssessment, planAction = planRequest,
    save = saveConnection, resume, discover, artifact = workbookArtifact, historyAction = manageHistory } = {}) {
    const key = randomBytes(24).toString("hex");
    const state = { run, generation: 0, snapshot: null, busy: false };
    const listeners = new Set();
    const notify = () => {
        for (const response of listeners) response.write(`${state.generation}\n`);
    };
    let returnRun = null;
    let setup = null, revision = null, active = null;
    const canAssess = typeof sessionId === "string" && /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(sessionId);
    const publish = () => { state.generation++; notify(); };
    const activity = activitySession ? watchActivity(activitySession, publish) : null;
    let library = {entries: []};
    let configuredSite = null;
    let selectedEntry = null;
    let confirmation = null, changingHistory = false;
    const isOpen = folder => !!state.run && relative(folder, state.run) === "";

    async function reloadLibrary() {
        if (!discover) return;
        const generation = state.generation;
        const result = await discover();
        if (generation !== state.generation) return;
        const entries = result.entries.filter(row => /^[a-f0-9]{64}$/.test(row.key) &&
            (row.mode === "migration" || (row.mode === "assessment" && assessmentDate(row.date))));
        entries.sort((a, b) => (b.date ?? "").localeCompare(a.date ?? "") ||
            (b.created ?? "").localeCompare(a.created ?? "") || b.number - a.number || a.run.localeCompare(b.run));
        library = {...result, entries, skipped: (result.skipped || 0) + result.entries.length - entries.length};
    }

    function libraryView() {
        return {...library, configuredSite, entries: library.entries.map(({run: folder, stamp, ...row}, index) =>
            ({...row, index, current: isOpen(folder), manageable: !!stamp && localRun(folder)}))};
    }

    function matches(entry, snapshot) {
        return snapshot.run === entry.run && snapshot.mode === entry.mode && siteKey(snapshot) === entry.key &&
            (entry.mode === "migration" || snapshot.envelope.planning.assessed_at === entry.date);
    }

    async function openEntry(entry, automatic = false, fallback = false) {
        if (!entry || entry.archived || state.busy || setup?.running || setup?.editing) return "The selection is unavailable. Refresh to try again.";
        const generation = ++state.generation;
        const snapshot = summarize(await readRun(entry.run));
        if (generation !== state.generation) return null;
        if (!matches(entry, snapshot) || (automatic && snapshot.envelope.assessment?.assessment !== "established")) {
            return "This saved result changed or is no longer available. Refresh to update the list.";
        }
        watchSettings(false);
        revision = setup = returnRun = null;
        selectedEntry = entry;
        state.run = entry.run;
        state.snapshot = snapshot;
        state.notice = fallback ? "A newer assessment was unavailable. Showing the latest usable snapshot for this site." : null;
        publish();
        return null;
    }

    let watching = false, settingsDirty = false;
    function settingsChanged(file, previous) {
        // Node also reports an initial ENOENT. Don't redraw a form the user is filling in.
        if (!watching || (!file.nlink && !previous.nlink)) return;
        if (setup?.checking) settingsDirty = true;
        else if (!state.run && !setup?.running) void checkSettings();
    }
    function watchSettings(enabled) {
        if (watching === enabled) return;
        watching = enabled;
        if (enabled) watchFile(configurationFile, {interval: 1000, persistent: false}, settingsChanged);
        else unwatchFile(configurationFile, settingsChanged);
    }

    async function checkSettings(editOperation, openLatest = false, refreshLibrary = false) {
        const generation = ++state.generation;
        revision = null;
        setup = {checking: true, editing: !!editOperation};
        const loading = refreshLibrary ? reloadLibrary() : null;
        let operation = editOperation;
        let result;
        do {
            settingsDirty = false;
            result = await (operation ? operation() : assess(sessionId)).catch(() => ({error: "unavailable"}));
            if (generation !== state.generation) return;
            operation = null;
        } while (settingsDirty && !editOperation);
        await loading;
        if (generation !== state.generation) return;
        revision = result.replacement ?? result.revision;
        configuredSite = result.siteKey ?? null;
        setup = result.replacement ? {error: "target", saved: true} :
            result.error === "missing" ? {missing: true} : result.error ? {error: result.error} :
            {server: result.server, site: result.site, saved: result.saved === true};
        if (openLatest && configuredSite && revision) {
            const snapshots = library.entries.filter(row => !row.archived && row.mode === "assessment" && row.key === configuredSite);
            for (const [index, entry] of snapshots.entries()) {
                if (!entry.established) continue;
                const notice = await openEntry(entry, true, index > 0);
                if (!notice) return;
                state.notice = notice;
            }
        }
        watchSettings(!setup.saved && !["unsafe", "unavailable", "locked", "vault"].includes(setup.error));
        publish();
    }

    function collect() {
        watchSettings(false);
        const checked = revision;
        revision = null;
        const job = {server: setup.server, site: setup.site, started: Date.now(), running: true, stages: [], inventory: {}};
        const ticket = {job, sessionId};
        let lastPush = 0;
        let pending;
        const push = () => {
            clearTimeout(pending);
            pending = null;
            lastPush = Date.now();
            ticket.publish?.();
        };
        ticket.done = assess(sessionId, checked, event => {
            const now = Date.now();
            job.updated = now;
            if (event.run) job.run = event.run;
            else if (event.stage) {
                job.stages.push({...event, at: now});
                job.activity = null;
            } else if (event.inventory) job.inventory[event.inventory] = event.count;
            else {
                const repeated = job.activity?.activity === event.activity && job.activity.total === event.total &&
                    event.current >= job.activity.current;
                if (!repeated) job.sample = event.total ? {at: now, current: event.current} : null;
                job.activity = event;
                const delay = 250 - (now - lastPush);
                if (repeated && delay > 0 && event.current !== event.total) {
                    // The next Tableau request may be slow. Flush the last item even if nothing follows.
                    pending ??= setTimeout(push, delay);
                    return;
                }
            }
            push();
        }).finally(() => clearTimeout(pending));
        void track(ticket);
    }

    async function track(ticket) {
        const {job} = ticket;
        active = ticket;
        ticket.publish = publish;
        setup = job;
        publish();
        try {
            const result = await ticket.done;
            if (active !== ticket) return;
            if (result.error || !job.run || result.run !== job.run) {
                job.error = result.error || "unavailable";
                return;
            }
            const snapshot = summarize(await readRun(job.run));
            if (active !== ticket) return;
            if (snapshot.mode !== "assessment" || !snapshot.envelope?.planning) {
                job.error = "unavailable";
                return;
            }
            state.run = job.run;
            state.snapshot = snapshot;
            await reloadLibrary();
            if (active !== ticket) return;
            selectedEntry = library.entries.find(entry => entry.run === job.run) ?? null;
            setup = null;
            snapshot.scan = {duration: Date.now() - job.started, partial: result.partial || snapshot.state === "partial" ||
                !!snapshot.envelope.planning.degraded};
        } catch {
            if (active === ticket) job.error = "unavailable";
        } finally {
            if (active === ticket) {
                job.running = false;
                active = null;
                ticket.publish = null;
                publish();
            }
        }
    }

    function pinPath() {
        const site = siteKey(state.snapshot);
        return site && workspacePath ? join(workspacePath, `t2p-assessment-${site}.json`) : null;
    }

    function pins() {
        const file = pinPath();
        if (!file) return {entries: []};
        try {
            const raw = readFileSync(file, "utf8");
            const data = JSON.parse(raw);
            const all = Array.isArray(data) ? data : [data];
            const valid = all.filter(p => p?.site === siteKey(state.snapshot) && !runPathProblem(p.run) && assessmentDate(p.date));
            const entries = valid.filter(p => !localRun(p.run) || library.entries.some(e =>
                !e.archived && e.run === p.run && e.date === p.date && e.key === p.site));
            return { entries, valid, revision: createHash("sha256").update(raw).digest("hex"),
                error: valid.length !== all.length ? "Invalid assessment pointers omitted." : null };
        } catch (error) {
            return error.code === "ENOENT" ? {entries: []} : {entries: [], error: "Cannot read assessment history."};
        }
    }

    const isCurrent = p => p.run === state.run && p.date === state.snapshot.envelope.planning?.assessed_at;
    function navigation() {
        if (state.busy || !pinPath()) return {};
        const {entries, revision, error} = pins();
        const assessment = state.snapshot.mode === "assessment";
        return {
            canPin: assessment && (!error || !!revision),
            pinned: assessment && entries.some(isCurrent),
            assessmentDate: assessment ? null : entries[0]?.date ?? null,
            history: entries.map(p => ({run: p.run, date: p.date, current: assessment && isCurrent(p)})),
            revision, error,
            review: assessment ? recordedReview(workspacePath, siteKey(state.snapshot), state.run, state.snapshot.envelope.planning) : null,
            canReturn: assessment && returnRun?.site === siteKey(state.snapshot),
        };
    }

    function savePin(remove, history) {
        const file = pinPath();
        if (!file || state.busy || state.snapshot.mode !== "assessment") return "Open a site assessment first.";
        if (history.error && !history.revision) return history.error;
        if (remove && !history.entries.some(isCurrent)) return "The pin changed. Refresh before removing it.";
        const entries = (history.valid ?? history.entries).filter(p => p.run !== state.run);
        if (!remove) entries.unshift({ run: state.run, site: siteKey(state.snapshot), date: state.snapshot.envelope.planning.assessed_at });
        const tmp = `${file}.${randomBytes(8).toString("hex")}.tmp`;
        try {
            if (!entries.length) unlinkSync(file);
            else {
                writeFileSync(tmp, JSON.stringify(entries), { flag: "wx", mode: 0o600 });
                renameSync(tmp, file);
            }
            return null;
        } catch {
            rmSync(tmp, { force: true });
            return "Could not update the session’s assessment pin.";
        }
    }

    async function switchView(assessment, target) {
        const site = siteKey(state.snapshot);
        if (!site || state.busy || target?.site !== site || (!assessment && state.snapshot.mode !== "assessment")) {
            return "No matching saved run for this site.";
        }
        const generation = ++state.generation;
        const next = summarize(await readRun(target.run));
        if (generation !== state.generation) return null;
        if (siteKey(next) !== site || next.mode !== (assessment ? "assessment" : "migration") ||
            (assessment && next.envelope.planning.assessed_at !== target.date)) {
            return "Saved run missing, changed or incompatible. Open it explicitly to review.";
        }
        if (!assessment) returnRun = null;
        else if (state.snapshot.mode === "migration") returnRun = { site, run: state.run };
        state.run = target.run;
        state.snapshot = next;
        selectedEntry = null;
        state.notice = null;
        notify();
        return null;
    }

    // The latest request wins; a superseded caller waits for the winner instead of returning old data.
    let latest = Promise.resolve();
    async function refresh() {
        if (setup?.running || setup?.checking) return;
        const generation = ++state.generation;
        if (!state.run) {
            state.snapshot = null;
            state.busy = false;
            await reloadLibrary();
            if (generation !== state.generation) return;
            notify();
            return;
        }
        state.busy = true;
        const mine = (async () => {
            const [result] = await Promise.all([readRun(state.run), reloadLibrary()]);
            if (generation !== state.generation) return;
            const snapshot = summarize(result);
            if (selectedEntry && !matches(selectedEntry, snapshot)) {
                await select("", "The saved result moved or changed. Choose another from this workspace.");
                return;
            }
            state.snapshot = snapshot;
            state.busy = false;
            notify();
        })();
        latest = mine;
        await mine;
        while (generation !== state.generation && state.busy) await latest;
    }

    async function select(next, notice = null) {
        if (setup?.running || setup?.editing) return;
        watchSettings(false);
        revision = setup = null;
        selectedEntry = null;
        state.notice = notice;
        returnRun = null;
        state.run = next;
        state.snapshot = null;
        if (!next && canAssess) {
            state.busy = false;
            await checkSettings(null, false, true);
            return;
        }
        await refresh();
    }

    const canExport = () => !!workspacePath && !state.busy && state.snapshot?.mode === "assessment" && !!state.snapshot.envelope.planning;
    const canPlan = () => canAssess && !state.busy && state.snapshot?.mode === "assessment" && !!siteKey(state.snapshot);
    const canPrepare = () => canPlan() && library.entries.some(entry => !entry.archived && entry.established && matches(entry, state.snapshot));

    async function changeHistory(body) {
        if (state.busy || setup?.running || setup?.editing || setup?.checking || changingHistory ||
            body?.generation !== state.generation || !Number.isInteger(body.index)) return {error: "changed"};
        const {action, index, generation} = body;
        const entry = library.entries[index];
        if (!entry?.stamp || !localRun(entry.run) || !["archive", "restore", "preview", "delete"].includes(action) ||
            Object.keys(body).length !== (action === "delete" ? 4 : 3)) return {error: "invalid"};
        const ticket = confirmation;
        confirmation = null;
        const request = {action, run: entry.run, stamp: entry.stamp, archived: !!entry.archived};
        if (action === "delete") {
            if (!ticket || ticket.entry !== entry || ticket.generation !== generation || ticket.expires < Date.now() ||
                ticket.token !== body.confirmation) return {error: "changed"};
            request.fingerprint = ticket.fingerprint;
        }
        changingHistory = true;
        try {
            const result = await historyAction(request);
            if (result.error) return {error: result.error};
            if (action === "preview") {
                if (generation !== state.generation || !/^[a-f0-9]{64}$/.test(result.fingerprint)) return {error: "changed"};
                const {fingerprint, ...preview} = result;
                const token = randomBytes(24).toString("hex");
                confirmation = {entry, generation, fingerprint, token, expires: Date.now() + 120_000};
                return {preview, confirmation: token};
            }
            if (!result.done) return {error: "unavailable"};
            if (returnRun?.run === entry.run) returnRun = null;
            if (isOpen(entry.run) && action !== "restore") await select("");
            else {
                await reloadLibrary();
                publish();
            }
            return {done: true};
        } finally {
            changingHistory = false;
        }
    }

    async function updatePlan(body) {
        if (!canPlan() || body?.generation !== state.generation || body.run !== state.run) return {error: "stale"};
        const {action, revision: version, ids, sourceIds = []} = body;
        const {planning} = state.snapshot.envelope;
        if (!["read", "save", "prepare", "fresh", "model"].includes(action)) return {error: "invalid"};
        if (["prepare", "fresh", "model"].includes(action) && !canPrepare()) return {error: "scope"};
        function valid(values, inventory) {
            const available = new Map();
            for (const {luid} of inventory) available.set(luid, (available.get(luid) ?? 0) + 1);
            return Array.isArray(values) && values.length === new Set(values).size &&
                values.every(id => typeof id === "string" && /^[a-z0-9][a-z0-9_-]{0,127}$/i.test(id) && available.get(id) === 1);
        }
        const validPlan = (workbooks, sources = []) => valid(workbooks, planning.workbooks) && valid(sources, planning.datasources ?? []);
        if (action !== "read" && (!validPlan(ids, sourceIds) || (version !== null && !/^[a-f0-9]{32}$/.test(version)))) return {error: "invalid"};
        if (action === "model" && !sourceIds.includes(body.sourceId)) return {error: "scope"};
        const result = await planAction({action, revision: version, ids, sourceIds, session: sessionId,
            ...(action === "model" ? {sourceId: body.sourceId} : {}),
            run: state.run, site: siteKey(state.snapshot), date: planning.assessed_at});
        if (body.generation !== state.generation || body.run !== state.run) return {error: "stale"};
        if (!result.error && !validPlan(result.ids, result.sourceIds)) return {error: "scope"};
        return result;
    }

    const view = () => ({ run: state.run, generation: state.generation, busy: state.busy, snapshot: state.snapshot, navigation: navigation(), library: libraryView(), canExport: canExport(),
        canPlan: canPlan(), canPrepare: canPrepare(), canOpenPlan: canAssess,
        notice: state.notice, ...(!state.run && canAssess ? {setup, canAssess} : {}) });

    const authorized = (req) => {
        const given = Buffer.from(String(req.headers["x-panel-key"] ?? ""));
        const want = Buffer.from(key);
        return given.length === want.length && timingSafeEqual(given, want);
    };

    const readBody = (req, limit = MAX_BODY) =>
        new Promise((resolve, reject) => {
            let size = 0;
            const chunks = [];
            req.on("data", (chunk) => {
                size += chunk.length;
                if (size > limit) return reject(new Error("body too large"));
                chunks.push(chunk);
            });
            req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
            req.on("error", reject);
        });

    async function handle(req, res, hostHeader) {
        const send = (status, body, type = "application/json") => {
            res.writeHead(status, { "Content-Type": type, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" });
            res.end(body);
        };
        const json = (status, value) => send(status, JSON.stringify(value));
        const { pathname } = new URL(req.url, "http://x");

        if (req.headers.host !== hostHeader) return json(403, { error: "forbidden host" });
        const file = activity ? ACTIVITY_STATIC[pathname] : STATIC[pathname];
        if (req.method === "GET" && file) {
            res.setHeader("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' blob:; media-src blob:; base-uri 'none'; form-action 'none'");
            return send(200, asset(file[0]), file[1]);
        }
        if (!pathname.startsWith("/api/")) return json(404, { error: "not found" });
        if (!authorized(req)) return json(401, { error: "unauthorized" });
        if (activity) {
            if (req.method === "GET" && pathname === "/api/state") return json(200, activity.snapshot());
            if (req.method !== "GET" || pathname !== "/api/updates") return json(404, {error: "not found"});
        }
        if (req.method === "GET" && ["/api/token-guide", "/api/token-video"].includes(pathname))
            return send(200, ...guideAsset(workspacePath, pathname === "/api/token-video"));

        if (req.method === "GET" && pathname === "/api/state") return json(200, view());
        if (req.method === "GET" && pathname === "/api/updates") {
            // Signal completed reads only. The client fetches state through the same keyed API.
            res.writeHead(200, { "Content-Type": "text/plain", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" });
            res.write(state.busy ? "\n" : `${state.generation}\n`);
            listeners.add(res);
            res.on("close", () => listeners.delete(res));
            return;
        }
        const settingsRoute = ["/api/setup", "/api/assess", "/api/connection"].includes(pathname);
        if (req.method === "POST" && (settingsRoute || ["/api/refresh", "/api/select", "/api/navigate", "/api/export", "/api/library", "/api/history", "/api/plan", "/api/artifact"].includes(pathname))) {
            if (String(req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase() !== "application/json") return json(415, { error: "json only" });
            let body;
            try {
                body = JSON.parse((await readBody(req, ["/api/export", "/api/plan"].includes(pathname) ? 1024 * 1024 : MAX_BODY)) || "{}");
            } catch {
                return json(400, { error: "invalid body" });
            }
            if (pathname === "/api/history") {
                if (req.headers.origin !== `http://${hostHeader}`) return json(403, {error: "forbidden origin"});
                return json(200, await changeHistory(body));
            }
            if (changingHistory) return json(409, {error: "History is being updated."});
            if (pathname === "/api/artifact") {
                if (req.headers.origin !== `http://${hostHeader}`) return json(403, {error: "forbidden origin"});
                if (state.busy || state.snapshot?.mode !== "migration" || body?.generation !== state.generation)
                    return json(409, {error: "Refresh this batch."});
                const units = state.snapshot.envelope.units.filter(u => u.kind === "workbook" && u.id && u.id === body.unit);
                if (units.length !== 1 || Object.keys(body).length !== 4) return json(400, {error: "Invalid selection."});
                const [unit] = units;
                const open = body.action === "folder" && body.digest === null && unit.canOpenPackage;
                const image = body.action === "image" && typeof body.digest === "string" && /^[0-9a-f]{64}$/.test(body.digest) &&
                    unit.tableauViews?.some(view => view.digest === body.digest);
                if (!open && !image) return json(400, {error: "Artifact unavailable."});
                const data = await artifact(state.run, unit.id, body.digest);
                if (!data || state.generation !== body.generation) return json(409, {error: "Artifact unavailable."});
                if (image) return send(200, data, "image/png");
                return data.toString() === "opened" ? json(200, {opened: true}) : json(409, {error: "Folder unavailable."});
            }
            if (pathname === "/api/plan") {
                if (req.headers.origin !== `http://${hostHeader}`) return json(403, {error: "forbidden origin"});
                return json(200, await updatePlan(body));
            }
            if (pathname === "/api/library") {
                if (body?.generation !== state.generation || !Number.isInteger(body.index))
                    return json(200, {...view(), notice: "History changed. Review the selection again."});
                const notice = await openEntry(library.entries[body.index]);
                return json(200, {...view(), notice});
            }
            if (settingsRoute) {
                const saving = pathname === "/api/connection";
                if (!canAssess || state.run || state.busy || setup?.running || setup?.checking ||
                    req.headers.origin !== `http://${hostHeader}` || body?.generation !== state.generation ||
                    Object.keys(body).length !== (saving ? 6 : 1)) return json(409, {error: "Review the current panel before continuing."});
                if (pathname === "/api/setup") await checkSettings(null, false, true);
                else if (saving) {
                    const {server, site, tokenName, secret, replace} = body;
                    if (![server, site, tokenName, secret].every(value => typeof value === "string") ||
                        !secret || replace !== !!setup?.saved) return json(400, {error: "Invalid connection."});
                    const expected = replace ? revision : null;
                    await checkSettings(() => save({server, site, tokenName, secret}, expected));
                } else {
                    if (!revision || setup.error) return json(409, {error: "Tableau settings are incomplete."});
                    collect();
                }
                return json(200, view());
            }
            if (pathname === "/api/export") {
                if (!canExport() || body?.run !== state.run || body.generation !== state.generation)
                    return json(200, {error: "Assessment changed. Refresh before exporting."});
                const { indices } = body;
                const plan = state.snapshot.envelope.planning;
                if (!Array.isArray(indices) || !indices.length || indices.length !== new Set(indices).size ||
                    !indices.every(i => Number.isInteger(i) && i >= 0 && i < plan.workbooks.length))
                    return json(400, {error: "Invalid workbook selection."});
                const path = join(workspacePath, `workbooks-${randomBytes(6).toString("hex")}.csv`);
                writeFileSync(path, inventoryCsv(plan, indices), {flag: "wx", mode: 0o600});
                return json(200, {path, count: indices.length});
            }
            if (pathname === "/api/navigate") {
                if (body?.run !== state.run || body?.generation !== state.generation) {
                    return json(200, { ...view(), notice: "Run changed. Review the current selection." });
                }
                const { action } = body;
                if (!["pin", "unpin", "assessment", "migration"].includes(action)) return json(400, { error: "invalid action" });
                const history = pins();
                if (action !== "migration" && body.revision !== history.revision)
                    return json(200, {...view(), notice: "Assessment history changed. Review the selection again."});
                const notice = ["pin", "unpin"].includes(action) ? savePin(action === "unpin", history) :
                    await switchView(action === "assessment", action === "assessment" ? history.entries[body.index ?? 0] : returnRun);
                return json(200, { ...view(), notice });
            }
            if (pathname === "/api/select") await select(typeof body.run === "string" ? body.run.trim() : "");
            else await refresh();
            return json(200, view());
        }
        return json(404, { error: "not found" });
    }

    const server = createServer((req, res) => {
        handle(req, res, `127.0.0.1:${server.address().port}`).catch(() => {
            res.headersSent || res.writeHead(500, { "Content-Type": "application/json" });
            res.end('{"error":"internal"}');
        });
    });
    try {
        server.listen(0, "127.0.0.1");
        await once(server, "listening");
    } catch (error) {
        activity?.close();
        throw error;
    }
    const url = `http://127.0.0.1:${server.address().port}/?k=${key}`;
    if (activity) {
        return {url, key, activity, close};
    }
    if (run) await refresh();
    else if (canAssess && resume?.sessionId === sessionId) void track(resume);
    else if (canAssess) await checkSettings(null, true, true);
    else await reloadLibrary();
    function close() {
        state.generation++;
        activity?.close();
        watchSettings(false);
        if (active) active.publish = null;
        active = null;
        for (const response of listeners) response.end();
        return new Promise(resolve => server.close(resolve));
    }
    return { server, url, key, state, select, refresh, close, navigation, get active() { return active; } };
}
