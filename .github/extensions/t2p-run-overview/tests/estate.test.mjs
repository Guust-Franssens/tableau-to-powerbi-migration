import assert from "node:assert/strict";
import test from "node:test";
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createPanel } from "../server.mjs";
import { accessFilters, accessModel, permissionTree } from "../access.mjs";
import { inventoryProjects, projectContents, projectIndex, projectSources, projectTotals, sortedProjects, workbookProject } from "../estate.mjs";
import { dependencyFilters, dependencyIndex, lineageModel, matrixWindow, planningLinks, projectMatrix } from "../lineage.mjs";
import { assessmentGuide, assessmentTarget, contentScope, investigations, scoreBreakdown, selectionSummary, sortBooks, usageCuts, workbookUpdates } from "../workspace.mjs";

test("business planning re-ranks ties, recomputes coverage and keeps full site links and recorded evidence", () => {
    const raw = {
        project_tree: [{luid: "a", name: "Admin Insights"}, {luid: "s", name: "Samples"}, {luid: "b", name: "Sales"}],
        workbooks: [
            ["starter", "Admin Insights Starter", "a", 80, .8],
            ["x", "Sales", "b", 10, .9], ["y", "Customer reports", "a", 10, 1],
            ["sample", "Superstore", "s", 0, 1],
        ].map(([luid, name, project_luid, views_lifetime, cumulative_share], i) =>
            ({luid, name, project_luid, views_lifetime, cumulative_share, rank: i + 1, tier: "migrate"})),
        datasources: [{luid: "d", name: "TS Events", project_luid: "a", consumers: ["starter", "x"]}],
        ambiguous_references: [], unresolved: 0, coverage: {80: 1, 99: 3}, sparse: false,
    };
    const before = structuredClone(raw);
    const {estate, planning} = contentScope(raw);
    assert.deepEqual(planning.workbooks.map(b => [b.luid, b.rank, b.cumulative_share]), [["x", 1, .5], ["y", 2, 1]]);
    assert.equal(selectionSummary(planning, [planning.workbooks[0]]).share, .5);
    assert.deepEqual(usageCuts(planning).map(c => c.rank), [2, 2]);
    assert.equal(planning.datasources.length, 0);
    assert.equal(lineageModel(estate, projectIndex(estate)).links.length, 2);
    assert.deepEqual(contentScope(raw, true).planning.workbooks.map(b => b.tier),
        ["Platform content", "migrate", "migrate", "Sample content"]);
    assert.deepEqual(usageCuts(contentScope(raw, true).planning).map(c => c.rank), [1, 3]);
    assert.deepEqual(raw, before);
    raw.workbooks[1].views_lifetime = null;
    assert.deepEqual(usageCuts(contentScope(raw).planning), []);
    assert.equal(contentScope(raw).planning.workbooks[1].rank, null);
});

test("custom, nested and ambiguous names stay in scope even if they look like Tableau defaults", () => {
    const project_tree = [{luid: "a", name: "Samples"}, {luid: "b", name: "Samples", parent_luid: "a"},
        {luid: "c", name: "Admin Insights"}, {luid: "d", name: "Admin Insights"}];
    const workbooks = [["a", "Superstore"], ["a", "Superstore"], ["a", "Custom"], ["b", "World Indicators"],
        ["c", "Admin Insights Starter"], [null, "World Indicators"]].map(([project_luid, name], i) => ({luid: String(i), name, project_luid}));
    const {planning, excluded} = contentScope({project_tree, workbooks, datasources: []});
    assert.equal(excluded, 0);
    assert.ok(planning.workbooks.every(book => book.contentType === "Business"));
});

test("score drivers reconcile with the recorded total without treating missing inputs as zero", () => {
    const weights = {sheets: 1, calcs: 1, table_calcs: 5};
    const book = {complexity: 16, sheets: 2, calcs: 4, table_calcs: 2};
    assert.deepEqual(scoreBreakdown(book, weights).map(({field, points}) => [field, points]),
        [["table_calcs", 10], ["calcs", 4], ["sheets", 2]]);
    assert.equal(scoreBreakdown({...book, complexity: 6}, weights), null);
    assert.equal(scoreBreakdown({...book, complexity: 6, table_calcs: null}, weights), null);
    assert.equal(scoreBreakdown({...book, complexity: null}, weights), null);
    assert.equal(scoreBreakdown({complexity: 0, sheets: 0}, {sheets: 1})[0].points, 0);
});

test("updates sort by the last saved UTC modification, not view count, and preserve unknown dates", () => {
    const plan = {assessed_at: "2026-03-01T14:00:00Z", workbooks: [
        {name: "Old", updated_at: "2026-02-28T23:59:59Z", views_lifetime: 100},
        {name: "Future", updated_at: "2026-03-01T15:00:00Z"},
        {name: "Invalid", updated_at: "2026-02-29T01:00:00Z"},
        {name: "New", updated_at: "2026-03-01T00:00:00Z", views_lifetime: 0},
        {name: "Unknown"},
    ]};
    assert.deepEqual(workbookUpdates(plan).map(({book, month}) => [book.name, month]),
        [["New", "2026-03"], ["Old", "2026-02"], ["Future", ""], ["Invalid", ""], ["Unknown", ""]]);
    assert.equal(plan.workbooks[0].name, "Old");
});

