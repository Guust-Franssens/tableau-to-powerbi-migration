// An unresolved reference has no known home project, not one link per candidate.
export function lineageModel(plan, index, review) {
    const books = new Map(plan.workbooks.map(b => [b.luid, b]));
    const sources = new Map(plan.datasources.map(s => [s.luid, s]));
    const observations = new Map(plan.ambiguous_references.map((r, i) => [r, review?.rows?.[i]]));
    const links = [];
    function add(source, id, ref) {
        const book = books.get(id);
        const home = index.projects.get(source?.project_luid);
        const target = index.projects.get(book?.project_luid);
        const kind = !source ? "pending" : ref ? "recorded" : "confirmed";
        links.push({source, book, ref, home, target, kind, outside: !!(home && target && home !== target)});
    }
    for (const source of plan.datasources) {
        for (const id of source.consumers) add(source, id);
    }
    for (const ref of plan.ambiguous_references) {
        const result = observations.get(ref);
        const match = result?.state === "matched" && ref.candidates.some(c => c.luid === result.provider)
            ? sources.get(result.provider) : null;
        add(match, ref.workbook, ref);
    }
    const unplaced = Math.max(0, plan.unresolved - plan.ambiguous_references.length);
    return {links: markShared(links), unplaced, pending: unplaced + links.filter(l => l.kind === "pending").length};
}

function markShared(links) {
    const destinations = new Map();
    for (const {source, target} of links) {
        if (!source || !target) continue;
        if (!destinations.has(source)) destinations.set(source, new Set());
        destinations.get(source).add(target);
    }
    return links.map(link => ({...link, shared: destinations.get(link.source)?.size > 1}));
}

// Hide only confirmed links between recognized defaults in the very same project.
function internalLink({kind, home, target, source, book}) {
    return kind === "confirmed" && home && home === target && ["Platform", "Sample"].includes(source?.contentType) &&
        book?.contentType === source.contentType;
}

export function planningLinks(links) {
    const visible = links.filter(link => !internalLink(link));
    return visible.length === links.length ? links : markShared(visible);
}

// A reference is not a dependency until the survey has identified both endpoints.
// Key both directions by inventory object so namesakes never merge.
export function dependencyIndex(plan, links) {
    const entries = items => new Map(items.map(asset => [asset, {asset, related: new Map(), reviews: [], missing: 0, outside: false}]));
    const sources = entries(plan.datasources);
    const books = entries(plan.workbooks);
    for (const link of links) {
        const source = sources.get(link.source);
        const book = books.get(link.book);
        if (link.kind !== "confirmed") {
            book?.reviews.push(link);
            source?.reviews.push(link);
        } else if (source && book) {
            source.related.set(link.book, link.target ?? null);
            book.related.set(link.source, link.home ?? null);
            if (link.outside) source.outside = book.outside = true;
        } else if (source || book) {
            (source ?? book).missing++;
        }
    }
    function ranked(rows) {
        return [...rows.values()].map(row => {
            const branches = new Map();
            for (const [other, project] of row.related) {
                if (!branches.has(project)) branches.set(project, []);
                branches.get(project).push(other);
            }
            return {...row, branches, projects: branches.size - Number(branches.has(null))};
        }).sort((a, b) => b.related.size - a.related.size || b.projects - a.projects || b.reviews.length - a.reviews.length ||
            a.asset.name.localeCompare(b.asset.name, undefined, {numeric: true}));
    }
    return {sources: ranked(sources), books: ranked(books)};
}

export function dependencyFilters(rows, byBook, hidden) {
    const linked = row => row.related.size > 0 || row.missing > 0 || hidden(row.asset);
    return [
        ["", byBook ? "All workbooks" : "All data sources", rows],
        ["linked", "Confirmed links", rows.filter(linked)],
        ["none", "No confirmed links", rows.filter(row => !linked(row))],
        ["shared", byBook ? "Sources in multiple projects" : "Used in multiple projects", rows.filter(row => row.projects > 1)],
        ["outside", byBook ? "Uses another project" : "Used outside home project", rows.filter(row => row.outside)],
        ["review", byBook ? "Needs review" : "Recorded matches", rows.filter(row => row.reviews.length)],
    ];
}

