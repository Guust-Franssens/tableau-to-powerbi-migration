import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import http from "node:http";
import { mkdirSync, mkdtempSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { createPanel } from "../server.mjs";
import { activityFromLine } from "../assessment.mjs";
import { activePreparation, batchTimeline, canHandoff, conversionIssue, dispatcherRequest, migrationPlan, pathExplanation, planGroups, planProgress, preparationAction, selectableBooks } from "../plan.mjs";
import { readRun, summarize } from "../status.mjs";
import { affectedItems, bindingHeadline, displayNames, inventoryTiming, lineageOnly, needsPanelRead, projectLabels, reconcileFilters, recordedCost, scatterLayout, selectBooks, taskRemaining, unitEvidence, unitNames, unscopedPackageLabel, usageCuts } from "../workspace.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const tmp = realpathSync.native(mkdtempSync(path.join(tmpdir(), "t2p-canvas-")));
const python = process.platform === "win32" ? "python" : "python3";

test("artifact requests are scoped to the current generation, origin, unit and listed PNG", async t => {
    const digest = "a".repeat(64), calls = [];
    const units = [{kind:"workbook",id:"u0001",canOpenPackage:true,tableauViews:[{digest}]},
        {kind:"workbook", id:"u0002",tableauViews:[]}];
    const panel = await createPanel({run:tmp, readRun: async run => ({run,state:"ok",envelope:{units}}),
        artifact: async (...args) => { calls.push(args); return Buffer.from(args[2] ? "image" : "opened"); }});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const post = (changes, from=origin) => fetch(`${origin}/api/artifact`, {method:"POST",
        headers:{origin:from,"x-panel-key":panel.key,"content-type":"application/json"},
        body:JSON.stringify({action:"image",unit:"u0001",digest,generation:panel.state.generation,...changes})});
    for (const changes of [{unit:"u0002"},{generation:-1},{digest:null},{digest:"b".repeat(64)},
        {action:"folder",digest:null,path:tmp},{action:"folder",digest:null,unit:"u0002"}]) {
        assert.equal((await post(changes)).ok,false);
    }
    assert.equal((await post({action:"folder",digest:null},"https://other.invalid")).status,403);
    assert.equal(calls.length,0);
    assert.equal((await post({})).headers.get("content-type"),"image/png");
    assert.deepEqual(await (await post({action:"folder",digest:null})).json(),{opened:true});
    assert.deepEqual(calls,[[tmp,"u0001",digest],[tmp,"u0001",null]]);
});

test("package assembly, initial readiness and conversion quality are independent", () => {
    const pkg = {assembled:true, selfContained:true, hasSpec:true, state:"ready", readiness:"START_READY",
        assemblyExit:0, bindingExit:0, readinessExit:0};
    const row = {state:"prepared", unit:"u0001", package:pkg};
    assert.ok(canHandoff(row));
    assert.ok(!canHandoff({...row,state:"failed",bundleExit:8}));
    assert.ok(!canHandoff({...row,batchExit:4,bundleExit:0}));
    const repair = {...row, state:"failed", batchExit:3, bundleExit:3, collectionRun:"original"};
    const timeline = batchTimeline({batch:["pass","repair"], results:{pass:row,repair}, shared:true,
        operation:{stages:{bundle:"failed"},bundleExit:4}, stopped:"blocked", running:false});
    assert.deepEqual(timeline.delivery, {generated:2, assembled:2, ready:1});
    assert.match(timeline.messages.join(" "), /1 package saved for repair/);
    assert.equal(timeline.outcomes.readiness, "partial");
    assert.ok(!canHandoff(repair));
    for (const change of [{readiness:"READY"},{readinessExit:1},{bindingExit:3},{assemblyExit:5},{hasSpec:false}])
        assert.ok(!canHandoff({...row,package:{...pkg,...change}}));
    assert.equal(activePreparation({packaging:{id:"one",position:1,phase:"readiness"}}).key,"readiness");
    assert.doesNotMatch(bindingHeadline({gate:"not_packaged",headline:"Dispatch @tableau-migrator"}),/Dispatch|@/);
});

test("migration plan uses unique workbook IDs, never names or candidate references", async t => {
    const run = tmp, site = "a".repeat(64), date = "2026-12-29T00:00:00Z";
    const workbooks = ["one", "two", "duplicate", "duplicate", ""].map(luid => ({luid, name: "Same"}));
    assert.deepEqual([...selectableBooks(workbooks).keys()], ["one", "two"]);
    const calls = [];
    let local = false;
    const panel = await createPanel({run, sessionId: "11111111-1111-4111-8111-111111111111",
        readRun: async () => ({run, state: "ok", envelope: {intent: "assessment",
            site_context: {site_key: site, assessment_scope: "site"}, planning: {assessed_at: date, workbooks,
                datasources: [{luid: "sales"}, {luid: "dup"}, {luid: "dup"}]}}}),
        discover: async () => ({entries: local ? [{run, mode: "assessment", key: site, date, established: true}] : []}),
        planAction: async input => { calls.push(input); return {ids: input.ids}; }});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const post = async (action, ids, overrides = {}, from = origin) => (await fetch(`${origin}/api/plan`, {
        method: "POST", headers: {origin: from, "x-panel-key": panel.key, "content-type": "application/json"},
        body: JSON.stringify({action, ids, run, revision: null, generation: panel.state.generation, ...overrides}),
    })).json();
    assert.ok((await post("save", ["one"], {}, "https://other.invalid")).error);
    assert.ok((await post("save", ["one"], {generation: -1})).error);
    for (const ids of [["one", "one"], ["duplicate"], ["Same"], ["unknown"], [""]])
        assert.equal((await post("save", ids)).error, "invalid");
    assert.equal((await post("prepare", ["one"])).error, "scope");
    assert.equal((await post("fresh", ["one"])).error, "scope");
    assert.equal((await post("model", [], {sourceIds:["sales"], sourceId:"sales"})).error, "scope");
    assert.equal(calls.length, 0);
    assert.deepEqual(await post("save", ["one"]), {ids: ["one"]});
    local = true;
    await panel.refresh();
    assert.deepEqual(await post("prepare", ["one"], {site: "wrong", command: "ignored"}), {ids: ["one"]});
    assert.equal(calls[1].site, site);
    assert.equal(calls[1].command, undefined);
    await post("fresh", ["one"], {runFolder: "ignored"});
    assert.equal(calls.at(-1).action, "fresh");
    assert.equal(calls.at(-1).runFolder, undefined);
    for (const sourceIds of [["one"], ["dup"], ["sales", "sales"]])
        assert.equal((await post("save", [], {sourceIds})).error, "invalid");
    await post("save", [], {sourceIds: ["sales"]});
    assert.deepEqual(calls.at(-1).sourceIds, ["sales"]);
    assert.deepEqual(calls.at(-1).ids, []);
    assert.equal((await post("model", ["one"], {sourceIds:["sales"], sourceId:"one"})).error, "scope");
    await post("model", ["one"], {sourceIds:["sales"], sourceId:"sales", command:"ignored"});
    assert.equal(calls.at(-1).sourceId, "sales");
    assert.equal(calls.at(-1).command, undefined);
});

function planRenderer(t) {
    const previous = globalThis.document;
    globalThis.document = {querySelectorAll: () => []};
    t.after(() => { if (previous) globalThis.document = previous; else delete globalThis.document; });
    return (tag, props, ...items) => ({
        tag, ...props, children: items.flat(), dataset: {}, classList: {toggle() {}},
        get firstElementChild() { return this.children[0]; },
        append(...children) { this.children.push(...children); },
        replaceChildren(...children) { this.children = children; },
        querySelectorAll: () => [], matches: () => false,
    });
}

test("a model-only plan starts one explicit source and shows the last checked handoff", async t => {
    const h = planRenderer(t);
    const source = {luid:"sales", name:"Sales", consumers:[]};
    let started = false;
    const plan = migrationPlan(h, {canPrepare:true, run:"local", generation:1},
        {workbooks:[], datasources:[source], ambiguous_references:[]}, {
            included:new Set(), includedSources:new Set(["sales"]), sourceName:s => s.name, percent:String,
            api:async (_, body) => {
                if (body.action !== "read") {
                    assert.equal(body.action, "model");
                    assert.equal(body.sourceId, "sales");
                    assert.deepEqual(body.ids, []);
                    started = true;
                }
                const row = {state:"prepared", code:0, bundleExit:0, run:"run", unit:"Sales", package:{
                    state:"ready", assembled:true, selfContained:true, hasSpec:true, assemblyExit:0,
                    readiness:"START_READY", readinessExit:0}};
                return {ids:[], sourceIds:["sales"], results:{}, batch:[], revision:Number(started),
                    modelResults:started ? {sales:row} : {}};
            },
        });
    await new Promise(resolve => setImmediate(resolve));
    function find(label) {
        const nodes = [plan.draw()];
        for (const node of nodes) {
            if (node.children.includes(label)) return node;
            nodes.push(...node.children.filter(child => child?.tag));
        }
        return null;
    }
    assert.equal(started, false);
    assert.equal(find("Continue with Copilot"), null);
    await find("Prepare model").onclick();
    assert.equal(started, true);
    assert.ok(find("Ready for Copilot"));
    assert.ok(find("Continue with Copilot"));
    plan.dispose();
});

test("bulk undo preserves earlier picks and model and workbook selections have separate identities", async t => {
    const h = planRenderer(t);
    const books = ["a", "b", "c"].map(luid => ({luid, name: luid, views_lifetime: 1}));
    const source = {luid: "a", name: "Sales", consumers: ["a", "a", "b"]};
    const view = {run: "local", generation: 1};
    const saves = [];
    let ids = ["b"], sourceIds = [], revision = 0;
    const plan = migrationPlan(h, view, {workbooks: books, datasources: [source], ambiguous_references: []}, {
        included: new Set(["a", "b"]), inventory: new Map(), projectOf: () => "Project", bookName: b => b.name, percent: String,
        includedSources: new Set(["a"]), sourceName: s => s.name,
        api: async (_, body) => {
            if (body.action !== "read") {
                assert.equal(body.action, "save");
                assert.equal(body.revision, revision);
                saves.push(body.ids);
                ids = body.ids;
                sourceIds = body.sourceIds;
                revision++;
            }
            return {ids, sourceIds, revision, results: {}, batch: []};
        },
    });
    await new Promise(resolve => setImmediate(resolve));
    function click(label) {
        const nodes = [plan.draw(), plan.toast];
        for (const node of nodes) {
            if (node.tag === "button" && (node.textContent ?? node.children[0]) === label) return node.onclick();
            nodes.push(...node.children.filter(child => child?.tag));
        }
        assert.fail(`Missing ${label}`);
    }
    plan.addButton(books, "Add filtered").onclick();
    await view.savingPlan;
    click("Undo");
    await view.savingPlan;
    click("Clear all");
    click("Undo");
    await view.savingPlan;
    assert.deepEqual(saves, [["b", "a"], ["b"], [], ["b"]]);
    plan.sourceButton(source).onclick();
    await view.savingPlan;
    assert.deepEqual(ids, ["b"]);
    assert.deepEqual(sourceIds, ["a"]);
    const all = plan.selectAll(books).firstElementChild;
    assert.ok(all.indeterminate && !all.checked);
    all.checked = true;
    all.onchange();
    await view.savingPlan;
    all.syncPlan();
    assert.ok(all.checked && !all.indeterminate);
    assert.deepEqual(ids, ["b", "a"]);
    assert.ok(plan.selectAll([]).firstElementChild.disabled);
    const filtered = plan.selectAll([books[0]]).firstElementChild;
    assert.ok(filtered.checked);
    filtered.checked = false;
    filtered.onchange();
    await view.savingPlan;
    assert.deepEqual([ids, sourceIds], [["b"], ["a"]]);
    click("Add linked workbooks (1)");
    await view.savingPlan;
    assert.deepEqual(ids, ["b", "a"]);
    assert.deepEqual(sourceIds, ["a"]);
    const modelRows = plan.draw().children.filter(item => item.class === "plan-item model-item");
    assert.equal(modelRows.length, 1);
    assert.match(JSON.stringify(modelRows), /Downstream context only, not a report request: a, b\./);
    assert.match(JSON.stringify(modelRows), /Do not start report work/);
    click("Clear all");
    await view.savingPlan;
    assert.deepEqual([ids, sourceIds], [[], []]);
    click("Undo");
    await view.savingPlan;
    assert.deepEqual([ids, sourceIds], [["b", "a"], ["a"]]);
    plan.dispose();
});

test("batch progress counts processed workbooks separately from successful conversions", () => {
    const results = {a: {state: "failed"}, b: {state: "prepared"}, c: {state: "running"}, old: {state: "prepared"}};
    assert.deepEqual(planProgress({batch: ["a", "b", "c", "d"], results}), {done: 2, total: 4, prepared: 1, failed: 1, followUp: 0});
});

test("preparation advances within a workbook and never counts a failed conversion as queued", () => {
    const books = ["a", "b", "c"].map(luid => ({luid}));
    const state = {running: true, batch: ["a", "b", "c"], results: {
        a: {state: "failed", bundleExit: 3}, b: {state: "running", stages: {preflight: "ok", survey: "ok"}},
        c: {state: "queued"},
    }};
    const groups = planGroups(books, state);
    assert.deepEqual(groups.attention, [books[0]]);
    assert.deepEqual(groups.pending, [books[2]]);
    const active = activePreparation(state);
    assert.deepEqual([active.position, active.step, active.key], [2, 3, "assessment"]);
    state.results.b.stages.assessment = "ok";
    assert.equal(activePreparation(state).key, "harvest");
    assert.deepEqual(planProgress(state), {done: 1, total: 3, prepared: 0, failed: 0, followUp: 1});
    state.running = false;
    state.results.b.state = "interrupted";
    assert.deepEqual(planGroups(books, state).retry, [books[1]]);
    assert.deepEqual(planGroups(books, state).attention, [books[0]]);
});

test("shared progress reports a batch phase, not a fictional first workbook, and retains recovery references", () => {
    const state = {shared: true, running: true, batch: ["a", "b"], results: {
        a: {state: "running"}, b: {state: "running"},
    }, operation: {stages: {preflight: "ok", survey: "ok", assessment: "ok", harvest: "ok"}}};
    state.operation.progress = {harvest: {current: 21, total: 21}, reference: {current: 17, total: 68}};
    const active = activePreparation(state);
    assert.deepEqual([active.id, active.position, active.key], [null, null, "reference"]);
    assert.deepEqual(active.progress, {current: 17, total: 68});
    state.operation.isolating = true;
    assert.equal(activePreparation(state).progress, null);
    assert.match(activePreparation(state).activity, /smaller groups/);
    const request = dispatcherRequest({id: "a", unit: "u0001", run: "local", collectionRun: "original"});
    assert.match(request, /Bundle: local\\bundle/);
    assert.match(request, /References: original\\oracle/);
});

test("one failed workbook is named separately from the other 18 still in progress", async t => {
    const batch = Array.from({length:19}, (_, i) => `book${i}`);
    const results = Object.fromEntries(batch.map(id => [id, {state:"running", batchExit:4, stages:{}}]));
    results.book7 = {state:"failed", batchExit:1, collectionRun:"original", stages:{bundle:"failed"}};
    const state = {ids:batch, running:true, shared:true, batch, results, operation:{isolating:true, stages:{bundle:"failed"},
        reused:{harvest:{count:19, total:19}, reference:{count:65, total:66}}}};
    const live = batchTimeline(state);
    assert.equal(live.summary, "18 still in progress");
    assert.deepEqual(live.issues, ["book7"]);
    assert.deepEqual(live.reused, state.operation.reused);
    assert.match(conversionIssue(results.book7), /on its own/);
    const books = batch.map(luid => ({luid, name:luid === "book7" ? "Sales snapshot" : luid}));
    const plan = migrationPlan(planRenderer(t), {run:"local", generation:1},
        {workbooks:books, datasources:[], ambiguous_references:[]}, {
            inventory:new Map(), projectOf:() => "Project", bookName:b => b.name, elapsed:String,
            api:async () => state,
        });

    t.after(() => plan.dispose());
    await new Promise(resolve => setImmediate(resolve));
    const card = plan.draw().children.find(item => item["aria-label"] === "Current batch");
    const rendered = JSON.stringify(card);
    assert.match(rendered, /18 still in progress.*1 workbook needs attention.*Sales snapshot.*on its own/);
    assert.match(rendered, /✓ Reused.*65\/66 reused/);
    assert.doesNotMatch(rendered, /1 stopped|Waiting for an update/);
});

test("parallel packaging shows active jobs and current-attempt counts, not stale checks", async t => {
    const ids = ["a","b","c","d","e"];
    const state = {running:true, shared:true, ids, batch:ids, operation:{stages:{bundle:"failed"}},
        packaging:{id:"a", position:1, completed:0, total:4, assembled:2, checked:0, phase:"package",
            active:{a:"package", b:"readiness", c:"package", d:"readiness"}},
        results:Object.fromEntries(ids.map(id => [id, {id, state:"prepared", stages:{}}]))};
    state.results.e.state = "failed";
    state.results.d.package = {assembled:true, state:"check", checkedAt:123};
    const timeline = batchTimeline(state);
    assert.equal(timeline.outcomes.bundle,"partial");
    assert.equal(timeline.active.tasks.length,4);
    assert.deepEqual(timeline.issues,["e"]);
    assert.equal(timeline.summary,"4 still in progress");
    const books = ids.map(luid => ({luid, name:`Report ${luid}`}));
    const plan = migrationPlan(planRenderer(t), {run:"local", generation:1},
        {workbooks:books, datasources:[], ambiguous_references:[]}, {
            inventory:new Map(), projectOf:() => "Project", bookName:b => b.name, elapsed:String, api:async () => state,
        });
    t.after(() => plan.dispose());
    await new Promise(resolve => setImmediate(resolve));
    const card = plan.draw().children.find(item => item["aria-label"] === "Current batch");
    assert.match(JSON.stringify(card), /4 active.*Report a.*Report b.*2 more active.*Report c.*Report d/);
    const steps = card.children.find(item => item.class === "plan-track").children;
    assert.deepEqual(steps.slice(-2).map(step => step.firstElementChild["aria-valuenow"]),[2,0]);
});

test("incomplete capture stays visible through a continuing build and a stopped batch", () => {
    const operation = {run: "saved", stages: {preflight: "ok", survey: "ok", assessment: "ok", harvest: "ok", reference: "failed"},
        progress: {harvest: {current: 21, total: 21}, reference: {current: 15, total: 68}}};
    const plan = {shared: true, running: true, operation, batch: ["a", "b"], results: {a: {state:"running"}, b: {state:"running"}}};
    const during = batchTimeline(plan);
    assert.equal(during.active.key, "bundle");
    assert.equal(during.outcomes.reference, "failed");
    assert.match(during.messages.join(" "), /15 of 68 views processed.*continue from the downloaded files/);
    plan.running = false;
    plan.stopped = "blocked";
    plan.results.a.state = plan.results.b.state = "failed";
    operation.stages.bundle = "failed";
    operation.bundleExit = 1;
    const after = batchTimeline(JSON.parse(JSON.stringify(plan)));
    assert.equal(after.active, null);
    assert.equal(after.run, "saved");
    assert.equal(after.outcomes.package, undefined);
    assert.equal(after.outcomes.readiness, undefined);
    assert.ok(after.warning);
    assert.match(after.messages.join(" "), /15 of 68 views processed.*build failed/);
    operation.stages.bundle = "ok";
    assert.match(batchTimeline(plan).messages.join(" "), /build succeeded.*packaging was skipped/);
});

test("an isolated failure leaves ready siblings available and out of the next retry after reopen", () => {
    const books = ["rejected", "ready", "published"].map(luid => ({luid}));
    const plan = JSON.parse(JSON.stringify({shared: true, running: false, stopped: "blocked",
        batch: books.map(book => book.luid), operation: {run: "original", stages: {reference: "ok", bundle: "failed"}, bundleExit: 1},
        results: {
            rejected: {state: "failed", collectionRun: "original", batchExit: 1},
            ready: {state: "prepared", collectionRun: "original", unit: "u0001", batchExit: 0,
                package: {state: "ready", assembled: true, selfContained: true, hasSpec: true, assemblyExit: 0,
                    readiness: "START_READY", readinessExit: 0}},
            published: {state: "failed", collectionRun: "original", batchExit: 11},
        }}));
    const timeline = batchTimeline(plan);
    assert.equal(timeline.title, "Partially ready");
    assert.equal(timeline.summary, "1 prepared · 1 blocked at source verification · 1 build failed");
    assert.equal(timeline.run, "original");
    assert.deepEqual(timeline.outcomes, {reference: "ok", bundle: "partial", package: "partial", readiness: "partial"});
    assert.match(timeline.messages.join(" "), /Retry skips them/);
    const groups = planGroups(books, plan);
    assert.deepEqual(groups.prepared, [books[1]]);
    assert.deepEqual(groups.retry, [books[0], books[2]]);
    assert.equal(preparationAction(groups), "Retry failed steps (2)");
    plan.results.ready.package.readinessExit = 1;
    assert.notEqual(batchTimeline(plan).title, "Partially ready");
    assert.equal(batchTimeline(plan).outcomes.readiness, "failed");
    assert.equal(planProgress(plan).prepared, 0);
    assert.deepEqual(planGroups(books, plan).attention, [books[1]]);
});

test("a collision and a delivery block show retained builds without implying a package or handoff", () => {
    const batch = Array.from({length: 20}, (_, i) => String(i));
    const results = Object.fromEntries(batch.map(id => [id, {
        state: "failed", collectionRun: "original", batchExit: 4, projectGenerated: true,
    }]));
    results[0] = {state: "failed", batchExit: 1, collectionRun: "original"};
    results[19] = {state: "failed", batchExit: 6, bundleExit: 6, projectGenerated: true,
        package: {state: "delivery", assembled: false}};
    const plan = {batch, results, shared: true, running: false, stopped: "blocked",
        operation: {run: "original", stages: {reference: "ok", bundle: "failed"}, bundleExit: 1}};
    const timeline = batchTimeline(plan);
    assert.equal(timeline.summary, "19 of 20 projects built · 0 packaged");
    assert.deepEqual(timeline.outcomes, {reference: "ok", bundle: "partial", package: "blocked"});
    assert.deepEqual(timeline.delivery, {generated: 19, assembled: 0, ready: 0});
    assert.match(timeline.messages.join(" "), /18 workbooks as a group.*1 model had no usable data/);
    assert.match(conversionIssue(results[1]), /same calculation names/);
    assert.ok(!Object.values(results).some(canHandoff));
    delete results[1].projectGenerated;
    assert.equal(batchTimeline(plan).delivery.generated, null);
    assert.doesNotMatch(batchTimeline(plan).summary, /projects built/);
});

test("single-workbook timelines distinguish interruption, assembly and readiness", () => {
    const row = {state: "interrupted", stages: {harvest: "ok"}};
    const plan = {batch: ["one"], results: {one: row}, running: false, stopped: "interrupted"};
    assert.match(batchTimeline(plan).title, /interrupted/);
    plan.stopped = null;
    row.state = "prepared";
    row.package = {assembled: true, state: "spec"};
    const blocked = batchTimeline(plan);
    assert.equal(blocked.outcomes.package, "ok");
    assert.equal(blocked.outcomes.readiness, "failed");
    assert.match(blocked.messages.join(" "), /workbook definition/);
    row.unit = "u0001";
    Object.assign(row.package, {state: "ready", selfContained: true, hasSpec: true, assemblyExit: 0,
        readiness: "START_READY", readinessExit: 0});
    assert.equal(batchTimeline(plan).outcomes.readiness, "ok");
    assert.equal(batchTimeline(plan).warning, false);
});

test("a stopped batch distinguishes failed steps from newly selected work", () => {
    const rows = ["a", "b", "new"].map(luid => ({luid}));
    const state = {results: {
        a: {state: "failed", batchExit: 1, collectionRun: "original"},
        b: {state: "failed", batchExit: 11, collectionRun: "original"},
    }};
    assert.match(conversionIssue(state.results.a), /Conversion failed/);
    assert.match(conversionIssue(state.results.b), /verify its sources/);
    assert.equal(preparationAction(planGroups(rows.slice(0, 2), state)), "Retry failed steps (2)");
    assert.equal(preparationAction(planGroups(rows, state)), "Prepare 1 new · Retry 2");
    assert.equal(preparationAction(planGroups(rows.slice(2), state)), "Prepare 1 workbook");
});

test("conversion review distinguishes a projected minimum from a recorded refusal", () => {
    const limits = {file: {length: 262, ceiling: 259}, directory: {length: 250, ceiling: 247}};
    assert.match(pathExplanation({minimumPath: limits}), /shortest projected.*262 \/ 259.*250 \/ 247/);
    assert.match(pathExplanation({pathLimits: limits}), /Conversion stopped.*262 \/ 259/);
    assert.doesNotMatch(pathExplanation({problem: "path"}), /Projected characters/);
    assert.doesNotMatch(conversionIssue({state: "failed", short: true, bundleExit: 8}), /BLANK|\.json|folder/);
});

test("one preparation action includes path recovery and queued work but leaves review items alone", () => {
    const rows = ["a", "b", "c", "d", "e", "f"].map(luid => ({luid}));
    const groups = planGroups(rows, {results: {
        a: {state: "failed", problem: "path", bundleExit: 10}, b: {state: "queued"},
        c: {state: "failed", bundleExit: 8}, d: {state: "failed", bundleExit: 13},
        e: {state: "failed", short: true, batchExit: 10}, f: {state: "prepared"},
    }});
    assert.deepEqual(groups.pending, rows.slice(0, 2));
    assert.deepEqual(groups.attention, rows.slice(2, 5));
    assert.deepEqual(groups.prepared, rows.slice(5));
});

test("inventory timing uses only recent established assessments for this connection", () => {
    const scan = {mode: "assessment", key: "a", established: true, date: "2026-12-01T12:04:23Z",
        created: "2026-12-01T12:00:00+00:00", partial: true};
    const older = {...scan, created: "2026-12-01T11:00:00+00:00"};
    const entries = [{...older, key: "b"}, {...older, mode: "migration"}, {...older, established: false},
        {...scan, created: null}, {...scan, created: "2026-12-01T13:00:00Z"}];
    assert.equal(inventoryTiming({configuredSite: "a", entries}), null);
    entries.push(scan, {...scan, date: "2026-12-01T12:04:33Z"}, {...scan, date: "2026-12-01T12:04:30Z"}, older);
    assert.match(inventoryTiming({configuredSite: "a", entries}), /4–5 min/);
    assert.equal(inventoryTiming({entries}), null);
});

test("only show remaining time with a measured pace and account for in-flight survey requests", () => {
    const sample = {current: 0, at: 1000};
    const activity = {activity: "projectAccess", current: 5, total: 10};
    assert.equal(taskRemaining(activity, sample, 5999), null);
    assert.equal(taskRemaining({...activity, current: 4}, sample, 60000), null);
    assert.equal(taskRemaining(activity, sample, 56000), "Under a minute left on this step");
    assert.equal(taskRemaining({activity: "connections", current: 6, total: 11}, {current: 1, at: 1000}, 56000),
        "About 1 min left on this step");
    assert.equal(taskRemaining({...activity, current: 10}, sample, 56000), null);
});

test("live survey and collector updates expose only fixed activities and valid counts", () => {
    const survey = "[SURVEY] [12/93] PRIVATE workbook";
    assert.deepEqual(activityFromLine(survey, "survey"), {activity: "connections", current: 12, total: 93});
    assert.equal(activityFromLine(survey, "assessment"), null);
    assert.equal(activityFromLine("[SURVEY] [94/93] invalid", "survey"), null);
    assert.deepEqual(activityFromLine("[ATLAS] views 528", "assessment"), {inventory: "views", count: 528});
    assert.deepEqual(activityFromLine("[ATLAS] projectAccess 67/260", "assessment"),
        {activity: "projectAccess", current: 67, total: 260});
    assert.deepEqual(activityFromLine("[ATLAS] members 0/5", "assessment"),
        {activity: "members", current: 0, total: 5});
    for (const line of ["[ATLAS] projectAccess 2/1", "[ATLAS] views 2 private", "[ATLAS] members 0/0", "private error"]) {
        assert.equal(activityFromLine(line, "assessment"), null);
    }
});

test("walkthrough requires the panel key and falls back to GIF for a missing or invalid session video", async t => {
    const workspacePath = mkdtempSync(path.join(tmp, "media-"));
    mkdirSync(path.join(workspacePath, "files"));
    const file = path.join(workspacePath, "files", "tableau-cloud-guide.mp4");
    const panel = await createPanel({workspacePath});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const read = async name => (await fetch(`${origin}/api/${name}`, {headers: {"x-panel-key": panel.key}})).headers.get("content-type");
    assert.equal((await fetch(`${origin}/api/token-video`)).status, 401);
    assert.equal(await read("token-video"), "image/gif");
    writeFileSync(file, "not media");
    assert.equal(await read("token-video"), "image/gif");
    writeFileSync(file, "\x00\x00\x00\x18ftypisom");
    assert.equal(await read("token-video"), "video/mp4");
    assert.equal(await read("token-guide"), "image/gif");
});

test("welcome checks missing and incomplete settings locally, never while viewing a saved run", async t => {
    const results = [{error: "missing"}, {error: "configuration"}];
    const panel = await createPanel({sessionId: "11111111-1111-4111-8111-111111111111", run: tmp,
        readRun: async run => ({run, state: "ok", envelope: {units: []}}),
        assess: async (...args) => {
            assert.equal(args.length, 1);
            return results.shift();
        }});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const headers = {origin, "x-panel-key": panel.key, "content-type": "application/json"};
    const state = async () => (await fetch(`${origin}/api/state`, {headers})).json();
    assert.equal(results.length, 2);
    await panel.select("");
    const first = await state();
    assert.deepEqual(first.setup, {missing: true});
    const post = action => fetch(`${origin}/api/${action}`, {method: "POST", headers,
        body: JSON.stringify({generation: first.generation})});
    assert.equal((await post("assess")).status, 409);
    assert.deepEqual((await (await post("setup")).json()).setup, {error: "configuration"});
    assert.equal(results.length, 0);
});

test("an explicit save never echoes the secret, opens an editor or runs an assessment", async t => {
    const saves = [];
    const panel = await createPanel({sessionId: "11111111-1111-4111-8111-111111111111",
        assess: async () => ({error: "missing"}),
        save: async (fields, expected) => {
            saves.push([fields, expected]);
            return {...fields, saved: true, revision: "opaque-revision"};
        }});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const headers = {origin, "content-type": "application/json", "x-panel-key": panel.key};
    const post = (generation, fields, requestHeaders = headers) => fetch(`${origin}/api/connection`, {
        method: "POST", headers: requestHeaders, body: JSON.stringify({generation, ...fields}),
    });
    const fields = {server: "https://example.invalid", site: "retail", tokenName: "Atlas trial", secret: "fixture-only"};
    const request = {...fields, replace: false};
    const initial = panel.state.generation;
    assert.equal((await fetch(`${origin}/api/token-guide`)).status, 401);
    const gif = await fetch(`${origin}/api/token-guide`, {headers});
    assert.equal(gif.headers.get("content-type"), "image/gif");
    assert.equal(Buffer.from(await gif.arrayBuffer()).subarray(0, 6).toString(), "GIF89a");
    assert.equal((await post(initial, request, {...headers, origin: "https://example.invalid"})).status, 409);
    assert.equal((await post(initial, {...request, path: "other"})).status, 409);
    assert.equal((await post(initial, {...request, secret: ""})).status, 400);
    assert.equal(saves.length, 0);
    const created = await (await post(initial, request)).json();
    assert.deepEqual(created.setup, {server: fields.server, site: "retail", saved: true});
    assert.equal(created.run, null);
    assert.doesNotMatch(JSON.stringify(created), /fixture-only|opaque-revision|Atlas trial|configurationFile/);
    const state = await (await fetch(`${origin}/api/state`, {headers})).text();
    assert.doesNotMatch(state, /fixture-only|opaque-revision|Atlas trial/);
    assert.equal((await post(initial, request)).status, 409);
    assert.equal((await post(created.generation, request)).status, 400);
    assert.equal((await post(created.generation, {...request, replace: true})).status, 200);
    assert.deepEqual(saves, [[fields, null], [fields, "opaque-revision"]]);
});

test("unsupported saved targets allow confirmed replacement, never a scan", async t => {
    const panel = await createPanel({sessionId: "11111111-1111-4111-8111-111111111111",
        assess: async () => ({error: "target", replacement: "private-revision"}),
        save: async ({server, site}, expected) => {
            assert.equal(expected, "private-revision");
            return {server, site, revision: "new", saved: true};
        }});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const post = (route, data = {}) => fetch(`${origin}/api/${route}`, {
        method: "POST", headers: {origin, "content-type": "application/json", "x-panel-key": panel.key},
        body: JSON.stringify({generation: panel.state.generation, ...data}),
    });
    assert.equal((await post("assess")).status, 409);
    const fields = {server: "https://example.invalid", site: "retail", tokenName: "fixture", secret: "fixture-only"};
    assert.equal((await post("connection", {...fields, replace: false})).status, 400);
    const view = await (await post("connection", {...fields, replace: true})).json();
    assert.deepEqual(view.setup, {server: fields.server, site: fields.site, saved: true});
    assert.doesNotMatch(JSON.stringify(view), /private-revision|fixture-only/);
});

test("a burst publishes the latest item before a long wait, and recovery previews rather than rescans", async t => {
    let emit, finish;
    const pending = new Promise(resolve => { finish = resolve; });
    const calls = [];
    const panel = await createPanel({sessionId: "11111111-1111-4111-8111-111111111111",
        assess: async (_, revision, progress) => {
            calls.push(revision);
            if (!revision) return {server: "https://example.invalid", site: "demo", revision: "opaque", saved: true};
            emit = progress;
            return pending;
        }});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const headers = {origin, "content-type": "application/json", "x-panel-key": panel.key};
    const post = action => fetch(`${origin}/api/${action}`, {method: "POST", headers,
        body: JSON.stringify({generation: panel.state.generation})});
    await post("assess");
    emit({stage: "preflight", state: "ok"});
    emit({activity: "connections", current: 1, total: 5});
    const initial = panel.state.generation;
    emit({activity: "connections", current: 2, total: 5});
    await new Promise(resolve => setTimeout(resolve, 300));
    assert.ok(panel.state.generation > initial);
    assert.equal(panel.active.job.activity.current, 2);
    const {done} = panel.active;
    finish({error: "changed"});
    await done;
    const failed = await (await fetch(`${origin}/api/state`, {headers})).json();
    assert.equal(failed.setup.error, "changed");
    assert.equal((await (await post("setup")).json()).setup.saved, true);
    assert.deepEqual(calls, [undefined, "opaque", undefined]);
});

test("only an explicit same-origin assessment after preview launches, and partial results stay partial", async t => {
    const sessionId = "11111111-1111-4111-8111-111111111111";
    const run = path.join(tmp, "new-site");
    const calls = [];
    let release, finish;
    const gate = new Promise(resolve => { release = resolve; });
    const finished = new Promise(resolve => { finish = resolve; });
    const options = {sessionId, assess: async (id, revision, progress) => {
        calls.push([id, revision]);
        if (!revision) return {server: "https://example.invalid", site: "demo", revision: "private-version"};
        progress({run});
        progress({stage: "preflight", state: "ok"});
        progress({activity: "connections", current: 5, total: 17});
        await gate;
        return {run, partial: true};
    }, readRun: async selected => {
        finish(selected);
        return {run, state: "partial", exitCode: 1, envelope: {intent: "assessment", planning: {}}};
    }};
    let panel = await createPanel(options);
    t.after(() => panel.close());
    let origin = new URL(panel.url).origin;
    const headers = {"x-panel-key": panel.key, "content-type": "application/json", origin};
    const post = (action, generation, extra = {}, requestHeaders = headers) => fetch(`${origin}/api/${action}`,
        {method: "POST", headers: requestHeaders, body: JSON.stringify({generation, ...extra})});
    const state = async () => (await fetch(`${origin}/api/state`, {headers})).json();
    const preview = await state();
    assert.deepEqual(calls, [[sessionId, undefined]]);
    assert.equal(preview.setup.site, "demo");
    assert.doesNotMatch(JSON.stringify(preview), /private-version/);
    assert.equal((await post("assess", preview.generation, {}, {...headers, origin: "https://example.invalid"})).status, 409);
    assert.equal((await post("assess", preview.generation, {project: "other"})).status, 409);
    assert.equal((await post("assess", preview.generation - 1)).status, 409);
    const job = await (await post("assess", preview.generation)).json();
    assert.equal(job.setup.running, true);
    assert.equal(job.setup.stages[0].stage, "preflight");
    assert.equal(job.setup.stages.length, 1);
    assert.deepEqual(job.setup.activity, {activity: "connections", current: 5, total: 17});
    assert.equal((await post("assess", job.generation)).status, 409);
    await panel.refresh();
    assert.deepEqual(calls, [[sessionId, undefined], [sessionId, "private-version"]]);
    const resume = panel.active;
    await panel.close();
    panel = await createPanel({...options, resume});
    origin = headers.origin = new URL(panel.url).origin;
    headers["x-panel-key"] = panel.key;
    assert.equal((await state()).setup.running, true);
    assert.equal((await state()).setup.activity.current, 5);
    release();
    assert.equal(await finished, run);
    const result = await state();
    assert.equal(result.snapshot.state, "partial");
    assert.equal(result.snapshot.scan.partial, true);
    assert.ok(result.snapshot.scan.duration >= 0);
    assert.equal(calls.length, 2);
    assert.equal((await post("assess", result.generation)).status, 409);
});

test("affected workbooks are named only when they distinguish a subset of the batch", () => {
    const units = [{unit:"u0001",kind:"workbook",name:"Sales"},{unit:"u0002",kind:"workbook",name:"Returns"}];
    const list = (...ids) => affectedItems({units,next_action:{affected_units:ids}});
    assert.equal(list("u0001","u0002"),null);
    assert.deepEqual(list("u0001").items,["Sales"]);
    assert.equal(list("unknown"),null);
    units.pop();
    assert.equal(list("u0001"),null);
});

test("binding refusals survive even if a different package has an actionable command", () => {
    const refusal = {gate: "data_binding", kind: "human", headline: "Cannot establish data access", command: null, details: [{}]};
    assert.equal(bindingHeadline(refusal), refusal.headline);
    const missing = {reason: "spec-unreadable"};
    assert.match(bindingHeadline({...refusal, details:[missing]}), /workbook definition is missing or unreadable/);
    assert.equal(bindingHeadline({...refusal, details:[missing, {reason:"other"}]}), refusal.headline);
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