test("access pivots the same rules by group or content without applying grants or counting exports twice", () => {
    const plan = {project_tree: [{luid: "p", name: "Sales"}], datasources: [],
        workbooks: [{luid: "p", project_luid: "p", name: "Orders"}, {luid: "w", name: "Other"}],
        access: {locked: ["p"], subjects: [{kind: "group", name: "Team", local: true, members: 0},
            {kind: "group", name: "Team", members: null}, {kind: "user"}],
        rules: [
            ["project", "p", 0, "Read", "Deny"], ["project", "p", 1, "Read", "Allow"],
            ["project", "p", 0, "Write", "Deny"], ["project", "p", 0, "Write", "Allow"],
            ["workbook", "p", 1, "Write", "Allow"], ["workbook", "p", 1, "WebAuthoring", "Deny"],
            ["workbook", "p", 1, "ViewUnderlyingData", "Allow"], ["workbook", "p", 1, "ExportData", "Allow"],
            ["workbook", "w", 2, "ExportData", "Deny"],
        ]}};
    const m = accessModel(plan, projectIndex(plan));
    const [project] = m.locked, [book] = m.exports;
    assert.equal(m.groups.length, 2);
    assert.notEqual(m.groups[0].name, m.groups[1].name);
    assert.equal(m.local.length, 1);
    assert.equal(m.denyCount, 4);
    assert.equal(m.denies.length, 3);
    assert.equal(m.exports.length, 1);
    assert.equal(book.name, "Orders");
    assert.equal(book.lockedParent, true);
    assert.equal(book.rows.has(m.local[0]), false);
    assert.equal(project.rows.get(m.local[0]).get("Read"), "Deny");
    assert.equal(m.local[0].rows.get(project).get("Publish"), "Both");
    assert.equal(m.groups[1].rows.get(book).get("Overwrite"), "Allow");
    assert.equal(m.groups[1].rows.get(book).get("WebAuthoring"), "Deny");
    assert.equal(m.groups[1].rows.get(book).has("Publish"), false);
    assert.equal(m.groups[1].rows.get(book).get("ExportData"), "Allow");
    const filters = accessFilters(m);
    const content = new Map(filters.content);
    assert.deepEqual(content.get("With explicit denies").map(item => item.name), ["Orders", "Other", "Sales"]);
    assert.deepEqual(content.get("Direct user rules").map(item => item.name), ["Other"]);
    assert.deepEqual(content.get("Data export allowed"), [book]);
    assert.deepEqual(new Map(filters.group).get("Local Tableau groups"), m.local);
});

test("Access orders folders before workbooks, groups defaults last and retains only the exact matching ancestors", () => {
    const plan = {project_tree: [
        {luid: "s", name: "Samples"}, {luid: "a", name: "Admin Insights"}, {luid: "r", name: "Retail"},
        {luid: "e", name: "East", parent_luid: "r"}, {luid: "f", name: "Finance"},
        {luid: "fe", name: "East", parent_luid: "f"}, {luid: "nested", name: "Samples", parent_luid: "r"},
    ], datasources: [], workbooks: [
        {luid: "b", name: "A10", project_luid: "r"}, {luid: "c", name: "A2", project_luid: "r"},
        {luid: "e", name: "Profit", project_luid: "fe"}, {luid: "z", name: "Profit", project_luid: "e"},
        {luid: "orphan", name: "Unplaced", project_luid: "missing", project: "Finance"},
    ], access: {locked: [], subjects: [{kind: "group", name: "Managers"}], rules: [["workbook", "e", 0, "Read", "Allow"]]}};
    const {estate} = contentScope(plan);
    const index = projectIndex(estate);
    const model = accessModel(estate, index);
    const tree = permissionTree(index, model.items);
    assert.deepEqual(tree.map(b => b.name), ["Finance", "Project not established", "Retail", "Admin Insights", "Samples"]);
    assert.deepEqual(tree[2].children.map(b => b.name), ["East", "Samples", "A2", "A10"]);
    assert.equal(tree[1].children[0].name, "Unplaced");
    const subset = permissionTree(index, [...model.groups[0].rows.keys()]);
    assert.equal(subset.length, 1);
    assert.equal(subset[0].name, "Finance");
    assert.equal(subset[0].item, undefined);
    const [east] = subset[0].children;
    assert.equal(east.item, undefined);
    assert.equal(east.children[0].item.asset.luid, "e");
    assert.deepEqual(permissionTree(index, []), []);
});

test("direct batch breadcrumbs stay on site, preferring the actual plan over newer history", () => {
    const site = "a".repeat(64), other = "b".repeat(64);
    const assessment = {mode: "assessment", key: site, established: true, date: "2026-12-30T12:00:00Z", index: 3};
    const view = {run: "batch", snapshot: {mode: "migration", envelope: {site_context: {site_key: site}}},
        library: {configuredSite: other, entries: [
            {...assessment, key: other, index: 0}, {...assessment, established: false, index: 1},
            {...assessment, mode: "migration", index: 2}, assessment,
        ]}};
    const origin = {site, target: "batch", assessment: "older", date: "2026-12-01T00:00:00Z"};
    assert.equal(assessmentTarget(view, origin), origin);
    assert.equal(assessmentTarget(view).index, 3);
    assert.equal(assessmentTarget(view, {...origin, target: "different"}).index, 3);
    assessment.archived = true;
    assert.equal(assessmentTarget(view), null);
    view.library.entries.pop();
    assert.equal(assessmentTarget(view, {...origin, site: other}), null);
    view.navigation = {history: [{date: origin.date}]};
    assert.equal(assessmentTarget(view).pinned, true);
    view.snapshot.envelope.site_context.site_key = null;
    assert.equal(assessmentTarget(view), null);
});

