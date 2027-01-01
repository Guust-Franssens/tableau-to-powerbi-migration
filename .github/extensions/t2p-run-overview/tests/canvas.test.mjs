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
import { bindingHeadline, displayNames, lineageOnly, needsPanelRead, projectLabels, reconcileFilters, recordedCost, scatterLayout, selectBooks, unitEvidence, unitNames, unscopedPackageLabel, usageCuts } from "../workspace.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tmp = realpathSync.native(mkdtempSync(path.join(tmpdir(), "t2p-canvas-")));
const python = process.platform === "win32" ? "python" : "python3";

test("binding refusals survive even if a different package has an actionable command", () => {
    const refusal = {gate: "data_binding", kind: "human", headline: "Cannot establish data access", command: null, details: [{}]};
    assert.equal(bindingHeadline(refusal), refusal.headline);
    const mixed = {...refusal, kind: "command", command: "bind other"};
    assert.equal(bindingHeadline(mixed), refusal.headline);
    assert.match(bindingHeadline({...mixed, headline: "Bind with script", details: []}), /^Bind the retained package/);
});

test("a display-name collision, null or ambiguous identity never acquires another unit's action", () => {
    const pkg = {unit:"U001", kind:"workbook", relative_path:"packages/U001", scope:"associated"};
    const units = [{unit:"U001", scope:"scoped", kind:"workbook", package:pkg}, {unit:"U002", scope:"scoped", name:"U001"}, {unit:null}];
    const env = {units, findings:[{unit:"U001", source:pkg.relative_path}, {unit:null}], next_action:{gate:"data_binding",affected_units:["U001"]}};
    assert.equal(unitEvidence(env, units[0]).action, env.next_action);
    assert.deepEqual(unitEvidence(env, units[0]).findings, [env.findings[0]]);
    for (const unit of units.slice(1)) assert.deepEqual(unitEvidence(env, unit), {action:null, findings:[]});
    units.push({unit:"U001"});
    assert.deepEqual(unitEvidence(env, units[0]), {action:null, findings:[]});
});

test("an unscoped datasource cannot lend its findings or next step to a namesake workbook", () => {
    const book = {unit:"Sales", scope:"scoped", kind:"workbook", package:null};
    const env = {units:[book], findings:[{unit:"Sales", source:"packages/sales-source", code:"PACKAGE_DATA_ACCESS"}],
        unscoped_packages:[{unit:"Sales", kind:"datasource"}], next_action:{gate:"package_association",affected_units:["Sales"]}};
    assert.deepEqual(unitEvidence(env, book), {action:null, findings:[]});
    book.package = {unit:"Sales", scope:"associated", kind:"workbook", relative_path:"packages/sales-book"};
    assert.deepEqual(unitEvidence(env, book), {action:null, findings:[]});
});

test("a completion arriving during navigation supersedes a busy response of the same generation", () => {
    assert.ok(needsPanelRead({busy:true, generation:2}, 2));
    assert.ok(!needsPanelRead({busy:false, generation:2}, 2));
    assert.ok(!needsPanelRead({busy:true, generation:3}, 2));
    assert.ok(needsPanelRead({busy:false, generation:1}, 2));
});

test("refresh drops vanished stage and kind filters but retains the search", () => {
    const filters = {q:"sales", kind:"workbook", stage:"converted"};
    reconcileFilters([{kind:"workbook",stage:"packaged"}], filters);
    assert.deepEqual(filters, {q:"sales",kind:"workbook",stage:""});
    reconcileFilters([{kind:"datasource",stage:"packaged"}], filters);
    assert.equal(filters.kind, "");
});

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

async function migrationFixture(setup) {
    const root = mkdtempSync(path.join(tmp, "migration-"));
    const run = execFileSync(python, ["-B", "-c", `
import sys
from pathlib import Path
from make_synthetic_run import helpers as f
run = f._run(Path(sys.argv[1]))
${setup}
print(run)
`, root], {cwd: here, encoding: "utf8"}).trim();
    return summarize(await readRun(run));
}

