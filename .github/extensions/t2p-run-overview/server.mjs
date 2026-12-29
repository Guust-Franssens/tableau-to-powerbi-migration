// One loopback, read-only panel per canvas instance. Serves fixed static files and a small keyed API;
// it never maps request paths to the filesystem and never exposes anything but the run_status envelope.
import { randomBytes, timingSafeEqual } from "node:crypto";
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { readRun as defaultReadRun, summarize } from "./status.mjs";

const STATIC = {
    "/": ["index.html", "text/html; charset=utf-8"],
    "/app.js": ["app.js", "text/javascript; charset=utf-8"],
    "/workspace.mjs": ["workspace.mjs", "text/javascript; charset=utf-8"],
    "/analysis.mjs": ["analysis.mjs", "text/javascript; charset=utf-8"],
    "/style.css": ["style.css", "text/css; charset=utf-8"],
};
const MAX_BODY = 4096;

const asset = (name) => readFileSync(new URL(`./${name}`, import.meta.url));

export async function createPanel({ run = null, readRun = defaultReadRun } = {}) {
    const key = randomBytes(24).toString("hex");
    const state = { run, generation: 0, snapshot: null, busy: false };

    // The latest request wins; a superseded caller waits for the winner instead of returning old data.
    let latest = Promise.resolve();
    async function refresh() {
        const generation = ++state.generation;
        if (!state.run) {
            state.snapshot = null;
            state.busy = false;
            return;
        }
        state.busy = true;
        const mine = (async () => {
            const snapshot = summarize(await readRun(state.run));
            if (generation !== state.generation) return;
            state.snapshot = snapshot;
            state.busy = false;
        })();
        latest = mine;
        await mine;
        while (generation !== state.generation && state.busy) await latest;
    }

    async function select(next) {
        state.run = next;
        state.snapshot = null;
        await refresh();
    }

    const view = () => ({ run: state.run, busy: state.busy, snapshot: state.snapshot });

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
        if (req.method === "POST" && (pathname === "/api/refresh" || pathname === "/api/select")) {
            if (String(req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase() !== "application/json") return json(415, { error: "json only" });
            let body;
            try {
                body = JSON.parse((await readBody(req)) || "{}");
            } catch {
                return json(400, { error: "invalid body" });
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
    return { server, url, key, state, select, refresh, close: () => new Promise((resolve) => server.close(() => resolve())) };
}