test("history skips archived defaults and requires a one-use, entry-bound delete preview", async t => {
    const base = fileURLToPath(new URL("../../../../_runs/", import.meta.url));
    const site = "b".repeat(64), fingerprint = "c".repeat(64), calls = [];
    const entries = [1, 2].map(number => ({
        run: join(base, `00${number}-synthetic`), number, archived: number === 2, stamp: `snapshot-${number}`,
        mode: "assessment", established: true, key: site, date: `2026-12-0${number}T00:00:00Z`,
    }));
    const panel = await createPanel({
        sessionId: "11111111-1111-4111-8111-111111111111",
        assess: async () => ({siteKey: site, revision: "current"}),
        discover: async () => ({entries: structuredClone(entries)}),
        readRun: async run => ({run, state: "ok", envelope: {intent: "assessment", assessment: {assessment: "established"},
            site_context: {site_key: site, assessment_scope: "site"}, planning: {assessed_at: entries.find(e => e.run === run).date}}}),
        historyAction: async request => {
            calls.push(request);
            if (request.action === "preview") return {fingerprint, files: 4};
            if (request.action === "delete") {
                assert.equal(request.fingerprint, fingerprint);
                entries.splice(entries.findIndex(e => e.run === request.run), 1);
            }
            return {done: true};
        },
    });
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const generation = panel.state.generation;
    const post = (body, from = origin) => fetch(`${origin}/api/history`, {method: "POST",
        headers: {origin: from, "x-panel-key": panel.key, "content-type": "application/json"},
        body: JSON.stringify({generation, index: 1, ...body})});
    assert.equal(panel.state.run, entries[0].run);
    assert.equal((await post({action: "preview"}, "https://other.invalid")).status, 403);
    assert.ok((await (await post({action: "archive", run: entries[0].run})).json()).error);
    assert.ok((await (await post({action: "delete", confirmation: "invented"})).json()).error);
    assert.equal(calls.length, 0);
    const preview = async () => (await post({action: "preview"})).json();
    const first = await preview();
    assert.equal(first.preview.files, 4);
    assert.ok(!JSON.stringify(first).includes(fingerprint));
    assert.ok((await (await post({action: "delete", confirmation: first.confirmation, index: 0})).json()).error);
    await preview();
    assert.ok((await (await post({action: "delete", confirmation: first.confirmation})).json()).error);
    const confirm = {action: "delete", confirmation: (await preview()).confirmation};
    assert.ok((await (await post(confirm)).json()).done);
    assert.ok((await (await post(confirm)).json()).error);
    assert.equal(calls.filter(c => c.action === "delete").length, 1);
    assert.equal(calls.at(-1).stamp, "snapshot-1");
    assert.ok(!panel.state.run);
});

test("archiving the open batch reloads the list even without an assessment session", async t => {
    const run = fileURLToPath(new URL("../../../../_runs/001-synthetic", import.meta.url));
    const row = {run, key: "a".repeat(64), mode: "migration", stamp: "snapshot", archived: false};
    const panel = await createPanel({run, readRun: async () => ({run, state: "ok", envelope: {units: []}}),
        discover: async () => ({entries: [{...row}]}),
        historyAction: async ({action}) => {
            row.archived = action === "archive";
            return {done: true};
        }});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const headers = {"x-panel-key": panel.key, "content-type": "application/json", origin};
    for (const action of ["archive", "restore"]) {
        const response = await fetch(`${origin}/api/history`, {method: "POST", headers,
            body: JSON.stringify({action, generation: panel.state.generation, index: 0})});
        assert.ok((await response.json()).done);
        const state = await (await fetch(`${origin}/api/state`, {headers})).json();
        assert.ok(!state.run);
        assert.equal(state.library.entries[0].archived, action === "archive");
    }
});

test("repository history opens the latest established site snapshot across sessions, never a migration or another site", async t => {
    const site = "a".repeat(64), other = "b".repeat(64);
    const entries = [
        {run: "new", date: "2026-12-01T00:00:00Z", partial: true},
        {run: "old", date: "2026-11-01T00:00:00Z"},
        {run: "unreliable", date: "2026-12-02T00:00:00Z", established: false},
        {run: "other", date: "2026-12-03T00:00:00Z", key: other},
        {run: "pilot", mode: "migration"},
        {run: "invalid", date: "2026-02-30T00:00:00Z"},
    ].map((entry, i) => ({key: site, site: "Trial", established: true, mode: "assessment", number: i + 1, ...entry}));
    const readRun = async run => {
        const entry = entries.find(e => e.run === run);
        const assessment = entry.mode === "assessment";
        return {run, state: entry.partial ? "partial" : "ok", envelope: {
            site_context: {site_key: entry.key, assessment_scope: assessment ? "site" : "catalogue"},
            ...(assessment ? {intent: "assessment", planning: {assessed_at: entry.date},
                assessment: {assessment: entry.established ? "established" : "degraded_primary"}} : {units: []}),
        }};
    };
    let previews = 0;
    const options = {discover: async () => ({entries: structuredClone(entries)}), readRun,
        assess: async (_session, revision) => {
            assert.equal(revision, undefined);
            previews++;
            return {server: "https://example.invalid", site: "Trial", siteKey: site, revision: "local-only"};
        }};
    const sessionId = "11111111-1111-4111-8111-111111111111";
    let panel = await createPanel({...options, sessionId});
    t.after(() => panel.close());
    assert.equal(panel.state.run, "new");
    assert.equal(panel.state.snapshot.state, "partial");
    await panel.close();
    panel = await createPanel({...options, sessionId: "22222222-2222-4222-8222-222222222222"});
    assert.equal(panel.state.run, "new");
    const request = async (route, data) => {
        const headers = {"x-panel-key": panel.key, "content-type": "application/json"};
        const response = await fetch(`${new URL(panel.url).origin}/api/${route}`, {headers,
            ...(data ? {method: "POST", body: JSON.stringify(data)} : {})});
        return response.json();
    };
    const state = await request("state");
    assert.equal(state.library.skipped, 1);
    assert.ok(state.library.entries.every(row => !("run" in row)));
    const select = (number, generation) => request("library", {
        index: state.library.entries.find(row => row.number === number).index, generation,
    });
    assert.equal((await select(5, state.generation)).snapshot.mode, "migration");
    assert.match((await select(2, state.generation)).notice, /changed/);
    entries[1].key = other;
    assert.match((await select(2, panel.state.generation)).notice, /changed/);
    assert.equal(panel.state.run, "pilot");
    await panel.select("");
    assert.ok(!panel.state.run);
    await panel.close();
    panel = await createPanel({...options, sessionId, run: "pilot"});
    assert.equal(panel.state.run, "pilot");
    assert.equal(previews, 3);
    await panel.close();
    entries[1].key = site;
    panel = await createPanel({...options, sessionId, readRun: async run =>
        run === "new" ? {state: "error", run} : readRun(run)});
    assert.equal(panel.state.run, "old");
    assert.match(panel.state.notice, /newer assessment/);
    entries[1].date = "2026-12-20T00:00:00Z";
    await panel.refresh();
    assert.ok(!panel.state.run);
    assert.match(panel.state.notice, /moved or changed/);
});