test("same-name retained packages keep their own paths and integrity without becoming units", async () => {
    const {counts, envelope} = await migrationFixture(`
f._report(run, ())
f._package(run / "packages" / "Book")
f._package(run / "packages" / "batch" / "Book")
(run / "packages" / "batch" / "Book" / "README.md").unlink()`);
    assert.equal(counts.total, 0);
    assert.equal(envelope.inventory_scope, "established");
    assert.deepEqual(envelope.unscoped_packages.map(unscopedPackageLabel).sort(), [
        "packages/Book · workbook · Book · Integrity: clean",
        "packages/batch/Book · workbook · Book · Integrity: findings",
    ]);
    assert.deepEqual(envelope.findings.filter(f => f.code === "UNSCOPED_PACKAGE").map(f => f.source).sort(),
        ["packages/Book", "packages/batch/Book"]);
});

test("namesake units keep engine and allocated identities even when filtered to one row", async () => {
    const {envelope: {units}} = await migrationFixture(`
f._report(run, ("sales_east", "u0001", "Other"))
f._bridge(run, [f._occurrence("Sales", 0), f._occurrence("Sales", 1), f._occurrence("Sales", None)])
f.unit_ids.allocate_unit_ids(run, [f.unit_ids.UnitRequest(key="assets/sales.twbx", kind="workbook", name="Sales")])`);
    const name = unitNames(units);
    assert.deepEqual(units.filter(u => u.stage === "reported").map(name), ["Other", "Sales · sales_east", "Sales · u0001"]);
    assert.deepEqual(units.filter(u => u.id).map(name), ["Sales · u0001"]);
    assert.deepEqual(units.filter(u => !u.unit).map(name), ["Sales"]);
});

test("unmatched namesakes use sealed Tableau IDs only for workspace display, never for association", async () => {
    const {envelope} = await migrationFixture(`
import run_estate
f._report(run, ())
f._package(run / "packages" / "wb-east", unit="wb-east")
books = [{"name": "Sales", "project": p, "luid": "wb-" + p} for p in ("east", "west")]
f._bridge(run, run_estate._scope_occurrences({"workbooks": books, "required_datasources": []}, []))
assert all("scope_luid" not in row for row in f._both(run, 0)["units"])`);
    const {units} = envelope;
    assert.deepEqual(units.map(unitNames(units)), ["Sales · Tableau ID: wb-east", "Sales · Tableau ID: wb-west"]);
    for (const row of units) {
        assert.deepEqual([row.stage, row.unit, row.id, row.package], ["not_started", null, null, null]);
        assert.deepEqual(unitEvidence(envelope, row), {findings: [], action: null});
    }
});

test("assessment without HTML: reconciled planning data stays local and separate from migration counts", async () => {
    const root = mkdtempSync(path.join(tmp, "plan-"));
    const run = execFileSync(python, ["-B", path.join(here, "make_synthetic_run.py"), root, "--assessment"], { encoding: "utf8" }).trim();
    const snap = summarize(await readRun(run));
    assert.equal(snap.state, "ok");
    assert.equal(snap.mode, "assessment");
    assert.equal(snap.counts, null);
    const plan = snap.envelope.planning;
    assert.equal(snap.envelope.assessment.report, "not_requested");
    assert.deepEqual(plan.coverage, {80: 2, 99: 5});
    assert.deepEqual([plan.events, plan.unmapped, plan.published_views, plan.projects, plan.permissions[0]], [9, 1, 7, 2, 3]);
    assert.deepEqual(plan.locked_projects, ["Customers"]);
    assert.deepEqual(plan.events_by_type, [["authoring", 2], ["view", 7]]);
    assert.deepEqual(plan.events_by_day, [["2026-09-01", 5], ["2026-09-02", 4]]);
    assert.deepEqual(plan.datasources.filter(s => s.platform).map(s => s.name), ["TS Events"]);
    assert.equal(plan.embedded, 1);
    assert.deepEqual(plan.datasources.filter(s => s.consumers.length).map(s => [s.name, s.consumers]), [["Shared", ["wb-1", "wb-2"]]]);
    assert.equal(plan.unresolved, 0, "embedded data is not an unresolved published source");
    assert.equal(plan.workbooks[0].complexity_understated, 1);
    assert.doesNotMatch(JSON.stringify(plan), /OWNER-MUST-NOT-RENDER|url-|item_luid/);
    const filters = {q: "Customers", tier: "High", source: "ds-shared", min: "3", max: "", coverage: "80"};
    assert.deepEqual(selectBooks(plan, filters).map(b => b.luid), ["wb-2"]);
    assert.deepEqual(selectBooks(plan, {...filters, source: "unknown"}), []);
    assert.deepEqual(selectBooks(plan, {...filters, tier: "Medium"}), []);
    assert.deepEqual(selectBooks(plan, {...filters, project: "wrong"}), []);
});

