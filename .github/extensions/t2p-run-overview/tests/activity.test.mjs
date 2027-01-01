import assert from "node:assert/strict";
import {Server} from "node:http";
import test from "node:test";
import {watchActivity} from "../activity.mjs";
import {createPanel} from "../server.mjs";

function source() {
    const listeners = new Set();
    return {
        listeners,
        on(callback) {
            listeners.add(callback);
            return () => listeners.delete(callback);
        },
        emit(type, id, data = {}) {
            const event = {type, agentId: id == null ? undefined : `private-${id}`, data: {toolCallId: `private-call-${id}`,
                agentDescription: "private description", agentDisplayName: "private name", ...data}};
            for (const listener of listeners) listener(event);
        },
    };
}

test("nested handoffs restore the coordinator and do not treat return as validation", t => {
    const session = source();
    const tracker = watchActivity(session, () => {});
    t.after(() => tracker.close());
    session.emit("subagent.started", 1, {agentName: "tableau-migrator"});
    session.emit("subagent.started", 2, {agentName: "pbi-report-builder"});
    session.emit("abort", null);
    session.emit("subagent.started", 3, {agentName: "private helper"});
    session.emit("tool.execution_start", 2, {toolName: "view", arguments: {path: "private path"}});
    const {current} = tracker.snapshot();
    assert.deepEqual(current.map(row => row.role), ["Report builder", "Migration coordinator"]);
    assert.equal(current[0].signal, "Inspecting files or images");
    assert.equal(current[1].signal, "Started");
    assert.doesNotMatch(JSON.stringify(current), /private/);
    session.emit("subagent.completed", 2);
    session.emit("subagent.completed", 2);
    assert.equal(tracker.snapshot().current[0].role, "Migration coordinator");
    session.emit("subagent.started", 4, {agentName: "pbi-migration-validator"});
    session.emit("subagent.failed", 4, {error: "private error"});
    session.emit("subagent.started", 5, {agentName: "pbi-semantic-builder"});
    session.emit("subagent.completed", 5, {cancelled: true});
    assert.deepEqual(tracker.snapshot().recent.map(row => row.outcome), ["Interrupted", "Failed", "Returned"]);
    session.emit("abort", 1);
    assert.equal(tracker.snapshot().current.length, 0);
    assert.doesNotMatch(JSON.stringify(tracker.snapshot()), /private/);
});

test("activity streams only to the keyed panel, never discovers runs or accepts workspace operations", async t => {
    const session = source();
    const unexpected = () => assert.fail("activity should not access any run");
    const panel = await createPanel({activitySession: session, discover: unexpected, readRun: unexpected});
    t.after(() => panel.close());
    const {origin} = new URL(panel.url);
    const headers = {"x-panel-key": panel.key};
    assert.equal((await fetch(`${origin}/api/state`)).status, 401);
    assert.equal((await fetch(`${origin}/api/updates`)).status, 401);
    assert.equal((await fetch(`${origin}/api/select`, {method: "POST", headers})).status, 404);
    assert.equal((await fetch(`${origin}/api/token-guide`, {headers})).status, 404);
    const stream = (await fetch(`${origin}/api/updates`, {headers})).body.pipeThrough(new TextDecoderStream()).getReader();
    assert.equal((await stream.read()).value, "0\n");
    session.emit("subagent.started", 1, {agentName: "pbi-semantic-builder"});
    assert.equal((await stream.read()).value, "1\n");
    const snapshot = await (await fetch(`${origin}/api/state`, {headers})).json();
    assert.equal(snapshot.current[0].role, "Model builder");
    assert.doesNotMatch(JSON.stringify(snapshot), /private|library|setup/);
    await stream.cancel();
});

test("a refused loopback bind rejects the open and releases the session listener", async t => {
    const session = source();
    t.mock.method(Server.prototype, "listen", function () {
        queueMicrotask(() => this.emit("error", new Error("bind refused")));
        return this;
    });
    await assert.rejects(createPanel({activitySession: session}), /bind refused/);
    assert.equal(session.listeners.size, 0);
});

test("closing the view unsubscribes and a fresh view cannot inherit stale activity", async () => {
    const session = source();
    const panel = await createPanel({activitySession: session});
    session.emit("subagent.started", 1, {agentName: "pbi-report-builder"});
    session.emit("tool.execution_start", 1, {toolName: "private tool"});
    await panel.close();
    assert.equal(session.listeners.size, 0);
    const next = await createPanel({activitySession: session});
    try {
        assert.deepEqual(next.activity.snapshot().current, []);
        session.emit("subagent.completed", 1);
        assert.deepEqual(next.activity.snapshot().recent, []);
    } finally {
        await next.close();
    }
});

test("repeat calls by the same role are independent and only six recent handoffs are kept", t => {
    const session = source();
    const tracker = watchActivity(session, () => {});
    t.after(() => tracker.close());
    for (let id = 1; id <= 8; id++) session.emit("subagent.started", id, {agentName: "pbi-report-builder"});
    for (let id = 2; id <= 8; id++) session.emit("subagent.completed", id);
    assert.equal(tracker.snapshot().current.length, 1);
    assert.equal(tracker.snapshot().recent.length, 6);
    session.emit("session.shutdown", null);
    assert.equal(tracker.snapshot().current.length, 0);
    assert.equal(tracker.snapshot().recent[0].outcome, "Interrupted");
});