test("first-use assessment shows usage concentration only for a complete, measured snapshot", () => {
    const plan = {unresolved: 3, coverage: {"80": 1, "99": 2}, workbooks: [
        {rank: 1, views_lifetime: 18, cumulative_share: 0.9}, {rank: 2, views_lifetime: 2, cumulative_share: 1},
    ]};
    assert.deepEqual(assessmentGuide(plan, false, 1), {
        books: 2, concentration: {rank: 1, fraction: 0.5, share: 0.9}, recorded: 2, pending: 1,
    });
    assert.equal(assessmentGuide(plan, true, 3).concentration, null);
    for (const change of [{degraded: true}, {sparse: true}, {workbooks: []}, {coverage: {}},
        {workbooks: [plan.workbooks[0], {rank: 2, views_lifetime: null, cumulative_share: 1}]}]) {
        assert.equal(assessmentGuide({...plan, ...change}, false, 3).concentration, null);
    }
});

test("sorting preserves the usage ranks and separates zero from missing data in both directions", () => {
    const workbooks = [null, 0, 6, 2].map((views_lifetime, i) => ({luid: `w${i}`, views_lifetime}));
    const plan = {workbooks, ambiguous_references: [{workbook: "w0"}, {workbook: "w2"}]};
    for (const descending of [true, false]) {
        const sorted = sortBooks(workbooks, [{field: "views_lifetime", descending}]);
        assert.deepEqual(sorted.map(b => b.views_lifetime), descending ? [6, 2, 0, null] : [0, 2, 6, null]);
    }
    assert.deepEqual(selectionSummary(plan, workbooks.slice(0, 2)), {views: 0, unknown: 1, share: null, ambiguous: 1});
    assert.equal(selectionSummary(plan, [workbooks[0]]).views, null);
    assert.equal(selectionSummary({...plan, workbooks: workbooks.slice(1)}, [workbooks[2]]).share, 0.75);
});

test("secondary sort breaks only primary ties, with independent directions and stable unknowns", () => {
    const paths = new Map([["w", "West / Sales"], ["e", "East / Sales"]]);
    const books = [["w", 2, null], ["e", 3, 1], ["w", 7, 0], ["e", 2, 4], ["w", 2, 4], ["e", null, 7], ["w", null, 9]]
        .map(([project_luid, views_lifetime, complexity], rank) => ({project_luid, views_lifetime, complexity, rank}));
    const views = {field: "views_lifetime", descending: true};
    const ranks = (...order) => sortBooks(books, order, paths).map(b => b.rank);
    assert.deepEqual(ranks({field: "project", descending: false}, views), [1, 3, 5, 2, 0, 4, 6]);
    assert.deepEqual(ranks(views, {field: "complexity", descending: true}), [2, 1, 3, 4, 0, 6, 5]);
    assert.deepEqual(ranks(views, {field: "complexity", descending: false}), [2, 1, 3, 4, 0, 5, 6]);
    assert.deepEqual(ranks(views), [2, 1, 0, 3, 4, 5, 6]);
});

test("only identical candidate sets and exact names share an investigation; keep every reference", () => {
    const ref = (name, ...ids) => ({name, candidates: ids.map(luid => ({luid}))});
    const refs = [ref("Sales", "1", "2"), ref("Sales", "2", "1"), ref("sales", "1", "2"),
        ref("Sales", "1", "3"), ref("Sales", ""), ref("Sales", "")];
    assert.deepEqual(investigations(refs), [refs.slice(0, 2), ...refs.slice(2).map(r => [r])]);
});

test("project browsing defaults to natural name order independently of branch size and retains duplicate paths", () => {
    const index = projectIndex({project_tree: [
        {luid: "z", name: "West"}, {luid: "a", name: "east"},
        {luid: "x", name: "Team 10"}, {luid: "y", name: "Team 2"},
        {luid: "c", name: "Sales", parent_luid: "z"}, {luid: "b", name: "Sales", parent_luid: "a"},
    ], workbooks: [{project_luid: "c"}, {project_luid: "unknown"}], datasources: []});
    const totals = projectTotals(index.root);
    const order = sort => sortedProjects(index.root.children, totals, sort).map(p => p.luid);
    assert.deepEqual(order("az"), ["a","y","x","z",undefined]);
    assert.deepEqual(order("za"), ["z","x","y","a",undefined]);
    assert.deepEqual(order("books"), ["z","a","y","x",undefined]);
    assert.deepEqual(sortedProjects(index.items.filter(n => n.name === "Sales"), totals, "az", true).map(p => p.luid), ["b","c"]);
});

