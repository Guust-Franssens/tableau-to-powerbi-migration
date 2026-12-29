// The only data source: `scripts/run_status.py --run <abs> --json` (schema v2). Nothing here parses
// run.json, bundle or packages; the canvas is a presentation of that one envelope.
import { execFile } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT = fileURLToPath(new URL("../../../scripts/run_status.py", import.meta.url));
const ENV_KEYS = ["PATH", "PATHEXT", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "VIRTUAL_ENV"];
const MAX_STDOUT = 16 * 1024 * 1024;
const TIMEOUT_MS = 60_000;

/** Absolute local path only; run_status re-checks UNC, devices and reparse aliases itself. */
export function runPathProblem(run) {
    if (typeof run !== "string" || run.length === 0 || run.length > 1024) return "Enter an absolute local run folder.";
    if (/[\u0000-\u001f\u007f]/.test(run)) return "The run path contains control characters.";
    if (/^[\\/]{2}/.test(run) || !path.isAbsolute(run)) return "Use an absolute local path (no UNC or relative paths).";
    return null;
}

function childEnv() {
    const env = { PYTHONDONTWRITEBYTECODE: "1" };
    for (const key of ENV_KEYS) if (process.env[key]) env[key] = process.env[key];
    return env;
}

function execStatus(run, script) {
    const python = process.platform === "win32" ? "python" : "python3";
    return new Promise((resolve) => {
        execFile(
            python,
            ["-B", script, "--run", run, "--json", "--workspace"],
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

/**
 * state: ok (exit 0) | partial (envelope on a diagnostic exit 1/2: shown with a warning, never as success)
 *        | error (no usable v2 envelope).
 */
export async function readRun(run, { script = SCRIPT, now = () => new Date() } = {}) {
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
