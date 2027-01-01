import assert from "node:assert/strict";
import {Server} from "node:http";
import test from "node:test";
import {sessionUsage, watchActivity} from "../activity.mjs";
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

test("session pricing uses the aggregate once; private invocation labels never reach the view", () => {
    const metrics = {
        aiCreditsStatus: "complete", totalNanoAiu: 123456789000, sessionStartTime: "2026-01-01T09:00:00Z",
        agentMetrics: {
            main: {totalNanoAiu: 23456789000},
            "private-call-1": {agentName: "pbi-report-builder", agentDisplayName: "private prompt", totalNanoAiu: 40e9},
            "private-call-2": {agentName: "pbi-report-builder", totalNanoAiu: 50e9},
            unknown: {agentName: "private agent", totalNanoAiu: 10e9},
        },
    };
    const view = sessionUsage(metrics);
    assert.equal(view.started, Date.parse(metrics.sessionStartTime));
    assert.equal(view.credits, 123.456789);
    assert.equal(view.estimate.eur.toFixed(2), "1.17");
    assert.deepEqual(view.breakdown, [
        {role: "Report builder", credits: 90}, {role: "Main chat", credits: 23.456789},
        {role: "Other agents", credits: 10},
    ]);
    assert.doesNotMatch(JSON.stringify(view), /private/);
    metrics.agentMetrics.main.modelMetrics = {private: {aiCreditsStatus: "partial"}};
    assert.deepEqual(sessionUsage(metrics).breakdown, []);
    delete metrics.agentMetrics.main.modelMetrics;
    metrics.agentMetrics.main.totalNanoAiu--;
    assert.deepEqual(sessionUsage(metrics).breakdown, []);
    assert.equal(sessionUsage(metrics).credits, view.credits);
});

test("unknown charges are not free, partial totals are not priced, explicit zero is valid", () => {
    for (const totalNanoAiu of [null, undefined, -1, Infinity, 0.5, Number.MAX_SAFE_INTEGER + 1]) {
        assert.equal(sessionUsage({aiCreditsStatus: "complete", totalNanoAiu}).status, "unavailable");
    }
    for (const aiCreditsStatus of ["unavailable", undefined, "unknown"]) {
        assert.deepEqual(sessionUsage({aiCreditsStatus, totalNanoAiu: 0}), {status: "unavailable", started: null});
    }
    assert.deepEqual(sessionUsage({aiCreditsStatus: "partial", totalNanoAiu: 2e9}),
        {started: null, status: "partial", credits: 2, breakdown: []});
    assert.equal(sessionUsage({aiCreditsStatus: "complete", totalNanoAiu: 0}).estimate.eur, 0);
});

test("late open includes prior usage, polling replaces totals, and a slow RPC never stalls agents", async t => {
    t.mock.timers.enable({apis: ["setTimeout"]});
    const session = source();
    let reads = 0, resolve, notifications = 0;
    session.rpc = {usage: {getMetrics() {
        reads++;
        return new Promise(done => { resolve = done; });
    }}};
    const tracker = watchActivity(session, () => notifications++);
    resolve({aiCreditsStatus: "complete", totalNanoAiu: 12e9});
    await Promise.resolve();
    assert.equal(tracker.snapshot().usage.credits, 12);
    t.mock.timers.tick(10000);
    resolve({aiCreditsStatus: "complete", totalNanoAiu: 15e9});
    await Promise.resolve();
    assert.equal(tracker.snapshot().usage.credits, 15);
    t.mock.timers.tick(10000);
    t.mock.timers.tick(30000);
    assert.equal(reads, 3);
    assert.equal(tracker.snapshot().usage.status, "unavailable");
    session.emit("subagent.started", 1, {agentName: "pbi-report-builder"});
    assert.equal(tracker.snapshot().current.length, 1);
    tracker.close();
    const before = notifications;
    resolve({aiCreditsStatus: "complete", totalNanoAiu: 17e9});
    await Promise.resolve();
    t.mock.timers.tick(30000);
    assert.equal(reads, 3);
    assert.equal(notifications, before);
});

test("a failed usage refresh clears the estimate, recovers, and stops polling on close", async t => {
    t.mock.timers.enable({apis: ["setTimeout"]});
    const session = source();
    let calls = 0;
    session.rpc = {usage: {async getMetrics() {
        if (++calls === 2) throw new Error("private host details");
        return {aiCreditsStatus: "complete", totalNanoAiu: 2e9};
    }}};
    const tracker = watchActivity(session, () => {});
    await Promise.resolve();
    assert.equal(tracker.snapshot().usage.credits, 2);
    t.mock.timers.tick(10000);
    await Promise.resolve();
    assert.deepEqual(tracker.snapshot().usage, {status: "unavailable"});
    t.mock.timers.tick(10000);
    await Promise.resolve();
    assert.equal(tracker.snapshot().usage.credits, 2);
    tracker.close();
    t.mock.timers.tick(10000);
    assert.equal(calls, 3);
});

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