test("project rollups include nested usage and outside sources without counting candidates or missing views", () => {
    const plan = {
        project_tree: [{luid: "home", name: "Shared"}, {luid: "root", name: "West"},
            {luid: "east", name: "Shared", parent_luid: "root"}, {luid: "empty", name: "Empty"}],
        workbooks: [{luid: "a", project_luid: "root", views_lifetime: 9}, {luid: "b", project_luid: "east", views_lifetime: null},
            {luid: "c", project_luid: "missing", views_lifetime: 11}],
        datasources: [{luid: "s", name: "Orders", project_luid: "home", consumers: ["a"]},
            {luid: "t", name: "Orders", project_luid: "east", consumers: ["b", "c"]}],
        unresolved: 1, ambiguous_references: [{workbook: "b", name: "Orders", candidates: [{luid: "t"}, {luid: "s"}]}],
    };
    const index = projectIndex(plan), west = index.projects.get("root");
    assert.deepEqual(projectContents(west), {books: plan.workbooks.slice(0, 2), sources: [plan.datasources[1]]});
    assert.deepEqual(projectContents(index.projects.get("home")), {books: [], sources: [plan.datasources[0]]});
    const totals = projectTotals(index.root);
    assert.deepEqual(totals.get(west), {projects: 1, books: 2, sources: 1, views: 9, unknown: 1});
    assert.equal(totals.get(index.root).books, 3);
    assert.equal(totals.get(index.projects.get("empty")).books, 0);
    const surveyed = lineageModel(plan, index);
    assert.equal(surveyed.links.filter(l => l.outside).length, 1);
    assert.ok(!surveyed.links.some(l => l.shared));
    const {links} = lineageModel(plan, index, {rows: [{state: "matched", provider: "s"}]});
    assert.deepEqual(links.filter(l => l.shared).map(l => l.kind), ["confirmed", "recorded"]);
    assert.equal(links.filter(l => l.outside).length, 2);
    assert.deepEqual(projectSources(west, links).map(([s, users]) => [s.luid, users.size]), [["s", 2], ["t", 1]]);
    assert.deepEqual(plan.datasources[0].consumers, ["a"]);
});

test("unresolved references stay reviewable but never become matrix cells or ranked sources", () => {
    const ref = (workbook, ...ids) => ({workbook, name: "Orders", candidates: ids.map(luid => ({luid}))});
    const plan = {workbooks: ["a", "b", "c"].map(luid => ({luid, project_luid: "p"})),
        project_tree: [{luid: "p", name: "Project"}], datasources: [], unresolved: 4,
        ambiguous_references: [ref("a","1","2"), ref("b","2","1"), ref("c","1","3")]};
    const model = lineageModel(plan, projectIndex(plan));
    assert.equal(model.unplaced, 1);
    assert.equal(model.pending, 4);
    assert.equal(model.links.length, 3);
    assert.equal(projectMatrix(model.links).rows.size, 0);
    assert.ok(model.links.every(l => !l.home && !l.outside && !l.shared));
    plan.datasources.push({luid: "1", name: "Orders", consumers: ["c"]});
    const mixed = projectMatrix(lineageModel(plan, projectIndex(plan)).links);
    assert.equal(mixed.omitted, 1);
    assert.equal(mixed.shared, 0);
    assert.equal(mixed.cross, 0);
    assert.equal(mixed.rows.size, 0);
});

test("project matrix rolls up distinct workbooks but preserves each contributing source and exact project identity", () => {
    const plan = {
        project_tree: [{luid: "a", name: "Retail"}, {luid: "b", name: "East", parent_luid: "a"},
            {luid: "c", name: "West", parent_luid: "a"}, {luid: "d", name: "East"}],
        workbooks: ["b", "c", "d"].map(id => ({luid: id, project_luid: id, name: "Report"})),
        datasources: [
            {luid: "s", name: "Sales", project_luid: "b", consumers: ["b", "c", "c", "d"]},
            {luid: "t", name: "Sales", project_luid: "c", consumers: ["b"]},
        ],
        unresolved: 1, ambiguous_references: [{workbook: "d", name: "Sales", candidates: [{luid: "t"}]}],
    };
    const index = projectIndex(plan);
    const {links} = lineageModel(plan, index, {rows: [{state: "matched", provider: "t"}]});
    const root = index.projects.get("a");
    const top = projectMatrix(links);
    const cell = top.rows.get(root).get(root);
    assert.equal(cell.size, 2);
    assert.deepEqual(cell.get(plan.workbooks[0]), plan.datasources);
    assert.deepEqual(cell.get(plan.workbooks[1]), [plan.datasources[0]]);
    assert.equal(top.shared, 1);
    assert.equal(top.cross, 1);
    assert.equal(top.peak, 2);
    assert.deepEqual(top.byProject.map(row => [row.node.luid, row.upstream.size, row.downstream.size, row.shared]),
        [["a", 0, 1, 1], ["d", 1, 0, 0]]);
    const direct = projectMatrix(links, true);
    assert.equal(direct.targets.length, 3);
    assert.equal(direct.cross, 3);
    assert.equal(direct.peak, 1);
    assert.deepEqual(dependencyIndex(plan, links).sources.map(r => [r.related.size, r.projects]), [[3, 3], [1, 1]]);
    const east = direct.byProject[0];
    assert.equal(east.node.luid, "b");
    assert.deepEqual([...east.upstream].map(p => p.luid), ["c"]);
    assert.deepEqual([...east.downstream].map(p => p.luid), ["c", "d"]);
    assert.equal(east.shared, 1);
    const focused = matrixWindow(direct, index.projects.get("d"));
    assert.deepEqual(focused.homes.map(p => p.luid), ["b"]);
    assert.deepEqual(focused.targets.map(p => p.luid), ["d"]);
});

