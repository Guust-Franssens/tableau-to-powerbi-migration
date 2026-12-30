// Project paths are for display. Containment and filters use recorded IDs only.
export function projectIndex(plan) {
    const projects = new Map();
    const unresolved = { name: "Project not established", children: [], workbooks: [], datasources: [] };
    const root = { name: "All projects", children: [], workbooks: [], datasources: [] };
    for (const row of plan.project_tree ?? []) {
        if (!row.luid) continue;
        projects.set(row.luid, projects.has(row.luid) ? null :
            { ...row, name: row.name || "Name withheld", children: [], workbooks: [], datasources: [] });
    }
    function ancestors(project) {
        const path = [];
        const visited = new Set();
        while (project) {
            if (visited.has(project)) return null;
            visited.add(project);
            path.unshift(project);
            if (!project.parent_luid) return path;
            project = projects.get(project.parent_luid);
        }
        return null;
    }
    const items = [];
    for (const node of projects.values()) {
        if (!node) continue;
        const path = ancestors(node);
        node.path = path ?? [unresolved, node];
        const parent = node.path.at(-2) ?? root;
        parent.children.push(node);
        items.push(node);
    }
    for (const kind of ["workbooks", "datasources"]) {
        for (const asset of plan[kind]) {
            const owner = projects.get(asset.project_luid) ?? unresolved;
            owner[kind].push(asset);
        }
    }
    const byName = (a, b) => a.name.localeCompare(b.name);
    for (const directory of [root, unresolved, ...items]) {
        directory.children.sort(byName);
        for (const [i, child] of directory.children.entries()) {
            const duplicate = [i - 1, i + 1].some(j => directory.children[j]?.name === child.name);
            child.label = duplicate ? `${child.name} · ${child.luid}` : child.name;
        }
    }
    for (const node of items) node.path_label = node.path.map(p => p.label ?? p.name).join(" / ");
    if (unresolved.children.length || unresolved.workbooks.length || unresolved.datasources.length) {
        root.children.push(unresolved);
    }
    return { root, items: items.sort(byName), projects };
}

export function workbookProject(index, book) {
    const owner = index.projects.get(book.project_luid);
    if (!owner) return { top: null, parent: book.project || "Project unknown", path: null };
    const first = owner.path[0];
    return {
        top: first === owner ? null : first.label ?? "Top level unknown",
        parent: owner.label,
        path: owner.path_label,
    };
}

// Two branches can have the same root, leaf and workbook name. Show the middle path only then.
export function inventoryProjects(index, books) {
    const rows = new Map();
    const seen = new Map();
    const fullPaths = new Map();
    for (const book of books) {
        const project = workbookProject(index, book);
        const key = JSON.stringify([project.top, project.parent, book.name]);
        const previous = seen.get(key);
        if (previous) {
            previous.showPath = true;
            project.showPath = true;
        }
        seen.set(key, project);
        const full = JSON.stringify([project.path ?? project.parent, book.name]);
        const other = fullPaths.get(full);
        if (other) {
            rows.get(other).identifier = other.luid;
            project.identifier = book.luid;
        }
        fullPaths.set(full, book);
        rows.set(book, project);
    }
    return rows;
}

export function projectBrowser(h, index, site, filters, select) {
    const { root, items, projects } = index;
    const panel = h("details", { class: "explorer" });
    const heading = h("summary");
    const crumbs = h("nav", { "aria-label": "Project path" });
    const search = h("input", { type: "search", placeholder: "Find a project", "aria-label": "Find a project" });
    const contents = h("div", { class: "project-contents" });
    const button = (text, onclick, title = "") => h("button", { type: "button", onclick, title }, text);
    const pathLabel = node => node.path_label ?? node.name;
    let current = projects.get(filters.project) ?? root;
    const choose = (field, id) => {
        if (!window.matchMedia("(min-width: 1000px)").matches) panel.open = false;
        heading.focus();
        select(field, id);
    };
    function browse(node) {
        current = node;
        search.value = "";
        crumbs.replaceChildren(button(site || "Site", () => browse(root)), ...(node.path ?? (node === root ? [] : [node]))
            .map(p => button(p.label ?? p.name, () => browse(p), p.luid)));
        draw();
    }
    function draw() {
        const query = search.value.trim().toLowerCase();
        const dirs = query ? items.filter(node => pathLabel(node).toLowerCase().includes(query)) : current.children;
        const rows = dirs.map(node => button([
            h("strong", {}, query ? pathLabel(node) : (node.label ?? node.name)),
            h("small", {}, `${node.children.length} subprojects · ${node.workbooks.length} workbooks · ${node.datasources.length} sources`),
        ], () => browse(node), node.luid));
        if (!query) {
            if (current.luid && current.workbooks.length) {
                rows.push(button(`Filter to ${current.workbooks.length} direct workbooks`, () => choose("project", current.luid)));
            }
            for (const [kind, title] of [["workbooks", "Workbooks"], ["datasources", "Published sources"]]) {
                if (!current[kind].length) continue;
                rows.push(h("strong", {}, title));
                for (const asset of current[kind]) {
                    if (kind === "workbooks") {
                        rows.push(button(asset.name, () => choose("workbook", asset.luid), asset.luid));
                    } else if (asset.consumers.length) {
                        rows.push(button(`${asset.name} · ${asset.consumers.length} linked`, () => choose("source", asset.luid), asset.luid));
                    } else {
                        rows.push(h("span", { title: asset.luid }, `${asset.name} · No confirmed links`));
                    }
                }
            }
        }
        contents.replaceChildren(...(rows.length ? rows : [h("span", {}, query ? "No matching projects." : "No content recorded here.")]));
        contents.scrollTop = 0;
    }
    search.addEventListener("input", draw);
    panel.append(heading, crumbs, search, contents);
    browse(current);
    return {
        element: panel,
        sync() {
            const project = projects.get(filters.project);
            heading.textContent = `Browse projects · ${site || "Site unknown"}${project ? ` / ${pathLabel(project)}` : ""}`;
        },
    };
}
