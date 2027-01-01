// One loopback, read-only panel per canvas instance. Serves fixed static files and a small keyed API;
// it never maps request paths to the filesystem and never exposes anything but the run_status envelope.
import { randomBytes, timingSafeEqual } from "node:crypto";
import { readFileSync, renameSync, rmSync, unlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { join } from "node:path";
import { readRun as defaultReadRun, runPathProblem, summarize } from "./status.mjs";

const STATIC = {
    "/": ["index.html", "text/html; charset=utf-8"],
    "/app.js": ["app.js", "text/javascript; charset=utf-8"],
    "/workspace.mjs": ["workspace.mjs", "text/javascript; charset=utf-8"],
    "/analysis.mjs": ["analysis.mjs", "text/javascript; charset=utf-8"],
    "/estate.mjs": ["estate.mjs", "text/javascript; charset=utf-8"],
    "/estate.css": ["estate.css", "text/css; charset=utf-8"],
    "/style.css": ["style.css", "text/css; charset=utf-8"],
};
const MAX_BODY = 4096;

const asset = (name) => readFileSync(new URL(`./${name}`, import.meta.url));

// Only an explicit pin writes a pointer in the session workspace, never in either run.
function siteKey(snapshot) {
    const site = snapshot?.envelope?.site_context;
    if (!site || !/^[0-9a-f]{64}$/.test(site.site_key) || !["site", "catalogue"].includes(site.assessment_scope)) return null;
    if (snapshot.mode === "assessment") {
        if (site.assessment_scope !== "site" || !snapshot.envelope.planning?.assessed_at) return null;
    } else if (snapshot.mode !== "migration") return null;
    return site.site_key;
}

export async function createPanel({ run = null, readRun = defaultReadRun, workspacePath } = {}) {
    const key = randomBytes(24).toString("hex");
    const state = { run, generation: 0, snapshot: null, busy: false };
    const listeners = new Set();
    const notify = () => {
        for (const response of listeners) response.write(`${state.generation}\n`);
    };
    let returnRun = null;

    function pinPath() {
        const site = siteKey(state.snapshot);
        return site && workspacePath ? join(workspacePath, `t2p-assessment-${site}.json`) : null;
    }

    function pinned() {
        const file = pinPath();
        if (!file) return null;
        try {
            const data = JSON.parse(readFileSync(file, "utf8"));
            if (data.site !== siteKey(state.snapshot) || runPathProblem(data.run) || typeof data.date !== "string") {
                return { error: "Invalid assessment pin. Open the assessment and pin it again." };
            }
            return data;
        } catch (error) {
            return error.code === "ENOENT" ? null : { error: "Cannot read the pinned assessment pointer." };
        }
    }

    function navigation() {
        if (state.busy || !pinPath()) return {};
        const pin = pinned();
        const assessment = state.snapshot.mode === "assessment";
        return {
            canPin: assessment,
            pinned: assessment && pin?.run === state.run && pin?.date === state.snapshot.envelope.planning.assessed_at,
            assessmentDate: assessment ? null : pin?.date ?? null,
            canReturn: assessment && returnRun?.site === siteKey(state.snapshot),
            error: pin?.error,
        };
    }

    function savePin(remove) {
        const file = pinPath();
        if (!file || state.busy || state.snapshot.mode !== "assessment") return "Open a site assessment first.";
        const tmp = `${file}.${randomBytes(8).toString("hex")}.tmp`;
        try {
            if (remove) {
                if (!navigation().pinned) return "The pin changed. Refresh before removing it.";
                unlinkSync(file);
            } else {
                const data = { run: state.run, site: siteKey(state.snapshot), date: state.snapshot.envelope.planning.assessed_at };
                writeFileSync(tmp, JSON.stringify(data), { flag: "wx", mode: 0o600 });
                renameSync(tmp, file);
            }
            return null;
        } catch {
            rmSync(tmp, { force: true });
            return "Could not update the session’s assessment pin.";
        }
    }

    async function switchView(assessment) {
        const site = siteKey(state.snapshot);
        const target = assessment ? pinned() : returnRun;
        if (!site || state.busy || target?.site !== site || assessment !== (state.snapshot.mode === "migration")) {
            return "No matching saved run for this site.";
        }
        const generation = ++state.generation;
        const next = summarize(await readRun(target.run));
        if (generation !== state.generation) return null;
        if (siteKey(next) !== site || next.mode !== (assessment ? "assessment" : "migration") ||
            (assessment && next.envelope.planning.assessed_at !== target.date)) {
            return "Saved run missing, changed or incompatible. Open it explicitly to review.";
        }
        returnRun = assessment ? { site, run: state.run } : null;
        state.run = target.run;
        state.snapshot = next;
        notify();
        return null;
    }

    // The latest request wins; a superseded caller waits for the winner instead of returning old data.
    let latest = Promise.resolve();
    async function refresh() {
        const generation = ++state.generation;
        if (!state.run) {
            state.snapshot = null;
            state.busy = false;
            notify();
            return;
        }
        state.busy = true;
        const mine = (async () => {
            const snapshot = summarize(await readRun(state.run));
            if (generation !== state.generation) return;
            state.snapshot = snapshot;
            state.busy = false;
            notify();
        })();
        latest = mine;
        await mine;
        while (generation !== state.generation && state.busy) await latest;
    }

    async function select(next) {
        returnRun = null;
        state.run = next;
        state.snapshot = null;
        await refresh();
    }

    const view = () => ({ run: state.run, generation: state.generation, busy: state.busy, snapshot: state.snapshot, navigation: navigation() });

    const authorized = (req) => {
        const given = Buffer.from(String(req.headers["x-panel-key"] ?? ""));
        const want = Buffer.from(key);
        return given.length === want.length && timingSafeEqual(given, want);
    };

    const readBody = (req) =>
        new Promise((resolve, reject) => {
            let size = 0;
            const chunks = [];
            req.on("data", (chunk) => {
                size += chunk.length;
                if (size > MAX_BODY) return reject(new Error("body too large"));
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
        if (req.method === "GET" && STATIC[pathname]) {
            res.setHeader("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'");
            return send(200, asset(STATIC[pathname][0]), STATIC[pathname][1]);
        }
        if (!pathname.startsWith("/api/")) return json(404, { error: "not found" });
        if (!authorized(req)) return json(401, { error: "unauthorized" });

        if (req.method === "GET" && pathname === "/api/state") return json(200, view());
        if (req.method === "GET" && pathname === "/api/updates") {
            // Signal completed reads only. The client fetches state through the same keyed API.
            res.writeHead(200, { "Content-Type": "text/plain", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" });
            res.write(state.busy ? "\n" : `${state.generation}\n`);
            listeners.add(res);
            res.on("close", () => listeners.delete(res));
            return;
        }
        if (req.method === "POST" && ["/api/refresh", "/api/select", "/api/navigate"].includes(pathname)) {
            if (String(req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase() !== "application/json") return json(415, { error: "json only" });
            let body;
            try {
                body = JSON.parse((await readBody(req)) || "{}");
            } catch {
                return json(400, { error: "invalid body" });
            }
            if (pathname === "/api/navigate") {
                if (body?.run !== state.run || body?.generation !== state.generation) {
                    return json(200, { ...view(), notice: "Run changed. Review the current selection." });
                }
                const { action } = body;
                if (!["pin", "unpin", "assessment", "migration"].includes(action)) return json(400, { error: "invalid action" });
                const notice = ["pin", "unpin"].includes(action) ? savePin(action === "unpin") : await switchView(action === "assessment");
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
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const url = `http://127.0.0.1:${server.address().port}/?k=${key}`;
    if (run) await refresh();
    function close() {
        for (const response of listeners) response.end();
        return new Promise(resolve => server.close(resolve));
    }
    return { server, url, key, state, select, refresh, close };
}
