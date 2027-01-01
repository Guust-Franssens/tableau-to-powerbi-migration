// The two matrix directions share the same recorded cells. Neither direction evaluates effective access.
// Tableau's REST Write capability means Publish on a project and Overwrite on a workbook.
const labels = new Map([
    ["Read", "View"], ["Publish", "Publish"], ["Overwrite", "Overwrite"], ["WebAuthoring", "Web Edit"],
    ["ChangePermissions", "Set permissions"], ["Delete", "Delete"],
    ["ProjectLeader", "Project leader"], ["InheritedProjectLeader", "Inherited leader"],
    ["ViewUnderlyingData", "Full data"], ["ExportXml", "Download workbook"], ["Connect", "Full data query"],
    ["ExportData", "Summary data"], ["Filter", "Filter"], ["ExportImage", "Export image"],
    ["ShareView", "Share customized"], ["ViewComments", "View comments"], ["AddComment", "Add comment"],
]);
const explanations = {
    Read: "View this item. Seeing a project does not grant access to its contents.",
    Publish: "Publish content to this project.",
    Overwrite: "Save over the existing published workbook.",
    WebAuthoring: "Edit in a browser. Saving over the workbook requires Overwrite.",
    ExportData: "View or download summarized data.",
    ViewUnderlyingData: "View or download underlying data.",
    Connect: "Allow underlying data queries through Tableau APIs with the required API permissions.",
    ExportXml: "Download the workbook or save a copy.",
    InheritedProjectLeader: "Project leader access inherited from a parent project.",
};
const order = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
const alphabetic = (a, b) => order.compare(a.name, b.name) || order.compare(a.context, b.context);
const plural = (n, noun) => `${n.toLocaleString()} ${noun}${n === 1 ? "" : "s"}`;

export function accessModel(plan, index) {
    const {subjects, rules, locked} = plan.access;
    const locks = new Set(locked);
    const content = new Map();
    for (const project of index.items) {
        content.set(`project:${project.luid}`, {
            kind: "project", asset: project, name: project.label, context: project.path_label,
            locked: locks.has(project.luid), rows: new Map(),
        });
    }
    for (const book of plan.workbooks) {
        const home = index.projects.get(book.project_luid);
        content.set(`workbook:${book.luid}`, {
            kind: "workbook", asset: book, name: book.name, context: home?.path_label || book.project || "Project unknown",
            lockedParent: locks.has(book.project_luid), rows: new Map(),
        });
    }
    const names = new Map();
    for (const {name} of subjects) names.set(name, (names.get(name) || 0) + 1);
    let users = 0;
    const principals = subjects.map(({name, kind, members, local}, i) => ({
        kind, local, rows: new Map(),
        name: kind === "user" ? `User ${++users}` : !name ? `Group ${i + 1}` :
            names.get(name) > 1 ? `${name} (${i + 1})` : name,
        context: kind === "user" ? "Direct user rule" : [
            local ? "Local group" : "Group", members == null ? "Membership unknown" : plural(members, "member"),
        ].join(" · "),
    }));
    const denies = new Set(), exports = new Set();
    let denyCount = 0;
    for (const [kind, id, subject, capability, mode] of rules) {
        const item = content.get(`${kind}:${id}`);
        const principal = principals[subject];
        if (!item || !principal) continue;
        if (!item.rows.has(principal)) {
            const cells = new Map();
            item.rows.set(principal, cells);
            principal.rows.set(item, cells);
        }
        const cells = item.rows.get(principal);
        const column = capability === "Write" ? (kind === "project" ? "Publish" : "Overwrite") : capability;
        const previous = cells.get(column);
        cells.set(column, previous && previous !== mode ? "Both" : mode);
        if (mode === "Deny") {
            denyCount++;
            denies.add(item);
        }
        if (kind === "workbook" && mode === "Allow" && ["ExportData", "ViewUnderlyingData"].includes(capability))
            exports.add(item);
    }
    const items = [...content.values()].sort(alphabetic);
    const groups = principals.filter(p => p.kind === "group").sort(alphabetic);
    return {items, groups, denyCount, denies: [...denies].sort(alphabetic), exports: [...exports].sort(alphabetic),
        local: groups.filter(g => g.local), locked: items.filter(i => i.locked)};
}

// A folder can be needed for navigation without matching the filter or having a rule.
// Only an exact inventory object in the selection gets a selectable row and matrix cells.
export function permissionTree(index, items) {
    const matched = new Map(items.map(item => [item.asset, item]));
    const isDefault = node => ["Platform", "Sample"].includes(node.contentType);
    function folders(parent) {
        const projects = [...parent.children].sort((a, b) =>
            Number(isDefault(a)) - Number(isDefault(b)) || order.compare(a.name, b.name));
        const result = [];
        for (const node of projects) {
            const item = matched.get(node);
            const children = folders(node);
            if (!item && !children.length) continue;
            result.push({node, item, children, name: node.label ?? node.name, platform: isDefault(node)});
        }
        const books = parent.workbooks.map(book => matched.get(book)).filter(Boolean).sort(alphabetic);
        for (const item of books) result.push({node: item.asset, item, name: item.name, children: []});
        return result;
    }
    return folders(index.root);
}

