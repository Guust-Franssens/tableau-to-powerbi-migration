// Python owns run admission and site identity. Only the selected run returns its full workspace envelope.
import { execFile } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const LIBRARY = fileURLToPath(new URL("./atlas_library.py", import.meta.url));
const HISTORY = fileURLToPath(new URL("./atlas_history.py", import.meta.url));
const RUNS = fileURLToPath(new URL("../../../_runs/", import.meta.url));
const ENV_KEYS = ["PATH", "PATHEXT", "SystemRoot", "SYSTEMROOT", "SystemDrive", "ProgramData", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "VIRTUAL_ENV"];
const MAX_STDOUT = 16 * 1024 * 1024;
const TIMEOUT_MS = 60_000;

/** Absolute local path only; run_status re-checks UNC, devices and reparse aliases itself. */
export function runPathProblem(run) {
    if (typeof run !== "string" || run.length === 0 || run.length > 1024) return "Enter an absolute local run folder.";
    if (/[\u0000-\u001f\u007f]/.test(run)) return "The run path contains control characters.";
    if (/^[\\/]{2}/.test(run) || !path.isAbsolute(run)) return "Use an absolute local path (no UNC or relative paths).";
    return null;
}

export function childEnv() {
    const env = { PYTHONDONTWRITEBYTECODE: "1" };
    for (const key of ENV_KEYS) if (process.env[key]) env[key] = process.env[key];
    return env;
}

export function localRun(run) {
    return !runPathProblem(run) && path.relative(RUNS, path.dirname(run)) === "";
}

export function manageHistory(request) {
    return new Promise(resolve => {
        const fail = () => resolve({error: "unavailable"});
        const child = execFile(process.platform === "win32" ? "python" : "python3", ["-B", HISTORY],
            {env: childEnv(), windowsHide: true, encoding: "utf8"}, (error, data) => {
                if (error) return fail();
                try { resolve(JSON.parse(data)); } catch { fail(); }
            });
        child.stdin.on("error", fail);
        child.stdin.end(JSON.stringify(request));
    });
}

// The browser only supplies a unit selection. Python rechecks the current
// package association or workbook-scoped capture before opening or reading.
export function workbookArtifact(run, unit, digest) {
    const action = digest ? ["--image", digest] : ["--open-package"];
    return new Promise(resolve => {
        execFile(process.platform === "win32" ? "python" : "python3",
            ["-B", LIBRARY, "--run", run, "--unit", unit, ...action],
            {env: childEnv(), windowsHide: true, timeout: TIMEOUT_MS, maxBuffer: MAX_STDOUT, encoding: "buffer"},
            (error, data) => resolve(error ? null : data));
    });
}

function execStatus(run, script) {
    const python = process.platform === "win32" ? "python" : "python3";
    return new Promise((resolve) => {
        execFile(
            python,
            run === null ? ["-B", script] : ["-B", script, "--run", run],
            { env: childEnv(), timeout: TIMEOUT_MS, maxBuffer: MAX_STDOUT, windowsHide: true, encoding: "utf8" },
            (err, stdout) => {
                if (!err) return resolve({ exitCode: 0, stdout });
                if (typeof err.code === "number") return resolve({ exitCode: err.code, stdout: err.stdout ?? stdout });
                const why = err.code === "ENOENT" ? "Python was not found on PATH." : err.killed ? "run_status.py timed out." : "run_status.py output was too large or could not start.";
                resolve({ exitCode: null, stdout: "", failure: why });
            },
        );
    });
}

export async function discoverRuns() {
    const {exitCode, stdout} = await execStatus(null, LIBRARY);
    if (exitCode === 0) {
        try {
            const result = JSON.parse(stdout);
            if (Array.isArray(result.entries)) return {
                skipped: result.skipped,
                entries: result.entries.map(({folder, ...row}) => {
                    if (!/^\d+(?:-[^/\\]*)?$/.test(folder)) throw new Error("Unexpected directory");
                    return {...row, run: path.join(RUNS, folder)};
                }),
            };
        } catch {
            return {entries: [], error: "Could not read the local assessment history."};
        }
    }
    return {entries: [], error: "Local history is unavailable. Check this checkout’s _runs folder and Python setup."};
}

/**
 * state: ok (exit 0) | partial (envelope on a diagnostic exit 1/2: shown with a warning, never as success)
 *        | error (no usable v2 envelope).
 */
export async function readRun(run, { script = LIBRARY, now = () => new Date() } = {}) {
    const observedAt = now().toISOString();
    const problem = runPathProblem(run);
    if (problem) return { run, observedAt, state: "error", exitCode: null, error: problem };
    const { exitCode, stdout, failure } = await execStatus(run, script);
    if (failure) return { run, observedAt, state: "error", exitCode, error: failure };
    let envelope;
    try {
        envelope = JSON.parse(stdout);
    } catch {
        return { run, observedAt, state: "error", exitCode, error: `run_status.py exited ${exitCode} without a JSON envelope.` };
    }
    if (envelope?.schema_version !== 2) {
        return { run, observedAt, state: "error", exitCode, error: "Unsupported run_status schema version (this canvas reads v2)." };
    }
    return { run, observedAt, state: exitCode === 0 ? "ok" : "partial", exitCode, envelope };
}

const tally = (rows, field) => rows.reduce((acc, row) => ({ ...acc, [row[field] ?? "unknown"]: (acc[row[field] ?? "unknown"] ?? 0) + 1 }), {});

/** Counts and mode only; everything else is the envelope's own recorded fields. */
export function summarize(snapshot) {
    const { envelope } = snapshot;
    if (!envelope) return { ...snapshot, mode: "error" };
    const units = Array.isArray(envelope.units) ? envelope.units : null;
    const mode = envelope.intent === "assessment" ? "assessment" : units ? "migration" : "refused";
    return {
        ...snapshot,
        mode,
        counts: units ? { total: units.length, byStage: tally(units, "stage"), byKind: tally(units, "kind") } : null,
        inventoryScope: envelope.inventory_scope ?? null,
    };
}
