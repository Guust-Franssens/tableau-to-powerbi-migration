// Server only. The browser cannot choose the executable, configuration, output path or arguments.
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { childEnv, runPathProblem } from "./status.mjs";

const adapter = fileURLToPath(new URL("./assess_site.py", import.meta.url));
const worker = join(dirname(adapter), "atlas_worker.py");
const root = resolve(dirname(adapter), "../../..");
export const configurationFile = join(root, ".env");
const stages = ["preflight", "survey", "assessment", "admin_insights"];
const errors = ["unsafe", "configuration", "missing", "target", "changed", "locked", "invalid", "vault"];

// Display hints only. Never forward the rest of a line: the survey includes workbook names.
export function activityFromLine(line, stage) {
    if (stage === "survey") {
        if (line === "[SURVEY] listing workbooks...") return {activity: "listingBooks"};
        if (line === "[SURVEY] listing published datasources...") return {activity: "listingSources"};
        const match = /^\[SURVEY\] \[(\d{1,9})\/(\d{1,9})\] /.exec(line);
        if (match && +match[1] > 0 && +match[1] <= +match[2]) {
            // The engine announces the next request, not a successful response.
            return {activity: "connections", current: +match[1], total: +match[2]};
        }
    }
    if (stage !== "assessment") return null;
    const step = /^\[ATLAS\] (workbooks|views|datasources|projects|groups|flows|subscriptions|alerts|custom_views|structure|writing|retry)$/.exec(line);
    if (step) return {activity: step[1]};
    const count = /^\[ATLAS\] (workbooks|views|datasources|projects) (\d{1,9})$/.exec(line);
    if (count) return {inventory: count[1], count: +count[2]};
    const batch = /^\[ATLAS\] (members|projectAccess|workbookAccess) (\d{1,9})\/(\d{1,9})$/.exec(line);
    if (batch && +batch[3] > 0 && +batch[2] <= +batch[3])
        return {activity: batch[1], current: +batch[2], total: +batch[3]};
    return null;
}

export function runAssessment(sessionId, revision, progress) {
    return invoke(revision ? ["assess", sessionId] : ["preview"], revision || "", progress);
}

export function saveConnection(fields, expected) {
    return invoke(["save"], JSON.stringify({fields, expected}));
}

// Only the launch acknowledgement uses the pipe. The worker owns its locks and
// writes subsequent updates to disk, so closing the panel cannot cancel a run.
export function planRequest(request) {
    return new Promise(resolveResult => {
        const detached = request.action === "prepare" || request.action === "fresh";
        const args = detached && process.platform === "win32" ? ["-B", worker, "plan"] : ["-B", join(dirname(adapter), "atlas_plan.py")];
        const child = spawn(process.platform === "win32" ? "python" : "python3", args, {
            cwd: root, env: childEnv(), windowsHide: true, detached,
            stdio: ["pipe", "pipe", "ignore"],
        });
        const fail = () => resolveResult({error: "unavailable"});
        child.once("error", fail);
        child.stdin.once("error", fail);
        const output = createInterface({input: child.stdout});
        output.once("line", line => {
            try { resolveResult(JSON.parse(line)); }
            catch { fail(); }
        });
        output.once("close", fail);
        child.stdin.end(JSON.stringify(request));
        child.unref();
    });
}

function invoke(command, input, progress) {
    const args = ["-B", process.platform === "win32" && command[0] === "assess" ? worker : adapter, ...command];
    return new Promise(resolveResult => {
        const env = childEnv();
        if (progress) env.T2P_ATLAS_PROGRESS = "1";
        const child = spawn(process.platform === "win32" ? "python" : "python3", args, {
            cwd: root, env, windowsHide: true, stdio: ["pipe", "pipe", progress ? "pipe" : "ignore"],
        });
        const failed = () => resolveResult({error: "unavailable"});
        child.once("error", failed);
        let preview, error, run;
        let currentStage = "preflight";
        if (progress) createInterface({input: child.stderr}).on("line", line => {
            const activity = activityFromLine(line, currentStage);
            if (activity) progress(activity);
        });
        const output = createInterface({input: child.stdout});
        output.on("line", line => {
            let event;
            try { event = JSON.parse(line); }
            catch { error = "unavailable"; return; }
            if (command[0] === "preview" && event?.error === "target" && /^[a-f0-9]{64}$/.test(event.replacement))
                preview = {error: "target", replacement: event.replacement};
            else if (errors.includes(event?.error)) error = event.error;
            else if (["preview", "save"].includes(command[0]) && /^https:\/\/[\w.-]+(:\d+)?$/.test(event?.server) &&
                typeof event.site === "string" && /^[a-f0-9]{64}$/.test(event.revision))
                preview = {server: event.server, site: event.site, siteKey: event.siteKey, revision: event.revision, saved: event.saved === true};
            else if (progress && !run && !runPathProblem(event?.run) && dirname(event.run) === join(root, "_runs")) {
                run = event.run;
                progress({run});
            } else if (progress && stages.includes(event?.stage) && ["ok", "cannot_establish", "failed", "interrupted", "launch_failed"].includes(event.state)) {
                currentStage = stages[stages.indexOf(event.stage) + 1];
                progress({stage: event.stage, state: event.state});
            } else error = "unavailable";
        });
        child.once("close", code => {
            if (error) resolveResult({error});
            else if (!progress && code === 0 && preview) resolveResult(preview);
            else if (progress && run) resolveResult({run, partial: code !== 0});
            else failed();
        });
        child.stdin.on("error", failed);
        child.stdin.end(input);
    });
}
