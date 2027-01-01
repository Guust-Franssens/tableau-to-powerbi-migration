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

export function projectTotals(root) {
    const totals = new Map();
    const stack = [root];
    for (const node of stack) stack.push(...node.children);
    for (const node of stack.reverse()) {
        const row = {projects: 0, books: node.workbooks.length, sources: node.datasources.length, views: 0, unknown: 0};
        for (const book of node.workbooks) {
            if (book.views_lifetime == null) row.unknown++;
            else row.views += book.views_lifetime;
        }
        for (const child of node.children) {
            const nested = totals.get(child);
            row.projects += nested.projects + Number(!!child.luid);
            row.books += nested.books;
            row.sources += nested.sources;
            row.views += nested.views;
            row.unknown += nested.unknown;
        }
        totals.set(node, row);
    }
    return totals;
}

export function projectContents(node) {
    const branch = [node];
    for (const folder of branch) branch.push(...folder.children);
    return {books: branch.flatMap(folder => folder.workbooks), sources: branch.flatMap(folder => folder.datasources)};
}

export function projectSources(node, links) {
    const books = new Set(projectContents(node).books);
    const groups = new Map();
    for (const {source, book, kind} of links) {
        if (!source || !books.has(book)) continue;
        if (!groups.has(source)) groups.set(source, new Map());
        const consumers = groups.get(source);
        if (!consumers.has(book) || kind === "confirmed") consumers.set(book, kind);
    }
    return [...groups].sort((a,b) => b[1].size - a[1].size);
}

const alphabetical = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
const pathLabel = node => node.path_label ?? node.name;

export function sortedProjects(dirs, totals, order, search = false) {
    const name = node => search ? pathLabel(node) : node.name;
    return [...dirs].sort((a, b) => {
        // An orphan bucket isn't a Tableau project. Keep it below actual folders.
        if (!a.luid || !b.luid) return Number(!!b.luid) - Number(!!a.luid);
        const byBooks = order === "books" && totals.get(b).books - totals.get(a).books;
        return byBooks || alphabetical.compare(name(a), name(b)) * (order === "za" ? -1 : 1);
    });
}