const symbols = {Allow: "✓", Deny: "×", Both: "±", "Not recorded": "—"};
const typeName = {project: "Project", workbook: "Workbook", group: "Group", user: "User"};

export function accessFilters(model) {
    return {
        content: [
            ["All content", model.items],
            ["Projects", model.items.filter(item => item.kind === "project")],
            ["Workbooks", model.items.filter(item => item.kind === "workbook")],
            ["With explicit denies", model.denies],
            ["Locked projects", model.locked],
            ["Data export allowed", model.exports],
            ["Direct user rules", model.items.filter(item => [...item.rows.keys()].some(row => row.kind === "user"))],
        ],
        group: [["All groups", model.groups], ["Local Tableau groups", model.local]],
    };
}

export function accessPanel(h, plan, index) {
    const access = plan.access;
    const [value, label, coverage] = plan.permissions;
    const intro = h("div", {class: "access-intro"}, h("h2", {}, "Tableau permissions"),
        h("p", {}, "Recorded rules, not effective access. Site roles, group membership and ownership also affect what people can do."));
    if (!access || access.unavailable) {
        return {element: h("section", {class: "access"}, intro, h("p", {}, `${value} ${label}. Rule details unavailable for this snapshot.`),
            h("p", {}, `Locked projects: ${plan.locked_projects.map(name => name ?? "Name withheld").join(", ") || "None recorded"}`),
            ...plan.iam_cases.map(name => h("p", {}, name.replaceAll("_", " "))))};
    }
    const model = accessModel(plan, index);
    const filters = accessFilters(model);
    const metrics = h("dl", {class: "access-metrics"}, [
        ["Permission entries", typeof value === "number" ? value.toLocaleString() : value],
        ["Tableau groups", access.listedGroups], ["Locked projects", model.locked.length], ["Explicit denies", model.denyCount],
    ].map(([name, n]) => h("div", {}, h("dt", {}, name), h("dd", {}, n.toLocaleString()))));
    const warnings = [
        coverage !== "ok" && `${value} ${label}.`,
        access.groupsPartial && "Group inventory is incomplete.",
        access.omitted > 0 && `${plural(access.omitted, "rule")} could not be matched or displayed.`,
    ].filter(Boolean);
    const explorer = h("section", {class: "permission-explorer"});
    const search = h("input", {type: "search", oninput: () => filter()});
    const scope = h("select", {onchange: () => filter()});
    const list = h("div", {class: "permission-options"});
    const detail = h("div", {class: "permission-detail"});
    const modes = h("div", {class: "permission-modes", role: "group", "aria-label": "Explore rules"},
        ["By content", "By group"].map((text, i) => h("button", {type: "button", onclick: () => switchMode(i === 1)}, text)));
    const expanded = new Set();
    const icon = kind => document.getElementById(`${kind}-icon`).content.cloneNode(true);
    let byGroup, choices, selected, syncColumns;

    function treeRow(branch, depth, open, toggle) {
        const {node, name, item, children} = branch;
        const kind = item?.kind ?? "project";
        const path = item?.context ?? node.path_label ?? name;
        const title = kind === "project" ? path : `${name} · ${path}`;
        const caret = children.length ? h("button", {type: "button", class: "permission-caret",
            "aria-expanded": String(open), "aria-label": `${open ? "Collapse" : "Expand"} ${name}`,
            onclick: toggle}, h("span", {"aria-hidden": "true"}, "›")) : h("span", {});
        const label = [icon(kind), h("span", {class: "tree-name"}, name)];
        const target = item ? h("button", {type: "button", class: "tree-target", title,
            "aria-label": `${typeName[kind]}: ${title}`, onclick: () => byGroup ? inspect(item) : choose(item)}, label) :
            h("span", {class: "tree-context", title: `${title} · Parent folder only`}, label);
        if (item && !byGroup) {
            item.button = target;
            target.setAttribute("aria-pressed", String(selected === item));
        }
        return h("div", {class: "permission-tree-row", style: `--level:${depth}`}, caret, target);
    }

    function renderTree(branches, opened, redraw, append, section) {
        let platform = false;
        function visit(branch, depth) {
            if (branch.platform && !platform) {
                platform = true;
                section("Tableau platform and samples");
            }
            const open = opened.has(branch.node);
            const row = treeRow(branch, depth, open, () => {
                if (open) opened.delete(branch.node);
                else opened.add(branch.node);
                redraw(branch.node);
            });
            append(row, branch);
            if (open) for (const child of branch.children) visit(child, depth + 1);
        }
        for (const branch of branches) visit(branch, 0);
    }

    function itemLabel(item) {
        const context = item.kind === "project" && item.name === item.context ? "Project" :
            item.kind === "workbook" ? `Workbook · ${item.context}` : item.context;
        return h("span", {class: "permission-label", title: `${item.name} · ${context}`},
            h("strong", {}, item.name), h("small", {}, context));
    }
    function choose(item) {
        selected?.button?.setAttribute("aria-pressed", "false");
        selected = item;
        item?.button?.setAttribute("aria-pressed", "true");
        syncColumns = null;
        if (!item) {
            detail.replaceChildren(h("p", {}, "No matches. Try a different search or filter."));
            return;
        }
        const context = item.kind === "group" ? item.context :
            item.context === item.name ? typeName[item.kind] : `${typeName[item.kind]} · ${item.context}`;
        const header = h("div", {class: "permission-target"}, h("strong", {}, item.name), h("small", {}, context));
        const notice = item.locked ? "Content permissions are locked to this project." :
            item.lockedParent ? "The parent project locks content permissions. Review the project rules." : null;
        detail.replaceChildren(header);
        if (notice) detail.append(h("p", {}, notice));
        if (!item.rows.size) {
            detail.append(h("p", {}, "No direct rules recorded here. This does not mean access is denied."));
            return;
        }
        const present = new Set([...item.rows.values()].flatMap(cells => [...cells.keys()]));
        const columns = [...new Set([...labels.keys(), ...present])].filter(key => present.has(key));
        const matrix = h("table", {"aria-label": `Recorded permissions for ${item.name}`},
            h("thead", {}, h("tr", {}, h("th", {scope: "col"}, byGroup ? "Content" : "Group or user"),
                columns.map(key => h("th", {scope: "col", title: explanations[key] ?? key},
                    labels.get(key) ?? key.replace(/([a-z])([A-Z])/g, "$1 $2"))))));
        const rows = h("tbody");
        const legend = h("div", {class: "rule-legend"});
        const used = new Set(["Allow", "Deny", "Not recorded"]);
        if (byGroup && [...item.rows.values()].some(cells => [...cells.values()].includes("Both"))) used.add("Both");
        function ruleRow(other, name) {
            if (!other) return h("tr", {class: "parent-only"}, h("th", {scope: "row"}, name),
                h("td", {colSpan: columns.length}, "No direct project rule recorded"));
            const cells = item.rows.get(other);
            return h("tr", {}, h("th", {scope: "row"}, name), columns.map(key => {
                const mode = cells.get(key) ?? "Not recorded";
                used.add(mode);
                return h("td", {class: `rule-${mode.split(" ")[0]}`, title: `${labels.get(key) ?? key}: ${mode}`, "aria-label": mode}, symbols[mode]);
            }));
        }
        if (byGroup) {
            const tree = permissionTree(index, [...item.rows.keys()]);
            const opened = new Set();
            const folders = [];
            function collect(branch) {
                if (branch.children.length) folders.push(branch.node);
                branch.children.forEach(collect);
            }
            tree.forEach(collect);
            // Keep small matrices readable in full. Large groups start at project level.
            if (item.rows.size <= 50) for (const node of folders) opened.add(node);
            const toggleAll = h("button", {type: "button", class: "guide-link", onclick: () => {
                if (opened.size) opened.clear();
                else for (const node of folders) opened.add(node);
                drawRows();
            }});
            function drawRows(focus) {
                const children = [];
                let caret;
                renderTree(tree, opened, drawRows, (row, branch) => {
                    children.push(ruleRow(branch.item, row));
                    if (branch.node === focus) caret = row.firstElementChild;
                }, text => children.push(h("tr", {class: "permission-section"}, h("th", {colSpan: columns.length + 1}, text))));
                rows.replaceChildren(...children);
                toggleAll.textContent = opened.size ? "Collapse all" : "Expand all";
                caret?.focus({preventScroll: true});
                syncColumns?.();
            }
            drawRows();
            if (folders.length) legend.append(toggleAll);
        } else {
            for (const other of [...item.rows.keys()].sort(alphabetic)) {
                const name = other.kind === "user" ? h("div", {}, itemLabel(other)) :
                    h("button", {type: "button", onclick: () => inspect(other)}, itemLabel(other));
                rows.append(ruleRow(other, name));
            }
        }
        matrix.append(rows);
        legend.prepend(...[...used].map(mode =>
            h("span", {}, h("b", {class: `rule-${mode.split(" ")[0]}`, "aria-hidden": "true"}, symbols[mode]), mode)));
        const scroll = h("div", {class: "rule-scroll", tabIndex: 0, role: "region", "aria-label": "Permission matrix"}, matrix);
        const pan = (direction, text, arrow) => h("button", {type: "button", title: text, "aria-label": text,
            onclick: () => {
                const fixed = matrix.rows[0].cells[0].offsetWidth;
                scroll.scrollBy(direction * Math.max(60, scroll.clientWidth - fixed - 80), 0);
            }}, arrow);
        const left = pan(-1, "Previous permissions", "←");
        const right = pan(1, "More permissions", "→");
        const controls = h("span", {class: "rule-pan", hidden: true}, plural(columns.length, "column"), left, right);
        const sync = () => {
            const max = scroll.scrollWidth - scroll.clientWidth;
            controls.hidden = max < 2;
            left.disabled = scroll.scrollLeft < 1;
            right.disabled = scroll.scrollLeft >= max - 1;
        };
        scroll.addEventListener("scroll", sync);
        legend.append(controls);
        detail.append(legend, scroll);
        syncColumns = sync;
        sync();
    }
    function filter(preferred) {
        const q = search.value.trim().toLowerCase();
        const items = choices[scope.selectedIndex][1].filter(item => `${item.name} ${item.context}`.toLowerCase().includes(q));
        let first;
        if (byGroup) {
            list.replaceChildren(...items.map(item => {
                item.button = h("button", {type: "button", onclick: () => choose(item)}, icon("group"), itemLabel(item));
                return item.button;
            }));
            first = items[0];
        } else {
            const tree = permissionTree(index, items);
            const filtered = q || scope.selectedIndex !== 0;
            const opened = filtered ? new Set() : expanded;
            function reveal(branch) {
                first ??= branch.item;
                let found = branch.item === preferred && !!preferred;
                for (const child of branch.children) if (reveal(child)) found = true;
                if (branch.children.length && (filtered || found || !branch.item)) opened.add(branch.node);
                return found;
            }
            tree.forEach(reveal);
            function drawRows(focus) {
                const children = [];
                let caret;
                renderTree(tree, opened, drawRows, (row, branch) => {
                    children.push(row);
                    if (branch.node === focus) caret = row.firstElementChild;
                }, text => children.push(h("div", {class: "permission-section"}, text)));
                list.replaceChildren(...children);
                caret?.focus({preventScroll: true});
            }
            drawRows();
        }
        choose(items.includes(preferred) ? preferred : first);
        list.scrollTop = 0;
        requestAnimationFrame(() => {
            const button = selected?.button;
            if (!button || !list.contains(button)) return;
            const row = button.closest(".permission-tree-row") ?? button;
            if (row.offsetTop + row.offsetHeight > list.clientHeight) list.scrollTop = row.offsetTop - list.clientHeight / 2;
        });
    }
    function switchMode(group, preferred) {
        byGroup = group;
        modes.firstElementChild.setAttribute("aria-pressed", String(!group));
        modes.lastElementChild.setAttribute("aria-pressed", String(group));
        choices = group ? filters.group : filters.content;
        scope.replaceChildren(...choices.map(([name, items]) => h("option", {}, `${name} (${items.length.toLocaleString()})`)));
        scope.setAttribute("aria-label", group ? "Filter groups" : "Filter content");
        search.value = "";
        search.placeholder = group ? "Find a group" : "Find a project or workbook";
        search.setAttribute("aria-label", search.placeholder);
        filter(preferred ?? (group ? model.groups.find(g => g.rows.size) : model.denies[0] ?? model.items.find(i => i.rows.size)));
    }
    function inspect(item) {
        switchMode(item.kind === "group", item);
        item.button.focus({preventScroll: true});
        explorer.scrollIntoView({block: "nearest"});
    }
    const grid = h("div", {class: "permission-grid"}, h("div", {class: "permission-picker"}, search, scope, list),
        h("div", {class: "permission-results"}, detail,
            h("p", {class: "access-foot"}, "User names are hidden. No permissions are changed or mapped to Power BI.")));
    explorer.append(h("div", {class: "permission-title"}, h("h3", {}, "Permission explorer"), modes), grid);
    switchMode(false);

    const element = h("section", {class: "access"}, intro, metrics,
        warnings.length ? h("p", {class: "access-caution"}, warnings.join(" "), " Counts reflect recorded evidence only.") : null,
        explorer);
    function resize() {
        // Use the document position, not the scroll position, so scrolling never resizes the lists.
        const top = grid.getBoundingClientRect().top + window.scrollY;
        grid.style.setProperty("--access-top", `${Math.ceil(top)}px`);
        syncColumns?.();
    }
    return {element, resize};
}
