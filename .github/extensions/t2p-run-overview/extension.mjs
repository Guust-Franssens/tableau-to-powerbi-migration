// Wiring only: declarations live in extension.json; the panel server is in server.mjs.
import { createCanvas, joinSession } from "@microsoft/copilot-sdk/extension";
import manifest from "./extension.json" with { type: "json" };
import { createPanel } from "./server.mjs";

const panels = new Map(); // instanceId -> panel

const actionHandlers = {
    // Agent-facing: returns state and counts only, never run contents.
    refresh: async (ctx) => {
        const panel = panels.get(ctx.instanceId);
        if (!panel?.state.run) return { state: "no-run-selected" };
        await panel.refresh();
        const snap = panel.state.snapshot;
        return { state: snap?.state ?? "pending", mode: snap?.mode, exitCode: snap?.exitCode, counts: snap?.inventoryScope === "unestablished" ? null : (snap?.counts ?? null), inventoryScope: snap?.inventoryScope ?? null, observedAt: snap?.observedAt };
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
                        panel = await createPanel({ run: ctx.input?.run ?? null, workspacePath: ctx.session?.workspacePath });
                        panels.set(ctx.instanceId, panel);
                    } else if (ctx.input?.run && ctx.input.run !== panel.state.run) {
                        await panel.select(ctx.input.run);
                    }
                    return { title: declaration.displayName, url: panel.url };
                },
                onClose: async (ctx) => {
                    const panel = panels.get(ctx.instanceId);
                    panels.delete(ctx.instanceId);
                    await panel?.close();
                },
            }),
        ],
    },
});