export function projectBrowser(h, index, model, sourceName, select, bookDetails, migration) {
    const { root, items } = index;
    const totals = projectTotals(root);
    const panel = h("section", { class: "explorer" });
    const heading = h("h2");
    const summary = h("div", {class: "project-summary"});
    const titleBlock = h("div", {class: "project-title"}, heading, summary);
    const connected = h("details", {class: "connected"});
    const crumbs = h("nav", { "aria-label": "Project path" });
    const tools = h("div", {class: "project-tools"});
    const projectHeader = h("div", {class: "project-header"});
    const search = h("input", { type: "search", placeholder: "Find a project", "aria-label": "Find a project" });
    const sort = h("select", {"aria-label": "Sort projects", onchange: draw},
        h("option", {value: "az"}, "Name A–Z"), h("option", {value: "za"}, "Name Z–A"),
        h("option", {value: "books"}, "Most workbooks"));
    const contents = h("div", { class: "project-contents" });
    const assets = h("div", {class: "project-assets"});
    const totalsNote = h("small", {class: "muted"}, migration ?
        "Project totals include subprojects. The + button counts only new, eligible items." : "Project totals include subprojects.");
    const button = (text, onclick, title = "") => h("button", { type: "button", onclick, title }, text);
    const badge = item => item.contentType && item.contentType !== "Business" ?
        h("span", {class: "content-badge"}, item.contentType) : null;
    const dataSourceCount = n => `${n} data ${n === 1 ? "source" : "sources"}`;
    const views = total => !total.books ? "No workbooks" : total.unknown === total.books ? "Views unknown" :
        total.unknown ? `${total.views.toLocaleString()} known views · ${total.unknown} unknown` : `${total.views.toLocaleString()} lifetime views`;
    let current = root;
    let dependencies = [];
    function addProject(node, label) {
        if (!migration || !node.luid) return null;
        const {books, sources} = projectContents(node);
        if (!books.length && !sources.length) return null;
        const add = migration.addButton(books, label, false, sources, label ? null : pathLabel(node));
        if (label) add.title = `Add eligible workbooks and models from ${pathLabel(node)} and its subprojects. Outside workbooks are not added.`;
        return add;
    }
    function browse(node) {
        current = node;
        search.value = "";
        const total = totals.get(node);
        const roots = node.children.filter(n => n.luid).length;
        heading.textContent = node === root ? `${roots} top-level ${roots === 1 ? "project" : "projects"}` : node.label ?? node.name;
        const category = badge(node);
        if (category) heading.append(category);
        const books = `${total.books} ${total.books === 1 ? "workbook" : "workbooks"}`;
        summary.replaceChildren(h("span", {}, [books, dataSourceCount(total.sources), total.books ? views(total) : null].filter(Boolean).join(" · ")));
        const add = addProject(node, node.children.length ? "Add project & subprojects" : "Add to plan");
        dependencies = node.luid && total.books ? projectSources(node, model.links) : [];
        connected.open = false;
        connected.replaceChildren();
        if (dependencies.length) connected.append(h("summary", {},
            `Data sources linked to workbooks here (${dependencies.length})`));
        const parents = node.path?.slice(0, -1) ?? [];
        const back = button([h("span", {"aria-hidden": "true"}, "←"), "Back to all projects"], () => browse(root));
        back.className = "back-projects";
        crumbs.replaceChildren(back, ...parents
            .map(p => button(p.label ?? p.name, () => browse(p), p.luid)));
        tools.replaceChildren(node === root ? titleBlock : crumbs, search, sort);
        projectHeader.hidden = node === root;
        if (node !== root) {
            projectHeader.replaceChildren(titleBlock);
            if (add) projectHeader.append(add);
        }
        draw();
        if (panel.isConnected) {
            heading.focus();
            tools.scrollIntoView({block: "nearest"});
        }
    }
    function showSources(sources) {
        function ranked([source, consumers]) {
            const confirmed = [...consumers.values()].filter(kind => kind === "confirmed").length;
            const sourceRow = h("details", {}, h("summary", {}, h("span", {}, sourceName(source)),
                h("small", {}, `${confirmed} confirmed${consumers.size > confirmed ? ` · ${consumers.size-confirmed} recorded` : ""}`)),
                h("div", {class: "muted"}, `Published in: ${index.projects.get(source.project_luid)?.path_label ?? "Unknown"}`));
            sourceRow.addEventListener("toggle", () => {
                for (const [book, kind] of consumers) sourceRow.append(button(`${book.name} · ${kind}`, () => select("workbook", book.luid),
                    index.projects.get(book.project_luid)?.path_label || book.luid));
            }, {once: true});
            return sourceRow;
        }
        connected.append(
            h("small", {}, "Workbooks in this project and its subprojects can use data sources published elsewhere. Expand a data source to see the workbooks. Recorded matches still need confirmation."),
            ...sources.slice(0, 3).map(ranked));
        if (sources.length > 3) connected.append(h("details", {}, h("summary", {}, `Show ${sources.length - 3} more`), sources.slice(3).map(ranked)));
    }
    connected.addEventListener("toggle", () => {
        if (connected.open && connected.childElementCount === 1) showSources(dependencies);
    });
    function assetGroup(items, isBook) {
        const title = isBook ? "Workbooks" : "Published data sources";
        const metric = isBook ? "Lifetime views" : "Linked workbooks";
        const icon = document.getElementById(isBook ? "workbook-icon" : "datasource-icon");
        const links = items.some(asset => asset.tableauUrl);
        const rows = [...items].sort((a, b) => alphabetical.compare(a.name, b.name)).map(asset => {
            const value = isBook ? asset.views_lifetime?.toLocaleString() ?? "Unknown" :
                asset.consumers.length ? asset.consumers.length.toLocaleString() : "None confirmed";
            const details = h("details", {class: "project-asset"},
                h("summary", {}, icon.content.cloneNode(true), h("strong", {}, asset.name, badge(asset)),
                    links ? asset.tableauUrl ? h("a", {class: "tableau-link", href: asset.tableauUrl,
                        target: "_blank", rel: "noopener noreferrer", referrerPolicy: "no-referrer",
                        title: "Open in Tableau", "aria-label": `Open ${asset.name} in Tableau (new tab)`},
                        document.getElementById("external-link-icon").content.cloneNode(true)) :
                        h("span", {class: "missing-link", title: "Tableau link unavailable"}, "—") : null,
                    h("span", {"aria-label": `${metric}: ${value}`}, value)));
            details.addEventListener("toggle", () => {
                const linked = !isBook && migration ? migration.linkedBooks(asset) : [];
                const body = isBook ? [migration?.addButton([asset], "Add to plan", true), ...bookDetails(asset)] : [
                    linked.length ? h("p", {class: "muted"}, linked.map(b => b.name).join(" · ")) : null,
                    linked.length ? migration.addButton(linked, "Add linked workbooks") : null,
                    asset.consumers.length ?
                        button("View linked workbooks in Usage →", () => select("source", asset.luid)) :
                        h("p", {}, "No workbook links were confirmed. This data source may still be in use."),
                    h("details", {}, h("summary", {}, "Data source ID"), h("code", {}, asset.luid)),
                ];
                details.append(h("div", {class: "asset-details"}, body));
            }, {once: true});
            return !isBook && migration ? h("div", {class: "source-row"}, details, migration.sourceButton(asset)) : details;
        });
        return h("section", {class: `asset-group${links ? " with-links" : ""}${!isBook && migration ? " with-models" : ""}`},
            h("div", {class: "asset-heading"}, h("h3", {}, title, h("span", {}, ` (${items.length})`)),
                links ? h("span", {class: "tableau-heading"}, "Tableau") : null,
                h("span", {}, metric)), rows);
    }
    function draw() {
        const query = search.value.trim().toLowerCase();
        const dirs = query ? items.filter(node => pathLabel(node).toLowerCase().includes(query)) : current.children;
        connected.hidden = !!query || !dependencies.length;
        sort.hidden = !dirs.length;
        const rows = sortedProjects(dirs, totals, sort.value, !!query).map(node => {
            const total = totals.get(node);
            const {projects: nested, books, sources} = total;
            const name = query ? pathLabel(node) : (node.label ?? node.name);
            const row = button([
                h("span", {class: "folder-name"}, h("span", {class: "project-label"}, h("strong", {}, name), badge(node)),
                    h("small", {}, `${nested} subprojects · ${books} workbooks · ${dataSourceCount(sources)}`)),
                h("span", {}, String(nested)), h("span", {}, String(books)), h("span", {}, String(sources)),
                h("span", {class: "project-views", title: views(total)},
                    !books ? "N/A" : total.unknown ? views(total) : total.views.toLocaleString()),
                h("span", {"aria-hidden": "true"}, "›"),
            ], () => browse(node), pathLabel(node));
            row.className = "project-branch";
            const category = node.contentType && node.contentType !== "Business" ? `, ${node.contentType}` : "";
            row.setAttribute("aria-label", `${name}${category}, ${nested} subprojects, ${books} workbooks, ${dataSourceCount(sources)}, ${views(total)}`);
            return migration ? h("div", {class: "project-line"}, row, addProject(node)) : row;
        });
        if (dirs.length) rows.unshift(h("div", {class: "project-head"},
            h("span", {}, query ? `Matching paths (${dirs.length})` : "Project"),
            h("span", {}, "Subprojects"), h("span", {}, "Workbooks"), h("span", {}, "Data sources"), h("span", {}, "Lifetime views"),
            migration ? h("span", {class: "project-plan-label"}, "Add to plan") : null));
        totalsNote.hidden = !dirs.length;
        assets.replaceChildren();
        const {workbooks, datasources} = current;
        if (!query && (workbooks.length || datasources.length)) {
            assets.append(h("div", {class: "asset-intro"},
                h("strong", {}, current.luid ? "In this project" : "Project not established"),
                current.luid && workbooks.length ? button("View workbooks in Usage →", () => select("project", current.luid)) : null));
            if (workbooks.length) assets.append(assetGroup(workbooks, true));
            if (datasources.length) assets.append(assetGroup(datasources, false));
        }
        if (!rows.length && !assets.childElementCount) rows.push(h("span", {}, query ? "No matching projects." : "No content recorded here."));
        contents.replaceChildren(...rows);
        contents.scrollTop = 0;
    }
    search.addEventListener("input", draw);
    heading.tabIndex = -1;
    panel.append(tools, projectHeader, totalsNote, contents, assets, connected);
    browse(current);
    return panel;
}
