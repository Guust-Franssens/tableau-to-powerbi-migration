import { assessmentGuide, investigations, scatterLayout, scoreBreakdown, workbookUpdates } from "./workspace.mjs";
import { dependencyExplorer, lineageModel, planningLinks, projectDependencies } from "./lineage.mjs";
import { accessPanel } from "./access.mjs";

// One chart at a time. Estate-wide evidence stays distinct from the filtered workbook list.
export function analysisPanel(h, env, state, { estate: plan, planning, scope, focusSource, openBook, bookName, sourceName, projectOf, resetFilters, cuts, coverage, percent, scoreMark, review, index, explorer, inventory, migration, planPath }) {
    const books = planning.workbooks;
    const incomplete = env.assessment.assessment_reason === "lineage_incomplete";
    const model = lineageModel(plan, index, review);
    const referenceRows = new Map();
    const number = n => n.toLocaleString();
    const count = (n, noun) => `${number(n)} ${noun}${n === 1 ? "" : "s"}`;
    const caption = text => h("p", { class: "muted" }, text);
    const title = text => h("h2", {}, text);
    const icon = kind => document.getElementById(`${kind}-icon`).content.cloneNode(true);
    const action = (text, onclick) => h("button", {type: "button", class: "guide-link", onclick}, text);
    const inspectBook = book => {
        show("Usage");
        openBook(book);
    };
    const bookLabel = book => h("span", {class: "insight-label", title: bookName(book) === book.name ? `${book.name} · ${projectOf(book)}` : bookName(book)},
        h("strong", {}, book.name), h("small", {}, book.contentType !== "Business" ? `${book.contentType} · ` : "", projectOf(book)));
    function switcher(heading, options, help = null) {
        const modes = h("div", {class: "permission-modes", role: "group", "aria-label": heading});
        function select(i) {
            options.forEach(([, panel], n) => {
                panel.hidden = n !== i;
                modes.children[n].setAttribute("aria-pressed", String(n === i));
            });
        }
        for (const [i, [text]] of options.entries()) modes.append(h("button", {type: "button", onclick: () => select(i)}, text));
        select(0);
        const label = help ? h("div", {class: "insight-title"}, title(heading),
            h("button", {type: "button", class: "insight-help", "aria-label": `About ${heading.toLowerCase()}`,
                popoverTargetElement: help}, h("sup", {}, "?")), help) : title(heading);
        return {header: h("div", {class: "insight-header"}, label, options.length > 1 ? modes : null), select};
    }
    function assessment() {
        const {books: total, concentration, recorded, pending} = assessmentGuide(planning,
            env.assessment.assessment === "degraded_primary", model.pending);
        const go = (name, text, cls = "guide-link") => h("button", {type: "button", class: cls, onclick: () => {
            show(name);
            if (name === "Lineage") showReview?.();
            nav.querySelector(`[value="${name}"]`).focus();
            nav.scrollIntoView({block: "nearest"});
        }}, text, h("span", {"aria-hidden": "true"}, " →"));
        const hasProjects = index.root.children.length > 0;
        const picture = (label, value, ratio) => h("div", {class: "guide-measure"},
            h("div", {}, label, h("strong", {}, value)),
            h("div", {class: "guide-track", "aria-hidden": "true"}, h("span", {style: `width:${ratio * 100}%`})));
        const needsReview = pending || recorded || incomplete;
        const summary = h("div", {class: "guide-start"},
            h("h2", {}, total ? hasProjects ? "Start with a familiar project" : "Choose a first workbook" : "No workbooks in this scope"),
            h("p", {}, planning === plan ? `This assessment found ${count(total, "workbook")}, ${count(plan.datasources.length, "data source")} and ${count(plan.projects, "project")}.` :
                `Your planning scope includes ${count(total, "workbook")} and ${count(planning.datasources.length, "data source")}. Explore all ${count(plan.projects, "project")} in Projects.`),
            h("p", {}, total ? "For a first migration, pick a workbook whose results you can check against Tableau." :
                "Check the site and assessment scope before choosing what to migrate."),
            hasProjects ? go("Projects", "Explore projects", "guide-primary") :
                total ? go("Usage", "Explore workbooks", "guide-primary") : null,
            h("small", {}, migration ? "Add workbooks to your migration plan. Nothing downloads until you select Prepare." :
                "Exploring won’t change anything. When you’re ready, ask Copilot to migrate your chosen workbook."));
        const usageStory = concentration ? h("div", {class: "guide-story"},
            h("h3", {}, "What gets viewed most?"),
            picture("Most-viewed workbooks", `${concentration.rank} of ${total}`, concentration.fraction),
            picture("Their share of lifetime views", percent(concentration.share), concentration.share),
            go("Usage", "Explore usage")) :
            h("div", {class: "guide-story"}, h("h3", {}, "Usage is unclear"),
                h("p", {}, "There isn’t enough reliable viewing history to recommend workbooks by popularity. Ask project owners which reports matter most."),
                go("Usage", "See available usage"));
        return h("div", {class: "assessment-guide"},
            h("div", {class: "guide-overview"}, summary, total ? usageStory : null),
            needsReview ? h("div", {class: "guide-review"},
                h("div", {}, h("strong", {}, pending ? `${count(pending, "data source link")} ${pending === 1 ? "needs" : "need"} review` : "Check the data source links"),
                    h("p", {}, recorded ? `Workbook inspection found ${recorded} ${recorded === 1 ? "possible match" : "possible matches"}. Confirm ${recorded === 1 ? "it" : "them"} before migrating.` :
                        "Check which published data sources the workbooks use before deciding what to migrate first.")),
                go("Lineage", "Review links")) : null);
    }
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
                h("p", {}, `Across ${count(books.length, "workbook")} in this scope`),
                h("div", { class: "cutoffs", role: "group", "aria-label": "Filter by cumulative lifetime views" },
                    h("div", { class: "cut-head" }, h("span", {}, "Target"), h("span", {}, "Workbooks"), h("span", {}, "View share")),
                    coverage)),
            h("figure", { class: "coverage" },
                h("div", {class: "curve-plot"}, curve, annotations),
                h("figcaption", {}, "Cumulative share by workbook rank")));
    }

    function scatter(measured, pick) {
        const instruction = "Select a point to inspect its score. Numbers group nearby workbooks.";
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
                    if (!group) return pick(book);
                    choices.replaceChildren(...members.map(b => h("button", {type: "button", onclick: () => pick(b)},
                        describe(b), scoreMark(b))));
                    choices.firstElementChild.focus();
                };
                plot.append(h("button", { type: "button", class: group ? "dot cluster" : "dot",
                    title: text, "aria-label": !group && book.complexity_understated ? `${text}, possibly understated` : text,
                    onfocus: preview, onmouseenter: preview, onclick: choose,
                    style: `left:${percent(x)};bottom:${percent(y)}` }, group ? number(members.length) : null));
            }
        }
        state.observer = new ResizeObserver(([entry]) => {
            if (entry.contentRect.width) draw(entry.contentRect);
        });
        state.observer.observe(plot);
        return h("div", {class: "score-plot"}, caption(`Lifetime views · logarithmic scale · ${count(measured.length, "workbook")} with both measurements`),
            plot, axis, detail, choices);
    }

    function complexity(shown) {
        const ranked = [...shown].sort((a, b) => (b.complexity ?? -1) - (a.complexity ?? -1));
        const scored = ranked.filter(b => b.complexity != null);
        const search = h("input", {type: "search", placeholder: "Find a workbook or project", "aria-label": "Find a workbook or project", oninput: draw});
        const scope = h("select", {"aria-label": "Filter scores", onchange: draw},
            h("option", {value: ""}, `All scores (${ranked.length})`),
            h("option", {value: "high"}, `Score 40+ (${scored.filter(b => b.complexity >= 40).length})`),
            h("option", {value: "partial"}, `Possibly understated (${ranked.filter(b => b.complexity_understated).length})`),
            h("option", {value: "missing"}, `Not scored (${ranked.length - scored.length})`));
        const list = h("div", {class: "score-list"});
        const addMatches = h("div");
        const detail = h("div", {class: "score-detail"});
        const split = h("div", {class: "score-split"}, list, detail);
        const compare = h("div");
        const help = h("div", {class: "score-guide", popover: "auto"},
            h("strong", {}, "How to read the scores"),
            h("p", {}, "Scores describe workbook structure, not how long migration will take."),
            h("p", {}, "An asterisk (*) means the score may be too low. Calculations in published data sources aren’t counted."),
            caption(`${scored.length} of ${count(shown.length, "workbook")} scored.`));
        const mode = switcher("Workbook complexity", [["Score breakdown", split], ["Usage vs. score", compare]], help);
        const factors = {sheets: "Sheets", dashboards: "Dashboards", calcs: "Calculated fields", lods: "Level of detail (LOD)", table_calcs: "Table calculations"};
        const buttons = new Map();
        function pick(book) {
            for (const [b, button] of buttons) button.setAttribute("aria-pressed", String(b === book));
            const parts = scoreBreakdown(book, plan.weights);
            const score = book.complexity;
            detail.replaceChildren(
                h("div", {class: "score-heading"}, h("div", {}, h("h3", {}, book.name), caption(projectOf(book))),
                    h("strong", {}, score == null ? "Not scored" : number(score), scoreMark(book))),
                ...(parts ? [
                    h("div", {class: "factor-head"}, "Score drivers", h("span", {}, "Count × weight"), h("span", {}, "Points")),
                    ...parts.map(p => h("div", {class: "factor"},
                        h("span", {}, factors[p.field] ?? p.field,
                            h("span", {class: "track", "aria-hidden": "true"}, h("span", {style: `width:${percent(p.points / (score || 1))}`}))),
                        h("span", {}, `${number(p.count)} × ${number(p.weight)}`), h("strong", {}, number(p.points)))),
                    caption("LOD and table calculations add extra points on top of the calculated field count."),
                ] : [caption(score == null ? "The workbook structure was not measured. An unknown score is not zero." :
                    "The recorded inputs don’t explain the full score, so a breakdown isn’t available.")]),
                h("div", {class: "score-actions"}, migration?.addButton([book], "Add to plan", true),
                    action("View in Usage →", () => inspectBook(book))));
        }
        function draw() {
            const q = search.value.trim().toLowerCase();
            const matches = ranked.filter(b => (!q || `${b.name} ${projectOf(b)}`.toLowerCase().includes(q)) &&
                (!scope.value || (scope.value === "high" ? b.complexity >= 40 :
                    scope.value === "partial" ? b.complexity_understated : b.complexity == null)));
            buttons.clear();
            if (migration) addMatches.replaceChildren(migration.addButton(matches, "Add filtered"));
            for (const b of matches) buttons.set(b, h("button", {type: "button", onclick: () => pick(b)},
                icon("workbook"), bookLabel(b), h("b", {}, b.complexity == null ? "—" : number(b.complexity), scoreMark(b))));
            list.replaceChildren(...buttons.values());
            list.scrollTop = 0;
            if (matches.length) pick(matches[0]);
            else detail.replaceChildren(caption("No workbooks match these filters."));
            const points = matches.filter(b => b.complexity != null && b.views_lifetime != null);
            state.observer?.disconnect();
            compare.replaceChildren(points.length ? scatter(points, book => {
                mode.select(0);
                pick(book);
                buttons.get(book).focus();
            }) : caption("No workbooks with both a score and lifetime views in this selection."));
        }
        draw();
        return h("section", {class: "insight complexity"}, mode.header,
            h("div", {class: "insight-tools"}, search, scope, migration ? addMatches : null,
                shown.length !== books.length ? action("Clear Usage filters", resetFilters) : null),
            split, compare);
    }

    let showReview;
    function lineage() {
        const byId = new Map(plan.workbooks.map(book => [book.luid, book]));
        const sourceProjects = new Map(plan.datasources.map(s => [s.luid, projectOf(s, null)]));
        const ambiguous = plan.ambiguous_references;
        const groups = investigations(ambiguous);
        const observations = new Map(ambiguous.map((ref, i) => [ref, review?.rows?.[i]]));
        function consumer(ref) {
            const book = byId.get(ref.workbook);
            const result = observations.get(ref);
            const matched = ref.candidates.find(c => c.luid === result?.provider);
            const message = matched ? `Recorded match: ${sourceProjects.get(matched.luid) || matched.project || matched.luid}` :
                result?.state === "timestamp" ? "Check data source revision: catalogue and detail timestamps differ." :
                result?.state === "route" ? "Check data source URL: unsupported repository parameters." : null;
            const row = h("div", {class: "review-book", tabIndex: -1},
                book ? h("button", {type: "button", onclick: () => inspectBook(book)}, bookName(book)) : "Workbook outside inventory",
                book && bookName(book) === book.name ? h("div", {class: "muted"}, projectOf(book)) : null,
                message ? h("div", {}, message) : null,
                h("details", {}, h("summary", {}, "Identifiers"), `Workbook: ${ref.workbook}`,
                    matched ? h("div", {}, `Recorded data source: ${matched.luid}`) : null));
            referenceRows.set(ref, row);
            return row;
        }
        function investigation(group) {
            const [ref] = group;
            return h("details", {class: "investigation"},
                h("summary", {}, icon("datasource"), h("strong", {}, ref.name || "Unnamed data source"),
                    h("span", {}, count(group.length, "reference")), h("span", {}, count(ref.candidates.length, "candidate"))),
                h("div", {class: "review-split"},
                    h("div", {}, h("h3", {}, "Referenced by"), group.map(consumer)),
                    h("div", {}, h("h3", {}, "Possible projects"),
                        ref.candidates.length ? ref.candidates.map(candidate => h("details", {class: "candidate"},
                            h("summary", {}, sourceProjects.get(candidate.luid) || candidate.project || "Project unknown"),
                            h("code", {}, candidate.luid))) : caption("No candidates recorded."))));
        }
        const planning = planningLinks(model.links);
        const links = state.includePlatform ? model.links : planning;
        const actions = {projectOf, bookName, sourceName, openBook: inspectBook, openReview, focusSource, icon, migration};
        const trace = dependencyExplorer(h, plan, model.links, links, actions);
        const projects = projectDependencies(h, links, plan.unresolved, {...actions, trace: (asset, isBook) => {
            mode.select(0);
            trace.select(asset, isBook);
            trace.element.scrollIntoView({block: "nearest"});
        }});
        const hiddenCount = model.links.length - planning.length;
        const toggle = hiddenCount ? h("label", {class: "internal-links", title: "Links between Tableau defaults in the same project"},
            h("input", {type: "checkbox", checked: !!state.includePlatform, onchange: event => {
                const next = event.target.checked ? model.links : planning;
                trace.setLinks(next);
                projects.setLinks(next);
            }}), `Include Tableau-only links (${hiddenCount})`) : null;
        const reviewPanel = h("div", {class: "ambiguous"},
            caption("Check these references before choosing a migration order. A matching name alone doesn’t confirm a link."),
            review?.rows ? caption(`Recorded ${review.date.slice(0, 10)}: ${review.rows.filter(r => r.provider).length} possible matches. These do not change surveyed links.`) :
                review?.warning ? caption(review.warning) : null,
            model.unplaced ? caption(`${model.unplaced} references have no recorded endpoints.`) : null, groups.map(investigation));
        const options = [["Explorer", trace.element], ["Project dependencies", projects.element]];
        const reviewIndex = options.length;
        if (ambiguous.length || model.unplaced) options.push([`Review links (${plan.unresolved})`, reviewPanel]);
        const mode = switcher("Data source lineage", options);
        showReview = ambiguous.length || model.unplaced ? () => mode.select(reviewIndex) : null;
        return h("section", {class: "insight lineage"}, mode.header,
            incomplete && !showReview ? caption("The survey was incomplete. Migration order is unknown.") : null,
            h("div", {class: "flow-status"}, caption("Select a linked item to trace it in the other direction."), toggle),
            options.map(([, panel]) => panel),
            h("details", {class: "insight-note"}, h("summary", {}, "What the survey covers"),
                caption(`${count(plan.embedded, "embedded record")}. Only confirmed links count toward impact. Shared data sources serve multiple workbook projects. Cross-project links count distinct data source and workbook pairs in different projects. Recorded matches still need review. Upstream tables are not inferred.`)));
    }

    function activity() {
        const entries = workbookUpdates(plan);
        const months = new Map();
        const dateLabel = (value, options) => new Date(value).toLocaleDateString("en-GB", {...options, timeZone: "UTC"});
        for (const {month} of entries) months.set(month, (months.get(month) ?? 0) + 1);
        const search = h("input", {type: "search", placeholder: "Find a workbook or project", "aria-label": "Find a workbook or project", oninput: draw});
        const period = h("select", {"aria-label": "Last updated month", onchange: draw},
            h("option", {value: "all"}, "All dates"),
            [...months].map(([month, n]) => h("option", {value: month},
                `${month ? dateLabel(`${month}-01`, {month: "long", year: "numeric"}) : "Unknown date"} (${number(n)})`)));
        const rows = h("div", {class: "update-list"});
        const status = h("span", {class: "muted", role: "status"});
        function draw() {
            const q = search.value.trim().toLowerCase();
            const matches = entries.filter(({book, month}) => (period.value === "all" || period.value === month) &&
                (!q || `${book.name} ${projectOf(book)}`.toLowerCase().includes(q)));
            status.textContent = `${matches.length} of ${count(entries.length, "workbook")}`;
            rows.replaceChildren(...matches.map(({book, date}) => h("button", {type: "button", onclick: () => inspectBook(book),
                title: `View ${bookName(book)} in Usage`}, icon("workbook"), bookLabel(book),
                h("span", {title: date ?? ""}, date ? dateLabel(date, {dateStyle: "medium"}) : "Unknown"),
                h("span", {"aria-hidden": "true"}, "›"))));
            if (!matches.length) rows.append(caption("No workbooks match this search and month."));
            rows.scrollTop = 0;
        }
        const updates = h("div", {class: "workbook-updates"});
        const options = [];
        if (plan.events != null) {
            const history = h("div", {class: "event-history"},
                caption(`Tableau Admin Insights · ${count(plan.events, "event")} · ${number(plan.unmapped)} unmapped`),
                plan.events_by_day.length ? h("div", {class: "chart-pair"},
                    h("div", {}, h("h3", {}, "Event types"), bars([...plan.events_by_type].sort((a, b) => b[1] - a[1]))),
                    h("div", {}, h("h3", {}, "Recorded days"), bars([...plan.events_by_day].reverse()))) :
                    caption("Admin Insights returned no events for this snapshot."),
                caption("Events are not unique users or lifetime views. Only recorded days are shown."));
            options.push(["Event history", history]);
        }
        if (entries.some(row => row.date)) {
            updates.prepend(caption("Last modified in Tableau, not last viewed."));
            draw();
            updates.append(h("div", {class: "insight-tools"}, search, period, status),
                h("div", {class: "update-head"}, h("span", {}, "Workbook"), h("span", {}, "Last updated (UTC) ↓")), rows);
        } else {
            updates.prepend(caption("This snapshot has no recorded workbook update dates."));
        }
        if (entries.some(row => row.date) || !options.length) options.push(["Workbook updates", updates]);
        const mode = switcher(options.length > 1 ? "Tableau activity" : options[0][0], options);
        mode.header.append(action("Lifetime views in Usage →", () => {
            show("Usage");
            nav.querySelector('[value="Usage"]').focus();
        }));
        return h("section", {class: "insight activity"}, mode.header, options.map(([, panel]) => panel));
    }

    function openReview(ref) {
        showReview?.();
        const row = referenceRows.get(ref);
        for (let parent = row.parentElement; parent; parent = parent.parentElement) {
            if (parent.tagName === "DETAILS") parent.open = true;
        }
        row.focus();
        row.scrollIntoView({block: "center"});
    }
    let projectsPanel, permissions, linksPanel, activityPanel;
    const views = { Assessment: assessment, Projects: () => projectsPanel ??= explorer(model), Usage: usage,
        Complexity: complexity, Lineage: () => linksPanel ??= lineage(), Activity: () => activityPanel ??= activity(),
        Access: () => (permissions ??= accessPanel(h, plan, index)).element };
    const body = h("div", { class: "analysis-body" });
    const nav = h("div", { class: "analysis-nav", role: "group", "aria-label": "Assessment analysis" });
    let selection = books;
    function show(name) {
        state.observer?.disconnect();
        state.view = name;
        if (scope) scope.hidden = !["Assessment", "Usage", "Complexity"].includes(name);
        inventory.hidden = name !== "Usage";
        for (const button of nav.children) button.setAttribute("aria-pressed", String(button.value === name));
        if (name === "Migration plan") {
            body.replaceChildren(planPath(() => {
                show("Assessment");
                nav.querySelector('[value="Assessment"]').focus();
            }), migration.draw());
        } else body.replaceChildren(views[name](selection));
        if (name !== "Migration plan") migration?.paint();
        if (name === "Access" && permissions.resize) {
            state.observer = new ResizeObserver(permissions.resize);
            state.observer.observe(body);
            state.observer.observe(document.querySelector("header"));
        }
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
            "aria-label": `Incomplete survey · ${model.pending} need review`, title: "References still needing review" },
            model.pending || "!") : null));
    if (migration) {
        migration.tab.onclick = () => show("Migration plan");
        nav.append(migration.tab);
    } else if (state.view === "Migration plan") state.view = "Assessment";
    return {
        element: h("section", { class: "analysis" }, nav, migration?.notice, scope, body, migration?.toast),
        showUsage() {
            show("Usage");
            nav.querySelector('[value="Usage"]').focus({preventScroll: true});
        },
        openReference(ref) {
            show("Lineage");
            openReview(ref);
        },
        update(shown) {
            selection = shown;
            if (!body.childElementCount || state.view === "Complexity") show(state.view);
        },
    };
}