test("Explorer separates missing confirmations from hidden internal links and excludes guesses from reach", () => {
    const plan = {
        project_tree: [{luid: "h", name: "Home"}, {luid: "a", name: "Another"}],
        workbooks: [{luid: "b", name: "Book", project_luid: "a"}, {luid: "c", name: "Local", project_luid: "h"}],
        datasources: [
            {luid: "shared", name: "Orders", project_luid: "h", consumers: ["b", "c"]},
            {luid: "empty", name: "Orders", project_luid: "a", consumers: []},
            {luid: "hidden", name: "Internal", project_luid: "h", consumers: ["c"]},
        ],
        ambiguous_references: [{workbook: "c", name: "Orders", candidates: [{luid: "empty"}]}], unresolved: 1,
    };
    const {links} = lineageModel(plan, projectIndex(plan), {rows: [{state: "matched", provider: "empty"}]});
    const hidden = asset => asset.luid === "hidden";
    const {sources} = dependencyIndex(plan, links.filter(l => !hidden(l.source)));
    const filters = new Map(dependencyFilters(sources, false, hidden).map(([key, , rows]) => [key, rows.map(r => r.asset.luid)]));
    assert.deepEqual(filters.get("linked"), ["shared", "hidden"]);
    assert.deepEqual(filters.get("none"), ["empty"]);
    assert.deepEqual(filters.get("review"), ["empty"]);
    assert.deepEqual(filters.get("outside"), ["shared"]);
    assert.deepEqual(filters.get("shared"), ["shared"]);
});

test("large matrix windows bound both axes and keep every confirmed pair reachable", () => {
    const projects = Array.from({length: 500}, (_, i) => ({luid: String(i), path_label: `Project ${i}`}));
    const links = projects.flatMap((home, i) => [0, 1, 5].map(delta => ({
        kind: "confirmed", source: {name: `Source ${i}`}, book: {}, home, target: projects[(i + delta) % projects.length],
    })));
    const data = projectMatrix(links, true);
    let cells = 0;
    for (let start = 0; start < data.homes.length;) {
        const first = matrixWindow(data, null, start);
        for (let column = 0; column < first.columnCount;) {
            const page = matrixWindow(data, null, start, column);
            assert.ok(page.homes.length && page.homes.length <= 10 && page.targets.length && page.targets.length <= 8);
            for (const home of page.homes) cells += page.targets.filter(t => data.rows.get(home).has(t)).length;
            column += page.targets.length;
        }
        start += first.homes.length;
    }
    assert.equal(cells, 1500);
    assert.equal(data.byProject.length, 500);
    assert.equal(data.cross, 1000);
});

test("recorded investigations require an exact assessment and unambiguous occurrence; CSV uses only visible rows", async t => {
    const workspacePath = mkdtempSync(join(tmpdir(), "estate-review-"));
    const run = join(workspacePath, "assessment"), site = "a".repeat(64);
    const assessed_at = "2026-12-30T01:00:00Z";
    const ref = {workbook: "b", name: "Sales", candidates: [{luid: "X"}, {luid: "Y"}]};
    const planning = {assessed_at, ambiguous_references: [ref], datasources: [], workbooks: [
        {luid: "a", name: "Excluded"}, {luid: "b", name: ' =cmd,"x"', views_lifetime: 0, complexity: null},
    ]};
    const envelope = {intent: "assessment", planning, site_context: {site_key: site, assessment_scope: "site"}};
    const panel = await createPanel({run, workspacePath, readRun: async () => ({run, envelope})});
    t.after(async () => { await panel.close(); rmSync(workspacePath, {recursive: true}); });
    const base = panel.url.split("?")[0];
    const headers = {"x-panel-key": panel.key, "content-type": "application/json"};
    const row = {workbook: "b", name: "Sales", candidates: ["Y", "X"], provider: "X", state: "matched"};
    async function review(overrides = {}) {
        const data = {version: 1, site, run, assessed_at, date: "2026-12-30T02:00:00Z", rows: [row], ...overrides};
        writeFileSync(join(workspacePath, `t2p-lineage-${site}.json`), JSON.stringify(data));
        const state = await (await fetch(`${base}api/state`, {headers})).json();
        return state.navigation.review;
    }
    assert.deepEqual((await review()).rows, [{provider: "X", state: "matched"}]);
    for (const wrong of [{run: "other"}, {site: "other"}, {assessed_at: "other"},
        {rows: [{...row, candidates: ["X", "Z"]}]}, {rows: [{...row, provider: "Z"}]}])
        assert.ok((await review(wrong)).warning);
    planning.ambiguous_references.push(ref);
    assert.ok((await review({rows: [row, row]})).warning);
    planning.ambiguous_references.pop();
    const save = (indices, generation = panel.state.generation) => fetch(`${base}api/export`, {method: "POST", headers,
        body: JSON.stringify({run, indices, generation})});
    assert.equal((await save([1, 1])).status, 400);
    assert.ok((await (await save([1], 0)).json()).error);
    const {path} = await (await save([1])).json();
    const csv = readFileSync(path, "utf8");
    assert.doesNotMatch(csv, /Excluded/);
    assert.match(csv, /"' =cmd,""x""","b","0",""/);
});

