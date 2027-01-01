import { scatterLayout } from "./workspace.mjs";

// One chart at a time. Estate-wide evidence stays distinct from the filtered workbook list.
export function analysisPanel(h, env, state, { focusSource, openBook, bookName, sourceName, projectOf, workbookLabel, cuts, coverage, percent, scoreMark }) {
    const plan = env.planning;
    const books = plan.workbooks;
    const incomplete = env.assessment.assessment_reason === "lineage_incomplete";
    const referenceRows = new Map();
    const number = n => n.toLocaleString();
    const count = (n, noun) => `${number(n)} ${noun}${n === 1 ? "" : "s"}`;
    const caption = text => h("p", { class: "muted" }, text);
    const title = text => h("h2", {}, text);
    const note = text => h("div", { class: "tag" }, text);
    const bar = (name, value, max, mark = null) => [
        h("span", {}, name),
        h("span", { class: "track", "aria-hidden": "true" },
            h("span", { style: `width:${percent(value / (max || 1))}` })),
        h("b", {}, number(value), mark),
    ];
    function bars(rows) {
        const max = rows.reduce((high, [, n]) => Math.max(high, n), 0);
        return h("div", { class: "chart-list" }, rows.map(([name, n]) =>
            h("div", { class: "chart-row" }, ...bar(name, n, max))));
    }

    function usage() {
        if (!cuts.length) {
            return h("div", {}, title("Usage is sparse or incomplete"),
                caption("Choose scope manually. The recorded tiers are unproven."));
        }
        const curve = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        curve.setAttribute("viewBox", "0 0 300 96");
        curve.setAttribute("preserveAspectRatio", "none");
        curve.setAttribute("role", "img");
        curve.setAttribute("aria-label", "Cumulative lifetime views by workbook rank. " +
            cuts.map(c => `${c.target}% target first reached at rank ${c.rank}: ${percent(c.share)}.`).join(" "));
        const x = rank => 300 * rank / books.length;
        const y = b => 96 * (1 - b.cumulative_share);
        function line(points, cls) {
            const path = document.createElementNS(curve.namespaceURI, "polyline");
            path.setAttribute("points", points);
            path.setAttribute("class", cls);
            curve.append(path);
        }
        const total = books.reduce((sum, book) => sum + book.views_lifetime, 0);
        const points = `0,96 ${books.map(b => `${x(b.rank)},${y(b)}`).join(" ")}`;
        line(`${points} 300,96`, "area");
        line("0,48 300,48", "gridline");
        const annotations = [h("span", { class: "target", style: "bottom:50%" }, "50%"),
            h("span", { class: "target", style: "bottom:0" }, "0%")];
        const sharedRank = cuts.length === 2 && cuts[0].rank === cuts[1].rank;
        for (const {target, rank, share} of cuts) {
            const height = 96 * (1 - Number(target) / 100);
            line(`0,${height} 300,${height}`, `gridline cut-${target}`);
            annotations.push(h("span", {class: `target cut-${target}`, style: `bottom:${target}%`}, `${target}%`));
            annotations.push(h("span", {class: `crossing cut-${target}`, style: `left:${percent(rank / books.length)};bottom:${percent(share)}`}));
            if (sharedRank && target === "99") continue;
            const key = sharedRank ? "both-cuts" : `cut-${target}`;
            line(`${x(rank)},${96 * (1 - share)} ${x(rank)},96`, `guide ${key}`);
            annotations.push(h("span", {class: `rank ${key}`, style: `left:${percent(rank / books.length)}`}, number(rank)));
        }
        line(points, "curve");
        return h("div", { class: "usage" },
            h("div", { class: "usage-summary" },
                h("h2", {}, number(total), h("span", {}, " lifetime views")),
                h("p", {}, `Across ${count(books.length, "workbook")} in this assessment`),
                h("div", { class: "cutoffs", role: "group", "aria-label": "Filter by cumulative lifetime views" },
                    h("div", { class: "cut-head" }, h("span", {}, "Target"), h("span", {}, "Workbooks"), h("span", {}, "View share")),
                    coverage)),
            h("figure", { class: "coverage" },
                h("div", {class: "curve-plot"}, curve, annotations),
                h("figcaption", {}, "Cumulative share by workbook rank")));
    }

    function complexity(shown) {
        const scored = shown.filter(b => b.complexity != null);
        if (!scored.length) return caption("No measured complexity scores in this selection.");
        const ranked = [...scored].sort((a, b) => b.complexity - a.complexity).slice(0, 5);
        const highest = ranked[0].complexity;
        const measured = scored.filter(b => b.views_lifetime != null);
        const instruction = "Select a point to open a workbook or a number to choose from nearby workbooks.";
        const detail = h("div", { class: "point-label" }, instruction);
        const choices = h("div", {class: "point-choices"});
        const plot = h("div", { class: "scatter" });
        const axis = h("div", { class: "axis" });
        const describe = b => `${bookName(b)} · ${number(b.views_lifetime)} views · score ${b.complexity}`;
        function draw({width, height}) {
            const layout = scatterLayout(measured, width, height);
            choices.replaceChildren();
            detail.textContent = instruction;
            plot.replaceChildren(...layout.ticks.map(tick => h("span", { class: "tick", style: `bottom:${percent(tick.y)}` },
                h("span", {}, number(tick.views)))));
            axis.replaceChildren("0", h("span", {}, `Complexity (linear) → ${layout.highest}`));
            for (const {x, y, books: members} of layout.groups) {
                const group = members.length > 1;
                const book = members[0];
                const text = group ? `${count(members.length, "workbook")} nearby · select to choose` : describe(book);
                const preview = () => {
                    detail.textContent = text;
                    const mark = !group && scoreMark(book);
                    if (mark) detail.append(mark);
                };
                const choose = () => {
                    if (!group) return openBook(book);
                    choices.replaceChildren(...members.map(b => h("button", {type: "button", onclick: () => openBook(b)},
                        describe(b), scoreMark(b))));
                    choices.firstElementChild.focus();
                };
                plot.append(h("button", { type: "button", class: group ? "dot cluster" : "dot",
                    title: text, "aria-label": !group && book.complexity_understated ? `${text}, possibly understated` : text,
                    onfocus: preview, onmouseenter: preview, onclick: choose,
                    style: `left:${percent(x)};bottom:${percent(y)}` }, group ? number(members.length) : null));
            }
        }
        if (measured.length) {
            state.observer = new ResizeObserver(([entry]) => draw(entry.contentRect));
            state.observer.observe(plot);
        }
        return h("div", {}, h("div", { class: "chart-pair" },
            h("details", { class: "ranking", open: window.matchMedia("(min-width: 581px)").matches },
                h("summary", { class: "tag" }, "Highest complexity · filtered"), h("div", { class: "chart-list" },
                ranked.map(b => h("button", { type: "button", class: "chart-row", onclick: () => openBook(b) },
                    ...bar(bookName(b), b.complexity, highest, scoreMark(b)))))),
            measured.length ? h("div", {}, caption("Lifetime views ↑ · log(1 + views)"),
                plot, axis, detail, choices) : caption("Lifetime views unknown.")),
            caption(`${scored.length} of ${shown.length} scored · ${measured.length} with known views. Scores are not time estimates.`),
            h("details", {}, h("summary", {}, "How scores are calculated"),
                Object.entries(plan.weights).map(([field, weight]) => `${weight} × ${field.replaceAll("_", " ")}`).join(" + ")));
    }

    function lineage() {
        const byId = new Map(books.map(book => [book.luid, book]));
        const sourceProjects = new Map(plan.datasources.map(s => [s.luid, projectOf(s, null)]));
        const linked = plan.datasources.filter(s => s.consumers.length).sort((a, b) => b.consumers.length - a.consumers.length);
        const other = plan.datasources.filter(s => !s.consumers.length);
        const edges = linked.reduce((sum, s) => sum + s.consumers.length, 0);
        const ambiguous = plan.ambiguous_references;
        const workbook = id => {
            const book = byId.get(id);
            return book ? workbookLabel(book, "consumer") :
                h("span", {}, "Workbook outside observed inventory");
        };
        function reference(ref) {
            const book = byId.get(ref.workbook);
            const row = h("details", {}, h("summary", {}, h("span", {}, ref.name || "Unnamed source"), " → ",
                book ? bookName(book) : "Workbook outside inventory", ` · ${count(ref.candidates.length, "candidate")}`),
                h("div", {class: "muted"}, `Workbook ID: ${ref.workbook}`),
                ref.candidates.map(candidate => h("div", { class: "candidate" },
                    sourceProjects.get(candidate.luid) || candidate.project || "Project unknown",
                    h("code", {}, candidate.luid))));
            referenceRows.set(ref, row);
            return row;
        }
        return h("div", {}, note("Published source → workbook · whole estate"),
            title(`${count(edges, "confirmed link")} · ${plan.unresolved} unresolved`),
            incomplete ? h("div", {class: "banner warn", role: "status"},
                h("strong", {}, "Partial inventory. "), "Lineage is incomplete. Migration order cannot be established.") : null,
            h("div", {class: "lineage-links"},
                linked.length ? h("div", {}, caption("Select a published source to filter the workbook list."),
                    h("div", { class: "flow" }, linked.map(s =>
                        h("div", { class: "branch" },
                            h("button", { type: "button", class: "provider", value: s.luid, title: s.luid,
                                "aria-pressed": String(state.source === s.luid), onclick: () => focusSource(s.luid) },
                                sourceName(s), h("small", {}, `${count(s.consumers.length, "workbook")}${s.platform ? " · platform" : ""}`)),
                            h("div", { class: "consumers" }, s.consumers.map(workbook)))))) : null,
                ambiguous.length ? h("details", { class: "ambiguous", open: true },
                    h("summary", {}, `Needs review · ${count(ambiguous.length, "ambiguous reference")}`),
                    caption("Compare possible projects. No candidate has been selected."),
                    h("div", { class: "flow" }, ambiguous.map(reference))) : null),
            other.length ? h("details", {}, h("summary", {}, `Sources without confirmed links (${other.length})`),
                h("div", { class: "flow" }, other.map(s => h("div", {}, `${s.name} · ${projectOf(s)}${s.platform ? " · platform" : ""} · ${s.luid}`)))) : null,
            caption(`${count(plan.embedded, "embedded record")}${incomplete ? "" : " · partial lineage"}. No upstream tables inferred. Missing links do not prove disuse.`));
    }

    function activity() {
        if (plan.events == null) return h("div", {}, title("Activity unavailable"),
            caption(`Admin Insights: ${String(env.assessment.admin_insights_reason ?? env.assessment.admin_insights).replaceAll("_", " ")}. Lifetime views are separate.`));
        return h("div", {}, note("Admin Insights · whole estate"), title(`${count(plan.events, "event")} · ${number(plan.unmapped)} unmapped`),
            h("div", { class: "chart-pair" },
                h("div", {}, caption("By event type"), bars(plan.events_by_type)),
                h("div", {}, caption("By recorded day"), bars(plan.events_by_day))),
            caption("Events are not people or lifetime views. Only recorded days are shown. Live collection has not been verified."));
    }

    function access() {
        const decisions = plan.iam_cases.map(value => value.replaceAll("_", " "));
        return h("div", {}, note("Access · whole estate"), title(`${plan.permissions[0]} ${plan.permissions[1]}`),
            h("div", { class: "chart-pair" }, [["Access decisions", decisions], ["Locked projects", plan.locked_projects]].map(([name, rows]) =>
                h("div", {}, h("strong", {}, name), rows.length ? h("ul", { class: "chart-list" },
                    rows.map(row => h("li", {}, row ?? "Name withheld"))) : caption("None recorded")))),
            caption("These are observations, not Power BI permission mappings. Review access with the owner."));
    }

    const views = { Usage: usage, Complexity: complexity, Lineage: lineage, Activity: activity, Access: access };
    const body = h("div", { class: "analysis-body" });
    const nav = h("div", { class: "analysis-nav", role: "group", "aria-label": "Assessment analysis" });
    let selection = books;
    function show(name) {
        state.observer?.disconnect();
        referenceRows.clear();
        state.view = name;
        for (const button of nav.children) button.setAttribute("aria-pressed", String(button.value === name));
        body.replaceChildren(views[name](selection));
        const plot = body.querySelector(".curve-plot");
        if (plot) {
            // The crossings can have the same rank, or be just one workbook apart.
            const [first, last] = plot.querySelectorAll(".rank");
            if (cuts.length === 2) {
                const [low, high] = cuts;
                state.observer = new ResizeObserver(([{contentRect}]) => {
                    const gap = Math.abs(high.rank - low.rank) * contentRect.width / books.length;
                    plot.classList.toggle("close-ranks", !!last && gap < (first.offsetWidth + last.offsetWidth) / 2 + 8);
                    plot.classList.toggle("close-points", Math.hypot(gap, (high.share - low.share) * contentRect.height) < 13);
                });
                state.observer.observe(plot);
            }
        }
    }
    for (const name of Object.keys(views)) nav.append(h("button", { type: "button", value: name, onclick: () => show(name) }, name,
        name === "Lineage" && incomplete ? h("span", { class: "indicator", role: "img",
            "aria-label": `Incomplete lineage · ${plan.unresolved} unresolved`, title: "Unresolved references" },
            plan.unresolved || "!") : null));
    return {
        element: h("section", { class: "analysis" }, nav, body),
        openReference(ref) {
            show("Lineage");
            const row = referenceRows.get(ref);
            row.open = true;
            row.querySelector("summary").focus();
            row.scrollIntoView({block: "center"});
        },
        update(shown) {
            selection = shown;
            if (!body.childElementCount || state.view === "Complexity") show(state.view);
            else if (state.view === "Lineage") {
                for (const button of body.querySelectorAll("button.provider")) {
                    button.setAttribute("aria-pressed", String(button.value === state.source));
                }
            }
        },
    };
}
