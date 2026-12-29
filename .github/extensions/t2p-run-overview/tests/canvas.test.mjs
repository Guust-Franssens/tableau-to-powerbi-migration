import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import http from "node:http";
import { mkdtempSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { createPanel } from "../server.mjs";
import { readRun, summarize } from "../status.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tmp = realpathSync.native(mkdtempSync(path.join(tmpdir(), "t2p-canvas-")));
const python = process.platform === "win32" ? "python" : "python3";

// A fake run_status.py: prints `out` and exits with `code`, so adapter cases need no run on disk.
function fake(code, out) {
    const file = path.join(tmp, `fake-${Math.random().toString(36).slice(2)}.py`);
    writeFileSync(file, `import sys\nsys.stdout.write(${JSON.stringify(out)})\nsys.exit(${code})\n`);
    return file;
}
const abs = path.join(tmp, "run");
const read = (code, out) => readRun(abs, { script: fake(code, out) });

test("real CLI round trip on a synthetic run", async () => {
    const root = mkdtempSync(path.join(tmp, "syn-"));
    const run = execFileSync(python, [path.join(here, "make_synthetic_run.py"), root], { encoding: "utf8" }).trim();
    const snap = summarize(await readRun(run));
    assert.equal(snap.mode, "migration");
    assert.equal(snap.counts.total, 3);
    assert.ok(snap.state === "ok" || snap.state === "partial");
    assert.equal(snap.envelope.current_certification, "NOT_CHECKED");
});

for (const [name, code, out, expected] of [
    ["exit 0 with a recorded problem stays ok", 0, JSON.stringify({ schema_version: 2, units: [], findings: [{ code: "x" }] }), "ok"],
    ["exit 1 envelope is partial, not success", 1, JSON.stringify({ schema_version: 2, findings: [] }), "partial"],
    ["exit 2 envelope is partial", 2, JSON.stringify({ schema_version: 2, next_action: {} }), "partial"],
    ["no JSON is an error", 2, "usage: ...", "error"],
    ["unsupported schema is an error", 0, JSON.stringify({ schema_version: 3 }), "error"],
]) {
    test(name, async () => assert.equal((await read(code, out)).state, expected));
}

test("assessment run has no migration counts; refused run has no units; unknown denominator stays unknown", async () => {
    const assessment = summarize(await read(0, JSON.stringify({ schema_version: 2, intent: "assessment", assessment: {} })));
    assert.deepEqual([assessment.mode, assessment.counts], ["assessment", null]);
    assert.equal(summarize(await read(1, JSON.stringify({ schema_version: 2 }))).mode, "refused");
    const unknown = summarize(await read(0, JSON.stringify({ schema_version: 2, scope_denominator: null, units: [] })));
    assert.equal(unknown.envelope.scope_denominator, null);
    assert.equal(unknown.counts.total, 0);
});

test("relative, UNC and control-character run paths are rejected before any child runs", async () => {
    for (const bad of ["rel\\run", "\\\\server\\share\\run", `${abs}\u0000`, ""]) assert.equal((await readRun(bad)).state, "error");
});

test("overlapping refreshes: superseded caller returns the newest snapshot", async () => {
    let n = 0;
    const releases = [];
    const reader = (run) => new Promise((resolve) => { const i = n++; releases[i] = () => resolve({ run, observedAt: `t${i}`, state: "ok", exitCode: 0, envelope: { schema_version: 2, units: [] } }); });
    const panel = await createPanel({ run: null, readRun: reader });
    try {
        panel.state.run = "r";
        const a = panel.refresh();
        const b = panel.refresh();
        releases[1]();
        await b;
        releases[0]();
        await a;
        assert.equal(panel.state.snapshot.observedAt, "t1");
        assert.equal(panel.state.busy, false);
    } finally {
        await panel.close();
    }
});

test("panel API: key required, host bound, late result after reselect is dropped", async () => {
    let release;
    const gate = new Promise((resolve) => (release = resolve));
    const slow = async (run) => {
        if (run.endsWith("old")) await gate;
        return { run, observedAt: "t", state: "ok", exitCode: 0, envelope: { schema_version: 2, units: [{ name: run }] } };
    };
    const panel = await createPanel({ readRun: slow });
    const base = panel.url.split("?")[0];
    const headers = { "x-panel-key": panel.key, "content-type": "application/json" };
    try {
        assert.equal((await fetch(`${base}api/state`)).status, 401);
        const rebinding = await new Promise((resolve) => {
            const { port } = new URL(base);
            http.get({ host: "127.0.0.1", port, path: "/api/state", headers: { ...headers, host: "evil.example" } }, (res) => resolve(res.statusCode));
        });
        assert.equal(rebinding, 403);
        assert.equal((await fetch(`${base}..%2f..%2fextension.json`)).status, 404);
        for (const type of ["text/plain", "application/jsonp", undefined]) {
            const res = await fetch(`${base}api/refresh`, { method: "POST", headers: { "x-panel-key": panel.key, ...(type && { "content-type": type }) }, body: "{}" });
            assert.equal(res.status, 415);
        }
        const stale = panel.select("old");
        await panel.select("new");
        release();
        await stale;
        const state = await (await fetch(`${base}api/state`, { headers })).json();
        assert.equal(state.run, "new");
        assert.equal(state.snapshot.envelope.units[0].name, "new");
    } finally {
        await panel.close();
    }
});