export function dependencyExplorer(h, plan, allLinks, links, {projectOf, sourceName, bookName, openBook, openReview, focusSource, icon, migration}) {
    const count = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
    const search = h("input", {type: "search", oninput: () => draw()});
    const filter = h("select", {"aria-label": "Filter dependencies", onchange: () => draw()});
    const list = h("div", {class: "trace-list"});
    const detail = h("section", {class: "trace-detail", "aria-label": "Selected dependencies"});
    const modes = h("div", {class: "permission-modes", role: "group", "aria-label": "Trace direction"},
        ["By data source", "By workbook"].map((text, i) =>
            h("button", {type: "button", onclick: () => switchTo(i === 1)}, text)));
    const element = h("div", {class: "trace"},
        h("div", {class: "trace-picker"}, modes, search, filter, list), detail);
    let data = dependencyIndex(plan, links);
    let byBook, selected, choices;
    const internal = new Set(allLinks.filter(internalLink).flatMap(link => [link.source, link.book]));
    const hidden = asset => links.length < allLinks.length && internal.has(asset);

    function show(row, active) {
        selected = row?.asset;
        for (const button of list.children) button.setAttribute("aria-pressed", String(button === active));
        detail.scrollTop = 0;
        if (!row) {
            detail.replaceChildren(h("p", {class: "muted"}, "No matches. Try a different search or filter."));
            return;
        }
        const {asset, branches, projects, related, reviews, missing} = row;
        const noun = byBook ? "data source" : "workbook";
        const projectCount = `${count(projects, "project")}${branches.has(null) ? " + unknown project" : ""}`;
        const usage = byBook || related.size ? h("button", {type: "button", class: "guide-link",
            onclick: () => byBook ? openBook(asset) : focusSource(asset.luid)},
            byBook ? "View in Usage →" : "View workbooks in Usage →") : null;
        const category = asset.contentType && asset.contentType !== "Business" ? ` · ${asset.contentType}` : "";
        const header = h("div", {class: "trace-title"},
            h("div", {}, h("h3", {}, asset.name), h("small", {}, projectOf(asset), category)), usage);
        detail.replaceChildren(header);
        if (migration) detail.append(byBook ? migration.addButton([asset], "Add to plan", true) :
            h("div", {class: "plan-actions"}, migration.sourceButton(asset),
                related.size ? migration.addButton([...related.keys()], "Add linked workbooks") : null));
        if (!byBook) detail.append(h("details", {class: "source-identity"},
            h("summary", {}, "Data source ID"), h("code", {}, asset.luid)));
        if (related.size) {
            detail.append(h("p", {class: "trace-impact", role: "status"},
                byBook ? "Depends on " : "Used by ", h("strong", {}, count(related.size, noun)), " · ", projectCount));
        } else if (!hidden(asset) && !missing) {
            detail.append(h("p", {class: "muted"}, byBook ?
                "No published data source was confirmed for this workbook." :
                "No workbook links were confirmed. This data source may still be in use."));
        }
        if (hidden(asset)) detail.append(h("p", {class: "muted"}, "Select “Include Tableau-only links” to see this item’s internal links."));
        if (reviews.length) {
            detail.append(h("div", {class: "trace-reviews"}, reviews.map(link => h("button", {
                type: "button", onclick: () => openReview(link.ref)},
            h("span", {}, link.kind === "recorded" ? "Recorded match" : "Needs review"),
            byBook ? link.ref.name || "Unnamed data source" : link.book?.name || "Workbook not listed",
            h("span", {"aria-hidden": "true"}, "→")))));
        }
        if (missing) detail.append(h("p", {class: "muted"}, `${count(missing, "reference")} outside the recorded inventory.`));
        if (!related.size) return;
        const diagram = h("div", {class: "trace-tree"});
        for (const [project, assets] of [...branches].sort(([, a], [, b]) => b.length - a.length)) {
            const path = project?.path_label ?? "Project unknown";
            const leaves = [...assets].sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric: true}));
            diagram.append(h("div", {class: "trace-branch"},
                h("div", {class: "trace-project", title: path}, icon("project"),
                    h("span", {}, project?.label ?? "Project unknown",
                        project?.path?.length > 1 ? h("small", {}, project.path.slice(0, -1).map(p => p.label ?? p.name).join(" / ")) : null)),
                h("div", {class: "trace-leaves"}, leaves.map(other => {
                    const full = byBook ? sourceName(other) : bookName(other);
                    return h("button", {type: "button", title: full, "aria-label": `Trace ${full}`,
                        onclick: () => switchTo(!byBook, other)}, icon(byBook ? "datasource" : "workbook"),
                        h("span", {}, other.name), h("span", {"aria-hidden": "true"}, "›"));
                }))));
        }
        detail.append(diagram);
    }
    function draw(preferred) {
        const query = search.value.trim().toLowerCase();
        const rows = choices[filter.selectedIndex][2].filter(({asset}) =>
            !query || [asset.name, asset.luid, projectOf(asset)].some(value => value?.toLowerCase().includes(query)));
        list.replaceChildren(...rows.map(row => {
            const {asset, related, reviews} = row;
            const full = byBook ? bookName(asset) : sourceName(asset);
            const button = h("button", {type: "button", onclick: () => show(row, button),
                title: `${full} · ${count(related.size, byBook ? "confirmed data source" : "confirmed workbook")}`},
                icon(byBook ? "workbook" : "datasource"),
                h("span", {class: "insight-label"}, h("strong", {}, asset.name), h("small", {}, projectOf(asset))),
                h("b", {}, related.size || "—", reviews.length ? h("span", {class: "trace-flag", title: "Needs review", "aria-label": "Needs review"}, "!") : null));
            return button;
        }));
        const position = Math.max(0, rows.findIndex(row => row.asset === preferred));
        const active = list.children[position];
        show(rows[position], active);
        list.scrollTop = active?.offsetTop ?? 0;
        return active;
    }
    function configure(value) {
        choices = dependencyFilters(byBook ? data.books : data.sources, byBook, hidden);
        filter.replaceChildren(...choices.map(([key, text, rows]) =>
            h("option", {value: key, disabled: !!key && !rows.length}, `${text} (${rows.length.toLocaleString()})`)));
        filter.value = value;
    }
    function switchTo(workbooks, preferred) {
        byBook = workbooks;
        modes.firstElementChild.setAttribute("aria-pressed", String(!byBook));
        modes.lastElementChild.setAttribute("aria-pressed", String(byBook));
        search.value = "";
        search.placeholder = byBook ? "Find a workbook or project" : "Find a data source, project or ID";
        search.setAttribute("aria-label", search.placeholder);
        configure("");
        const active = draw(preferred);
        if (preferred && active) active.focus({preventScroll: true});
    }
    // On a survey with only unresolved references, lead with a workbook someone can investigate.
    switchTo(!data.sources.length || (!data.sources[0].related.size && data.books.some(row => row.reviews.length)));
    return {element, select: (asset, isBook) => switchTo(isBook, asset), setLinks(next) {
        links = next;
        data = dependencyIndex(plan, next);
        configure(filter.value);
        draw(selected);
    }};
}

