// Wiring only: declarations live in extension.json; the panel server is in server.mjs.
import { createCanvas, joinSession } from "@microsoft/copilot-sdk/extension";
import manifest from "./extension.json" with { type: "json" };
import { createPanel } from "./server.mjs";
import { discoverRuns } from "./status.mjs";

const panels = new Map(); // instanceId -> panel
const pending = new Map(); // Closed panels must not lose a running scan or replay the launch.

const actionHandlers = {
    // Agent-facing: returns state and counts only, never run contents.
    refresh: async (ctx) => {
        const panel = panels.get(ctx.instanceId);
        if (!panel?.state.run) return { state: "no-run-selected" };
        await panel.refresh();
        const snap = panel.state.snapshot;
        const observations = panel.navigation().review?.rows;
        return { state: snap?.state ?? "pending", mode: snap?.mode, exitCode: snap?.exitCode, counts: snap?.inventoryScope === "unestablished" ? null : (snap?.counts ?? null), inventoryScope: snap?.inventoryScope ?? null, observedAt: snap?.observedAt,
            ...(observations ? {recordedMatches: observations.filter(row => row.provider).length, reviewedReferences: observations.length} : {}) };
    },
};

const [declaration] = manifest.canvases;

await joinSession({
    canvases: {
        definitions: [
            createCanvas({
                ...declaration,
                actions: declaration.actions?.map((action) => ({ ...action, handler: actionHandlers[action.name] })),
                open: async (ctx) => {
                    let panel = panels.get(ctx.instanceId);
                    if (!panel) {
                        const resume = !ctx.input?.run && pending.get(ctx.sessionId);
                        panel = await createPanel({ run: ctx.input?.run ?? null, workspacePath: ctx.session?.workspacePath, sessionId: ctx.sessionId, resume, discover: discoverRuns });
                        if (resume) pending.delete(ctx.sessionId);
                        panels.set(ctx.instanceId, panel);
                    } else if (ctx.input?.run && ctx.input.run !== panel.state.run) {
                        await panel.select(ctx.input.run);
                    }
                    return { title: declaration.displayName, url: panel.url };
                },
                onClose: async (ctx) => {
                    const panel = panels.get(ctx.instanceId);
                    if (panel?.active) pending.set(ctx.sessionId, panel.active);
                    panels.delete(ctx.instanceId);
                    await panel?.close();
                },
            }),
        ],
    },
});