test("a complexity range does not select an unknown score as zero", () => {
    const measured = {complexity: 0}, unknown = {complexity: null};
    const plan = {workbooks: [measured, unknown]};
    const filters = {q: "", min: "", max: "0"};
    assert.deepEqual(selectBooks(plan, filters), [measured]);
    assert.deepEqual(selectBooks(plan, {...filters, max: ""}), [measured, unknown]);
});

test("only a lone partial assessment lineage finding belongs inside the tab", () => {
    const finding = { reason: "lineage_incomplete" };
    const mixed = { reason: "report_stale" };
    const envelope = {
        intent: "assessment", assessment: {assessment: "established", assessment_reason: finding.reason},
        planning: {degraded: false}, findings: [finding],
        next_action: {gate: "evidence_unassessable", details: [finding]},
    };
    const snapshot = summarize({state: "partial", exitCode: 1, envelope});
    assert.ok(lineageOnly(snapshot));
    assert.equal(snapshot.state, "partial");
    for (const change of [
        {findings: [finding, mixed]}, {findings: [mixed]}, {planning: null}, {planning: {degraded: true}},
        {recorded_phases: [{failed: true}]},
        {recorded_failures: [{phase: "survey"}]}, {next_action: {...envelope.next_action, details: [mixed]}},
    ]) assert.equal(lineageOnly({...snapshot, envelope: {...envelope, ...change}}), false);
    assert.equal(lineageOnly({...snapshot, exitCode: 2}), false);
});

test("equal project leaves stay distinct and workbook search matches the displayed path", () => {
    const workbooks = ["p1", "p2"].map((project_luid, i) => ({luid: `w${i}`, name: "Orders", project_luid, project: null}));
    const project_tree = workbooks.map(b => ({luid: b.project_luid, name: "Finance"}));
    const plan = {workbooks, project_tree};
    const label = displayNames(workbooks, projectLabels(plan));
    assert.deepEqual(workbooks.map(label), ["Orders · Finance · p1", "Orders · Finance · p2"]);
    const search = q => selectBooks(plan, {q, min: "", max: ""});
    assert.deepEqual(search("finance"), workbooks);
    project_tree[0].path_label = "East / Finance";
    project_tree[1].path_label = "West / Finance";
    assert.deepEqual(search("WEST / Finance"), [workbooks[1]]);
    assert.equal(projectLabels(plan).get("p1"), "East / Finance");
});

test("a missing legacy label cannot erase the project name of another workbook with the same project ID", () => {
    const named = {project_luid: "p", project: "Finance"};
    const missing = {project_luid: "p", project: null};
    for (const workbooks of [[named, missing], [missing, named]]) {
        assert.deepEqual(selectBooks({workbooks}, {q: "finance", min: "", max: ""}), workbooks);
    }
});

test("duplicate labels use exact project IDs, with record IDs for legacy or indistinguishable projects", () => {
    const items = ["east", "west", "legacy", "west"].map((project_luid, i) =>
        ({name: "Orders", project_luid, luid: `source-${i}`, consumers: [`wb-${i}`]}));
    const name = displayNames(items, new Map([["east", "Europe"], ["west", "Americas"]]));
    assert.deepEqual(items.map(name), ["Orders · Europe", "Orders · Americas · source-1", "Orders · source-2", "Orders · Americas · source-3"]);
    const plan = {datasources: items, workbooks: [{luid: "wb-1"}, {luid: "wb-3"}]};
    assert.deepEqual(selectBooks(plan, {q: "", min: "", max: "", source: "source-3"}), [plan.workbooks[1]]);
});