// Count unique source/workbook pairs for impact, but distinct workbooks per matrix cell.
export function projectMatrix(links, direct = false) {
    const rows = new Map(), columns = new Set(), sources = new Map(), projects = new Map();
    function summary(node) {
        if (!projects.has(node)) projects.set(node, {node, upstream: new Set(), downstream: new Set(), shared: 0, links: 0});
        return projects.get(node);
    }
    let cross = 0, omitted = 0, peak = 0;
    const project = node => {
        const group = direct ? node : node?.path?.[0];
        return group?.luid ? group : null;
    };
    for (const link of links) {
        if (link.kind !== "confirmed") continue;
        const {source, book} = link;
        if (!source || !book) { omitted++; continue; }
        const home = project(link.home), target = project(link.target);
        if (!sources.has(source)) sources.set(source, {home, books: new Set(), projects: new Set()});
        const rank = sources.get(source);
        if (rank.books.has(book)) continue;
        rank.books.add(book);
        if (target) rank.projects.add(target);
        if (!home || !target) { omitted++; continue; }
        const from = summary(home), to = summary(target);
        from.links++;
        if (home !== target) {
            cross++;
            from.downstream.add(target);
            to.upstream.add(home);
            to.links++;
        }
        if (!rows.has(home)) rows.set(home, new Map());
        const row = rows.get(home);
        if (!row.has(target)) row.set(target, new Map());
        const cell = row.get(target);
        if (!cell.has(book)) cell.set(book, []);
        cell.get(book).push(source);
        peak = Math.max(peak, cell.size);
        columns.add(target);
    }
    const alphabetical = (a, b) => a.path_label.localeCompare(b.path_label, undefined, {numeric: true});
    const shared = [...sources.values()].filter(r => r.projects.size > 1);
    for (const {home} of shared) if (projects.has(home)) projects.get(home).shared++;
    const reach = row => row.upstream.size + row.downstream.size;
    const byProject = [...projects.values()].sort((a, b) => reach(b) - reach(a) || b.links - a.links || alphabetical(a.node, b.node));
    const homes = byProject.filter(row => rows.has(row.node)).map(row => row.node);
    const targets = byProject.filter(row => columns.has(row.node)).map(row => row.node);
    return {rows, homes, targets, byProject, peak, cross, omitted, shared: shared.length};
}