test("the planning map removes only confirmed internal defaults and recomputes sharing without changing evidence", () => {
    const home = {}, target = {};
    const source = {contentType: "Platform"}, book = {contentType: "Platform"};
    const internal = {kind: "confirmed", source, book, home, target: home, shared: true};
    const links = [
        internal,
        {...internal, book: {contentType: "Business"}, target},
        {...internal, kind: "recorded", source: {contentType: "Platform"}},
        {...internal, source: {contentType: "Business"}},
        {...internal, home: undefined, target: undefined},
        {...internal, source: {contentType: "Platform"}, target},
        {kind: "pending", book},
        {...internal, source: {contentType: "Sample"}, book: {contentType: "Sample"}},
    ];
    const visible = planningLinks(links);
    assert.equal(visible.length, 6);
    assert.equal(visible[0].shared, false);
    assert.equal(links[1].shared, true);
    assert.equal(visible.at(-1).kind, "pending");
});

test("explorer pivots confirmed assets, not duplicate references, same names, candidates or recorded matches", () => {
    const first = {luid: "a", name: "Sales"}, second = {luid: "b", name: "Sales"};
    const one = {luid: "1", name: "Report"}, two = {luid: "2", name: "Report"};
    const other = {luid: "3", name: "Forecast"};
    const home = {name: "Shared"}, target = {name: "Retail"};
    const edge = {source: first, book: one, home, target, kind: "confirmed"};
    const pending = {book: other, kind: "pending", ref: {name: "Sales", candidates: [first, second]}};
    const recorded = {...edge, source: second, kind: "recorded", ref: {name: "Sales"}};
    const {sources, books} = dependencyIndex({workbooks: [one, two, other], datasources: [first, second]},
        [edge, edge, {...edge, book: two, target: {name: "Retail"}}, {...edge, book: other, target: undefined},
            {...edge, book: undefined}, pending, recorded]);
    assert.equal(sources[0].related.size, 3);
    assert.equal(sources[0].projects, 2);
    assert.deepEqual(sources[0].branches.get(null), [other]);
    assert.equal(sources[0].missing, 1);
    assert.equal(sources[1].related.size, 0);
    assert.deepEqual(sources[1].reviews, [recorded]);
    assert.deepEqual([...books.find(b => b.asset === one).related.keys()], [first]);
    assert.deepEqual(books.find(b => b.asset === other).reviews, [pending]);
});

test("legacy namesakes remain distinguishable without a project tree", () => {
    const workbooks = ["east", "west", "central"].map(luid => ({luid, name: "Orders", project: "Finance"}));
    const inventory = inventoryProjects(projectIndex({workbooks, datasources: []}), workbooks);
    assert.deepEqual(workbooks.map(book => inventory.get(book).identifier), ["east", "west", "central"]);
});

test("identical workbook, root and immediate parent labels retain the distinguishing intermediate path", () => {
    const books = ["a", "b"].map(id => ({name: "Orders", project_luid: id}));
    const index = projectIndex({
        project_tree: [
            {luid: "root", name: "Sales"},
            {luid: "eu", name: "Europe", parent_luid: "root"},
            {luid: "us", name: "Americas", parent_luid: "root"},
            {luid: "a", name: "Forecast", parent_luid: "eu"},
            {luid: "b", name: "Forecast", parent_luid: "us"},
        ],
        workbooks: books, datasources: [],
    });
    const projects = inventoryProjects(index, books);
    assert.deepEqual(books.map(b => projects.get(b).showPath && projects.get(b).path),
        ["Sales / Europe / Forecast", "Sales / Americas / Forecast"]);
});

test("workbook project column distinguishes the top level from the direct owner without splitting names", () => {
    const index = projectIndex({
        project_tree: [
            {luid: "site-root", name: "Finance / West"},
            {luid: "mid", name: "Consolidation", parent_luid: "site-root"},
            {luid: "leaf", name: "Forecast", parent_luid: "mid"},
            {luid: "orphan", name: "Local", parent_luid: "missing"},
        ],
        workbooks: [], datasources: [],
    });
    const project = id => workbookProject(index, {project_luid: id});
    assert.deepEqual(project("leaf"), {top: "Finance / West", parent: "Forecast", path: "Finance / West / Consolidation / Forecast"});
    assert.deepEqual(project("site-root"), {top: null, parent: "Finance / West", path: "Finance / West"});
    assert.equal(project("orphan").top, "Top level unknown");
    assert.equal(project("unlisted").path, null);
});

test("project paths retain same-name siblings, empty ancestors and separate asset kinds", () => {
    const index = projectIndex({
        project_tree: [
            { luid: "eu", name: "Europe", parent_luid: null },
            { luid: "us", name: "Americas", parent_luid: "" },
            { luid: "eu-f", name: "Finance", parent_luid: "eu" },
            { luid: "us-f", name: "Finance", parent_luid: "us" },
        ],
        workbooks: [{ name: "Sales", project_luid: "eu-f" }],
        datasources: [{ name: "Sales", project_luid: "us-f" }],
    });
    assert.deepEqual(index.root.children.map(n => n.name), ["Americas", "Europe"]);
    const finance = index.projects.get("eu-f");
    assert.deepEqual(finance.path.map(p => p.name), ["Europe", "Finance"]);
    assert.equal(finance.path_label, "Europe / Finance");
    assert.equal(index.projects.get("us-f").path_label, "Americas / Finance");
    assert.equal(finance.workbooks.length, 1);
    assert.equal(finance.datasources.length, 0);
    assert.equal(index.projects.get("us").children[0].datasources.length, 1);
});

