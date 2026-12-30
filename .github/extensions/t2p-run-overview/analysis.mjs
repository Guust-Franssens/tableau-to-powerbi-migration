// One chart at a time. Estate-wide evidence stays distinct from the filtered workbook list.
export function analysisPanel(h, env, state, focusSource, openBook, coverageButton) {
    const plan = env.planning;
    const books = plan.workbooks;
    const number = n => n.toLocaleString();
    const count = (n, noun) => `${number(n)} ${noun}${n === 1 ? "" : "s"}`;
    const percent = share => `${Number((100 * share).toFixed(1))}%`;
    const caption = text => h("p", { class: "muted" }, text);
    const title = text => h("h2", {}, text);
    const note = text => h("div", { class: "tag" }, text);
    const bar = (name, value, max) => [
        h("span", {}, name),
        h("span", { class: "track", "aria-hidden": "true" },
            h("span", { style: `width:${percent(value / (max || 1))}` })),
        h("b", {}, number(value)),
    ];
    function bars(rows) {
        const max = rows.reduce((high, [, n]) => Math.max(high, n), 0);
        return h("div", { class: "chart-list" }, rows.map(([name, n]) =>
            h("div", { class: "chart-row" }, ...bar(name, n, max))));
    }

    function usage() {
        const first = plan.coverage["80"];
        const cut = books.find(b => b.rank === first);
        if (plan.sparse || env.assessment.assessment === "degraded_primary" || !cut) {
            return h("div", {}, title("Usage is sparse or incomplete"),
                caption("Choose scope manually. The recorded tiers are unproven."));
        }
        const share = percent(cut.cumulative_share);
        const later = plan.coverage["99"];
        const headline = first === 1 ? `One workbook accounts for ${share} of views` :
            `${first} of ${books.length} workbooks account for ${share} of views`;
        const curve = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        curve.setAttribute("viewBox", "0 0 300 96");
        curve.setAttribute("preserveAspectRatio", "none");
        curve.setAttribute("role", "img");
        curve.setAttribute("aria-label", "Cumulative lifetime views by workbook rank, from zero to 100 percent");
        const x = rank => 300 * rank / books.length;
        const y = b => 96 * (1 - b.cumulative_share);
        function line(points, cls) {
            const path = document.createElementNS(curve.namespaceURI, "polyline");
            path.setAttribute("points", points);
            path.setAttribute("class", cls);
            curve.append(path);
        }
        const points = `0,96 ${books.map((b, i) => `${x(i + 1)},${y(b)}`).join(" ")}`;
        line(`${points} 300,96`, "area");
        line(points, "curve");
        const marker = x(books.indexOf(cut) + 1);
        line(`0,${y(cut)} ${marker},${y(cut)} ${marker},96`, "guide");
        return h("div", { class: "chart-pair" },
            h("div", {}, note("Lifetime usage"), title(headline),
                h("div", { class: "chips" }, [first, later].map((rank, i) =>
                    rank && rank < books.length && (!i || rank !== first) ? coverageButton(i ? "99" : "80") : null))),
            h("div", { class: "coverage" }, h("div", { class: "axis" }, "Cumulative views", h("span", {}, "100%")),
                curve, h("div", { class: "axis" }, "0", h("span", {}, `${books.length} workbooks by rank`))));
    }

    function complexity(shown) {
        const scored = shown.filter(b => b.complexity != null);
        if (!scored.length) return caption("No measured complexity scores in this selection.");
        const highest = scored.reduce((high, b) => Math.max(high, b.complexity), 0);
        const mostViews = scored.reduce((high, b) => Math.max(high, b.views_lifetime), 0);
        const detail = h("div", { class: "point-label" }, "Select a point to open its workbook.");
        const plot = h("div", { class: "scatter" });
        for (const book of scored) {
            const text = `${book.name} · ${number(book.views_lifetime)} views · score ${book.complexity}${book.complexity_understated ? " (understated)" : ""}`;
            const preview = () => { detail.textContent = text; };
            plot.append(h("button", { type: "button", class: book.complexity_understated ? "dot hollow" : "dot",
                title: text, "aria-label": text, onfocus: preview, onmouseenter: preview, onclick: () => openBook(book),
                style: `left:${percent(book.complexity / (highest || 1))};bottom:${percent(book.views_lifetime / (mostViews || 1))}` }));
        }
        const ranked = [...scored].sort((a, b) => b.complexity - a.complexity).slice(0, 5);
        return h("div", {}, h("div", { class: "chart-pair" },
            h("details", { class: "ranking", open: window.matchMedia("(min-width: 581px)").matches },
                h("summary", { class: "tag" }, "Highest complexity · filtered"), h("div", { class: "chart-list" },
                ranked.map(b => h("button", { type: "button", class: "chart-row", onclick: () => openBook(b) },
                    ...bar(b.name, b.complexity, highest))))),
            h("div", {}, caption(`${number(mostViews)} lifetime views ↑`), plot,
                h("div", { class: "axis" }, "0", h("span", {}, `Complexity → ${highest}`)), detail)),
            caption(`${scored.length} of ${shown.length} scored · hollow points may understate effort. Scores are not time estimates.`),
            h("details", {}, h("summary", {}, "How scores are calculated"),
                Object.entries(plan.weights).map(([field, weight]) => `${weight} × ${field.replaceAll("_", " ")}`).join(" + ")));
    }

    function lineage() {
        const byId = new Map(books.map(book => [book.luid, book]));
        const linked = plan.datasources.filter(s => s.consumers.length).sort((a, b) => b.consumers.length - a.consumers.length);
        const other = plan.datasources.filter(s => !s.consumers.length);
        const edges = linked.reduce((sum, s) => sum + s.consumers.length, 0);
        const ambiguous = plan.ambiguous_references;
        const workbook = id => {
            const book = byId.get(id);
            return book ? h("span", { class: "consumer" }, book.name, h("small", {}, book.project || "Project unknown")) :
                h("span", {}, "Workbook outside observed inventory");
        };
        return h("div", {}, note("Published source → workbook · whole estate"),
            title(`${count(edges, "confirmed link")} · ${plan.unresolved} unresolved`),
            linked.length ? caption("Select a published source to filter the workbook list.") : null,
            h("div", { class: "flow" }, linked.map(s =>
                h("div", { class: "branch" },
                    h("button", { type: "button", class: "provider", value: s.luid, title: s.luid,
                        "aria-pressed": String(state.source === s.luid), onclick: () => focusSource(s.luid) },
                        s.name, h("small", {}, `${count(s.consumers.length, "workbook")}${s.platform ? " · platform" : ""}`)),
                    h("div", { class: "consumers" }, s.consumers.map(workbook))))),
            ambiguous.length ? h("details", { class: "ambiguous", open: true },
                h("summary", {}, `Needs review · ${count(ambiguous.length, "ambiguous reference")}`),
                caption("Expand a reference to compare possible projects. No candidate has been selected."),
                h("div", { class: "flow" }, ambiguous.map(ref =>
                    h("details", {}, h("summary", {}, h("span", {}, ref.name || "Unnamed source"), " → ",
                        byId.get(ref.workbook)?.name ?? "Workbook outside inventory", ` · ${count(ref.candidates.length, "candidate")}`),
                        h("div", {class: "muted"}, `Workbook ID: ${ref.workbook}`),
                        ref.candidates.map(candidate => h("div", { class: "candidate" }, candidate.project || "Project unknown",
                            h("code", {}, candidate.luid))))))) : null,
            other.length ? h("details", {}, h("summary", {}, `Sources without confirmed links (${other.length})`),
                h("div", { class: "flow" }, other.map(s => h("div", {}, `${s.name}${s.platform ? " · platform" : ""} · ${s.luid}`)))) : null,
            caption(`${count(plan.embedded, "embedded record")} · partial lineage. No upstream tables inferred. Missing links do not prove disuse.`));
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
                    rows.map(row => h("li", {}, row))) : caption("None recorded")))),
            caption("These are observations, not Power BI permission mappings. Review access with the owner."));
    }

    const views = { Usage: usage, Complexity: complexity, Lineage: lineage, Activity: activity, Access: access };
    const body = h("div", { class: "analysis-body" });
    const nav = h("div", { class: "analysis-nav", role: "group", "aria-label": "Assessment analysis" });
    let selection = books;
    function show(name) {
        state.view = name;
        for (const button of nav.children) button.setAttribute("aria-pressed", String(button.textContent === name));
        body.replaceChildren(views[name](selection));
    }
    for (const name of Object.keys(views)) nav.append(h("button", { type: "button", onclick: () => show(name) }, name));
    return {
        element: h("section", { class: "analysis" }, nav, body),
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