test("coverage labels retain the recorded overshoot and both targets even at the same final rank", () => {
    const workbooks = [0.79, 0.96, 1].map((cumulative_share, i) => ({rank: i + 1, cumulative_share, views_lifetime: [79, 17, 4][i]}));
    const plan = {workbooks, coverage: {80: 2, 99: 3}};
    assert.deepEqual(usageCuts(plan), [{target: "80", rank: 2, share: 0.96}, {target: "99", rank: 3, share: 1}]);
    const shared = {workbooks: [{rank: 1, cumulative_share: 1, views_lifetime: 30}], coverage: {80: 1, 99: 1}};
    assert.deepEqual(usageCuts(shared), [{target: "80", rank: 1, share: 1}, {target: "99", rank: 1, share: 1}]);
    assert.deepEqual(usageCuts({...plan, sparse: true}), []);
    assert.deepEqual(usageCuts({...plan, workbooks: [...workbooks, {rank: 4, views_lifetime: null}]}), []);
});

test("the plot uses linear scores and count-labelled log1p views; unknown is not zero", () => {
    const books = [
        {complexity: 0, views_lifetime: 0}, {complexity: 10, views_lifetime: 9},
        {complexity: 20, views_lifetime: 99}, {complexity: null, views_lifetime: 200},
        {complexity: 90, views_lifetime: null},
    ];
    const {groups, ticks} = scatterLayout(books, 320, 154);
    assert.deepEqual(groups.map(g => [g.x, g.y]), [[0, 0], [0.5, 0.5], [1, 1]]);
    assert.equal(ticks[0].views, 0);
    assert.equal(ticks.at(-1).views, 99);
    assert.ok(ticks.length > 2);
    for (const {views, y} of ticks) assert.equal(Math.round(100 ** y - 1), views);
    assert.deepEqual(scatterLayout(books.slice(0, 1), 320, 154).ticks, [{views: 0, y: 0}]);
});

test("coincident and near points remain individually selectable after resizing", () => {
    const books = [0, 0, 5, 100].map((complexity, i) => ({luid: String(i), name: "Sales", complexity, views_lifetime: 0}));
    const groups = width => scatterLayout(books, width, 154).groups.map(g => g.books.map(b => b.luid));
    assert.deepEqual(groups(260), [["0", "1", "2"], ["3"]]);
    assert.deepEqual(groups(800), [["0", "1"], ["2"], ["3"]]);
    books[1].views_lifetime = 5;
    assert.deepEqual(groups(260), [["0", "2"], ["1"], ["3"]]);
});

test("only one exact, attributable exported run may supply combined cost", () => {
    const run = "C:\\private\\001-estate";
    const row = {
        run_json: `${run}\\run.json`, polluted: false, shared_anchors: [], attribution_status: "partial",
        incurred: {event_count: 3, total_nano_aiu: 1200000000, duration_ms: 9000, wall_span_ms: 16000},
    };
    const other = {...row, run_json: "C:\\other\\001-estate\\run.json"};
    assert.deepEqual(recordedCost({units: [row, other]}, run), {
        attribution: "partial", aiu: 1.2, calls: 3, modelSeconds: 9, spanSeconds: 16,
    });
    for (const units of [[other], [row, row], [{...row, polluted: true}], [{...row, shared_anchors: ["shared"]}],
        [{...row, incurred: {...row.incurred, event_count: 0}}], [{...row, attribution_status: "unattributed"}]]) {
        assert.ok(recordedCost({units}, run).warning);
    }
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

test("mounted clients receive a revision after agent refresh, without leaking state", async () => {
    let stage = "converted";
    const panel = await createPanel({run: abs, readRun: async () => ({state: "ok", envelope: {units: [{stage}]}})});
    const url = panel.url.split("?")[0];
    const headers = {"x-panel-key": panel.key};
    try {
        assert.equal((await fetch(`${url}api/updates`)).status, 401);
        const updates = await fetch(`${url}api/updates`, {headers});
        const reader = updates.body.pipeThrough(new TextDecoderStream()).getReader();
        assert.equal((await reader.read()).value, "1\n");
        stage = "packaged";
        await panel.refresh();
        assert.equal((await reader.read()).value, "2\n");
        const view = await (await fetch(`${url}api/state`, {headers})).json();
        assert.equal(view.snapshot.counts.byStage.packaged, 1);
        await reader.cancel();
    } finally {
        await panel.close();
    }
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