test("identical siblings keep distinct labels and nested paths", () => {
    const index = projectIndex({
        project_tree: [
            { luid: "a", name: "Trading" }, { luid: "b", name: "Trading" },
            { luid: "x", name: "Sales", parent_luid: "a" }, { luid: "y", name: "Sales", parent_luid: "b" },
        ], workbooks: [], datasources: [],
    });

    assert.notEqual(index.projects.get("x").path_label, index.projects.get("y").path_label);
});

test("a withheld project name remains navigable without falling back to the workbook's label", () => {
    const index = projectIndex({
        project_tree: [{luid: "p1", name: null}, {luid: "p2", name: "Child", parent_luid: "p1"}],
        workbooks: [{project_luid: "p1", project: "Private label"}], datasources: [],
    });
    assert.equal(index.projects.get("p2").path_label, "Name withheld / Child");
    assert.equal(index.projects.get("p1").workbooks.length, 1);
});

test("unresolved ownership never attaches by name or follows a cycle", () => {
    const index = projectIndex({
        project_tree: [
            { luid: "a", name: "A", parent_luid: "b" }, { luid: "b", name: "B", parent_luid: "a" },
            { luid: "orphan", name: "Finance", parent_luid: "missing" },
            { luid: "dup", name: "Finance" }, { luid: "dup", name: "Other" },
        ],
        workbooks: [{ name: "A", project_luid: "dup" }, { name: "B", project: "Finance" }],
        datasources: [{ name: "C", project_luid: "orphan" }],
    });

    assert.equal(index.root.children.length, 1);
    const unresolved = index.root.children[0];
    assert.equal(unresolved.children.length, 3);
    assert.equal(unresolved.workbooks.length, 2);
    assert.equal(index.projects.get("orphan").datasources.length, 1);
});

test("a session pin survives reopen, but does not cross sites or accept changed assessment evidence", async t => {
        const workspacePath = mkdtempSync(join(tmpdir(), "estate-context-"));
        const estate = join(workspacePath, "assessment");
        const pilot = join(workspacePath, "pilot");
        const site = "a".repeat(64);
        let estateKey = site, date = "2026-12-29T00:00:00Z";
        const readRun = async run => {
            const assessment = run === estate;
            const context = { site_key: assessment ? estateKey : run === pilot ? site : null,
                assessment_scope: assessment ? "site" : "catalogue" };
            return { run, state: "ok", exitCode: 0, envelope: { site_context: context, ...(assessment ?
                { intent: "assessment", planning: { assessed_at: date, workbooks: ["PRIVATE_BOOK"] } } : { units: [] }) } };
        };
        let panel = await createPanel({ workspacePath, run: estate, readRun });
        t.after(async () => {
            await panel.close();
            rmSync(workspacePath, {recursive: true});
        });
        async function navigate(action, index, revision) {
            const headers = { "x-panel-key": panel.key, "content-type": "application/json" };
            const base = panel.url.split("?")[0];
            const state = await (await fetch(`${base}api/state`, {headers})).json();
            if (!action) return state;
            return (await fetch(`${base}api/navigate`, { method: "POST", headers,
                body: JSON.stringify({run: state.run, generation: state.generation, action, index,
                    revision: revision ?? state.navigation.revision}) })).json();
        }
        assert.equal((await navigate("pin")).navigation.pinned, true);
        const [file] = readdirSync(workspacePath);
        assert.doesNotMatch(readFileSync(join(workspacePath, file), "utf8"), /PRIVATE_BOOK/);
        const originalDate = date;
        for (date of ["unknown", "2026-02-30T00:00:00Z"]) {
            await panel.refresh();
            assert.deepEqual((await navigate()).navigation, {});
            assert.match((await navigate("pin")).notice, /site assessment/);
        }
        date = originalDate;
        await panel.close();
        panel = await createPanel({workspacePath, run: pilot, readRun});
        assert.equal((await navigate()).navigation.assessmentDate, date);
        assert.equal((await navigate("assessment")).run, estate);
        assert.equal((await navigate("migration")).run, pilot);
        estateKey = "b".repeat(64);
        assert.match((await navigate("assessment")).notice, /incompatible/);
        estateKey = site;
        date = "2026-12-30T12:00:00Z";
        assert.equal((await navigate("assessment")).run, pilot);
        await panel.select(join(workspacePath, "unknown"));
        assert.deepEqual((await navigate()).navigation, {});
        await panel.select(estate);
        assert.equal((await navigate("pin")).navigation.pinned, true);
        assert.equal((await navigate("unpin")).navigation.pinned, false);
        assert.deepEqual(readdirSync(workspacePath), []);
        const second = join(workspacePath, "second");
        await navigate("pin");
        const previous = (await navigate()).navigation.revision;
        const readBoth = async run => {
            if (run !== second) return readRun(run);
            const snap = await readRun(estate);
            snap.envelope.planning.assessed_at = "2026-12-31T12:00:00Z";
            return {...snap, run};
        };
        await panel.close();
        panel = await createPanel({workspacePath, run: second, readRun: readBoth});
        assert.equal((await navigate("pin")).navigation.history.length, 2);
        assert.match((await navigate("unpin", undefined, previous)).notice, /history changed/);
        await panel.select(pilot);
        assert.equal((await navigate("assessment", 1)).run, estate);
        assert.equal((await navigate("assessment", 0)).run, second);
        assert.equal((await navigate("unpin")).navigation.history.length, 1);
        assert.equal((await navigate("migration")).run, pilot);
});
