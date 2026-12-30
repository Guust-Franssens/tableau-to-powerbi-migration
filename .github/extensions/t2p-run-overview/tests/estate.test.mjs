import assert from "node:assert/strict";
import test from "node:test";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createPanel } from "../server.mjs";
import { inventoryProjects, projectIndex, workbookProject } from "../estate.mjs";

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
        async function navigate(action) {
            const headers = { "x-panel-key": panel.key, "content-type": "application/json" };
            const base = panel.url.split("?")[0];
            const state = await (await fetch(`${base}api/state`, {headers})).json();
            if (!action) return state;
            return (await fetch(`${base}api/navigate`, { method: "POST", headers,
                body: JSON.stringify({run: state.run, generation: state.generation, action}) })).json();
        }
        assert.equal((await navigate("pin")).navigation.pinned, true);
        const [file] = readdirSync(workspacePath);
        assert.doesNotMatch(readFileSync(join(workspacePath, file), "utf8"), /PRIVATE_BOOK/);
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
});