const matrixRows = 10, matrixColumns = 8;
// Only page through columns that actually have a link from one of the visible rows.
export function matrixWindow(data, focus = null, start = 0, column = 0) {
    const homes = focus ? data.homes.filter(home => home === focus || data.rows.get(home).has(focus)) : data.homes;
    const visible = homes.slice(start, start + matrixRows);
    const targets = data.targets.filter(target => visible.some(home =>
        (!focus || target === focus || home === focus) && data.rows.get(home).has(target)));
    return {homes: visible, targets: targets.slice(column, column + matrixColumns), rowCount: homes.length, columnCount: targets.length};
}

export function projectDependencies(h, links, unresolved, {bookName, sourceName, icon, trace}) {
    const metrics = h("dl", {class: "access-metrics dependency-metrics"});
    const grid = h("div", {class: "dependency-grid"});
    const detail = h("div", {class: "dependency-detail"});
    const warning = h("p", {class: "muted"});
    const search = h("input", {type: "search", placeholder: "Find a project", "aria-label": "Find a project", oninput: display});
    const levels = h("select", {class: "project-level", "aria-label": "Project level", onchange: () => draw(levels.value === "direct")},
        h("option", {value: "top"}, "Top-level projects"), h("option", {value: "direct"}, "Direct projects"));
    const modes = h("div", {class: "permission-modes project-display", role: "group", "aria-label": "Project display"},
        ["List", "Matrix"].map((text, i) =>
            h("button", {type: "button", title: `${text} view`, "aria-label": `${text} view`,
                onclick: () => switchTo(i === 1)}, icon(text.toLowerCase()))));
    const sort = h("select", {"aria-label": "Sort projects", onchange: () => display()},
        h("option", {value: ""}, "Most connected"), h("option", {value: "name"}, "Name A–Z"),
        h("option", {value: "upstream"}, "Most dependencies"), h("option", {value: "downstream"}, "Most dependents"),
        h("option", {value: "shared"}, "Most shared data sources"));
    const focus = h("select", {"aria-label": "Focus matrix on a project", onchange: () => display()});
    const tools = h("div", {class: "overview-tools"}, search, sort, focus, levels, modes);
    const instructions = h("p", {class: "muted"});
    let data, direct = false, active, matrix = false;
    const matches = name => name.toLowerCase().includes(search.value.trim().toLowerCase());
    const count = n => `${n.toLocaleString()} ${n === 1 ? "workbook" : "workbooks"}`;
    function clearDetail() {
        active?.setAttribute("aria-pressed", "false");
        active = null;
        detail.replaceChildren();
    }
    function inspect(button, cell, path, container = grid) {
        const closing = button === active;
        clearDetail();
        if (closing) return;
        active = button;
        container.after(detail);
        button.setAttribute("aria-pressed", "true");
        const close = h("button", {type: "button", class: "guide-link", onclick: () => {
            clearDetail();
            button.focus();
        }}, "Close");
        const asset = (item, isBook) => h("button", {type: "button", class: "guide-link",
            onclick: () => trace(item, isBook)}, isBook ? bookName(item) : sourceName(item));
        detail.replaceChildren(h("div", {class: "insight-header"}, h("strong", {}, `${path} · ${count(cell.size)}`), close),
            h("div", {class: "dependency-pairs"}, [...cell].map(([book, sources]) =>
                h("div", {}, h("div", {}, sources.map(source => asset(source, false))),
                    h("span", {"aria-hidden": "true"}, "→"), asset(book, true)))));
        close.focus({preventScroll: true});
        detail.scrollIntoView({block: "nearest"});
    }
    function projectRow(row) {
        const {node, upstream, downstream, shared} = row;
        const branch = h("details", {class: "project-impact"},
            h("summary", {title: node.path_label,
                "aria-label": `${node.path_label}: depends on ${upstream.size} projects, used by ${downstream.size} projects, ${shared} shared data sources`},
            h("span", {}, icon("project"), h("span", {class: "insight-label"},
                h("strong", {}, node.label), node.path.length > 1 ? h("small", {}, node.path.slice(0, -1).map(p => p.label ?? p.name).join(" / ")) : null)),
            h("span", {}, upstream.size), h("span", {}, downstream.size), h("span", {}, shared)));
        function relationship(home, target, name) {
            const cell = data.rows.get(home).get(target);
            const button = h("button", {type: "button", "aria-pressed": "false", onclick: () =>
                inspect(button, cell, `${home.path_label} → ${target.path_label}`, sections)},
            h("span", {}, name), h("small", {}, count(cell.size)));
            return button;
        }
        function direction(title, nodes, incoming) {
            return h("div", {}, h("strong", {}, title), [...nodes]
                .sort((a, b) => a.path_label.localeCompare(b.path_label, undefined, {numeric: true}))
                .map(other => incoming ? relationship(other, node, other.path_label) :
                    relationship(node, other, other.path_label)));
        }
        const sections = h("div", {class: "project-directions"});
        branch.addEventListener("toggle", () => {
            if (!branch.open) {
                if (branch.contains(active)) clearDetail();
                return;
            }
            if (sections.childElementCount) return;
            if (upstream.size) sections.append(direction("Depends on", upstream, true));
            if (downstream.size) sections.append(direction("Used by", downstream, false));
            if (data.rows.get(node)?.has(node)) sections.append(relationship(node, node, "Within this project"));
            sections.append(h("button", {type: "button", class: "guide-link", onclick: () => {
                focus.value = String(data.byProject.indexOf(row));
                switchTo(true);
                focus.focus();
            }}, "View in matrix →"));
            branch.append(sections);
        });
        return branch;
    }
    function projects() {
        const rows = data.byProject.filter(row => matches(row.node.path_label));
        const name = (a, b) => a.node.path_label.localeCompare(b.node.path_label, undefined, {numeric: true});
        if (sort.value === "name") rows.sort(name);
        else if (sort.value) {
            const value = row => sort.value === "shared" ? row.shared : row[sort.value].size;
            rows.sort((a, b) => value(b) - value(a) || name(a, b));
        }
        if (!rows.length) return grid.append(h("p", {class: "muted"}, "No matching projects."));
        grid.append(h("div", {class: "project-ranking"},
            h("div", {class: "project-rank-head"}, h("span", {}, "Project"), h("span", {}, "Depends on"),
                h("span", {}, "Used by"), h("span", {}, "Shared data sources")), rows.map(projectRow)));
    }
    function draw(level) {
        direct = level;
        data = projectMatrix(links, direct);
        metrics.replaceChildren(...[["Shared data sources", data.shared], ["Cross-project links", data.cross],
            ["Unresolved references", unresolved]].map(([name, value]) =>
            h("div", {}, h("dt", {}, name), h("dd", {}, value.toLocaleString()))));
        warning.textContent = data.omitted ? `${data.omitted} confirmed links lack an asset or project at this level and are excluded from project counts.` : "";
        const options = data.byProject.map(({node}, i) => ({i, name: node.path_label}));
        options.sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric: true}));
        focus.replaceChildren(h("option", {value: ""}, "All connected projects"),
            ...options.map(({i, name}) => h("option", {value: String(i)}, name)));
        display();
    }
    function switchTo(useMatrix) {
        matrix = useMatrix;
        display();
    }
    function display() {
        clearDetail();
        grid.replaceChildren();
        modes.firstElementChild.setAttribute("aria-pressed", String(!matrix));
        modes.lastElementChild.setAttribute("aria-pressed", String(matrix));
        search.hidden = sort.hidden = matrix;
        focus.hidden = !matrix;
        tools.hidden = instructions.hidden = !data.peak;
        if (!data.peak) {
            grid.append(h("p", {class: "muted"}, "No confirmed links in this scope.",
                unresolved ? " Open Review links to check the unresolved references." : ""));
            return;
        }
        instructions.textContent = matrix ?
            "Rows supply data to columns. Each number counts distinct workbooks. Select it to see the links." :
            "Expand a project to see which other projects it depends on and which depend on it.";
        if (matrix) drawMatrix();
        else projects();
    }
    function drawMatrix() {
        const labels = new Set(), duplicates = new Set();
        for (const project of new Set([...data.homes, ...data.targets])) {
            if (labels.has(project.label)) duplicates.add(project.label);
            labels.add(project.label);
        }
        const label = project => duplicates.has(project.label) ? project.path_label : project.label;
        const table = h("table", {"aria-label": "Distinct workbooks by data source project and workbook project"});
        const pager = h("div", {class: "matrix-pager"});
        const selected = focus.value === "" ? null : data.byProject[Number(focus.value)].node;
        function page(start, column) {
            clearDetail();
            const {homes, targets, rowCount, columnCount} = matrixWindow(data, selected, start, column);
            table.style.minWidth = `${10 + 6 * targets.length}rem`;
            table.replaceChildren(h("thead", {}, h("tr", {}, h("th", {scope: "col"}, "Data source project"),
                targets.map(target => h("th", {scope: "col", title: target.path_label}, label(target))))),
                h("tbody", {}, homes.map(home => h("tr", {}, h("th", {scope: "row", title: home.path_label}, label(home)),
                    targets.map(target => {
                        if (selected && home !== selected && target !== selected) return h("td", {"aria-label": "Outside selection"});
                        const cell = data.rows.get(home).get(target);
                        if (!cell) return h("td", {class: "no-link", "aria-label": "No confirmed links"}, "—");
                        const path = `${home.path_label} → ${target.path_label}`;
                        const title = `${path}: ${count(cell.size)}`;
                        const button = h("button", {type: "button", title, "aria-label": title, "aria-pressed": "false",
                            style: `--heat:${Math.round(9 + 40 * cell.size / data.peak)}%`,
                            onclick: () => inspect(button, cell, path)}, cell.size.toLocaleString());
                        return h("td", {}, button);
                    })))));
            pager.replaceChildren();
            function controls(name, offset, size, total, move) {
                if (size === total) return;
                pager.append(h("span", {}, `${name} ${offset + 1}–${offset + size} of ${total}`,
                    h("button", {type: "button", disabled: !offset, "aria-label": `Previous ${name}`, onclick: () => move(-1)}, "←"),
                    h("button", {type: "button", disabled: offset + size >= total, "aria-label": `Next ${name}`, onclick: () => move(1)}, "→")));
            }
            controls("Rows", start, homes.length, rowCount, step => page(start + step * matrixRows, 0));
            controls("Columns", column, targets.length, columnCount, step => page(start, column + step * matrixColumns));
            scroll.scrollTop = scroll.scrollLeft = 0;
        }
        const scroll = h("div", {class: "matrix-scroll", tabIndex: 0, role: "region", "aria-label": "Project dependencies"}, table);
        page(0, 0);
        grid.append(pager, scroll);
    }
    const element = h("section", {class: "dependency-overview"}, metrics, tools, instructions, grid, warning);
    draw(false);
    return {element, setLinks(next) { links = next; draw(direct); }};
}
