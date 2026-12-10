/**
 * Owns the lifetime of the bundled backend process.
 *
 * Responsibilities, all of which the previous inline implementation got wrong:
 *  - wait for readiness by polling /health, not by sleeping a fixed 4.5s
 *  - distinguish "failed to spawn", "exited during startup", "never became
 *    ready" and "crashed mid-session", and report each one specifically
 *  - shut down for real: SIGINT, then SIGTERM after a grace period, then
 *    SIGKILL, because uvicorn's reloader-less child does not always honour the
 *    first signal (and Windows has no signals at all - see stop()).
 */
import * as vscode from 'vscode';
import * as path from 'path';
import { spawn, ChildProcess } from 'child_process';
import * as fs from 'fs';
import axios from 'axios';
import {
    apiUrl, getStartupTimeoutMs, getOllamaHost, getOllamaSetting, getPort, EXPECTED_API_VERSION,
    getSetting,
} from './config';
import { ensureBackendEnv, BackendSetupError } from './pythonEnv';
import { resolveOllama, pathPrefixFor, ToolResolutionError } from './toolResolver';
import { log } from './logger';

/** How often to re-probe /health while waiting for startup. */
const POLL_INTERVAL_MS = 250;
/**
 * Per-probe HTTP timeout. The server is on loopback, but /health itself probes
 * Ollama with its own timeout, so this must comfortably exceed that or a
 * healthy backend with Ollama down would look unreachable.
 */
const PROBE_TIMEOUT_MS = 2500;
/** Grace period between SIGINT and SIGTERM, and between SIGTERM and SIGKILL. */
const SIGNAL_GRACE_MS = 2000;
/** Automatic restarts after a crash: delays before attempt 1, 2, 3. */
export const RESTART_BACKOFF_MS = [1000, 2000, 4000];
/** Crashes further apart than this start the backoff over. */
const RESTART_WINDOW_MS = 5 * 60 * 1000;

export type BackendState = 'stopped' | 'starting' | 'ready' | 'failed';

export interface BackendStatusEvent {
    state: BackendState;
    /** Human-readable detail, present on 'failed'. */
    detail?: string;
    /** Actionable next step, present on 'failed' when one is known. */
    remedy?: string;
}

/** Probe /health once. Returns the payload, or null if it did not answer. */
export async function probeHealth(): Promise<any | null> {
    const result = await probePort();
    return result.kind === 'none' ? null : result.health;
}

export type PortProbe =
    | { kind: 'none' }
    | { kind: 'codelens'; health: any }
    | { kind: 'incompatible'; health: any }
    | { kind: 'other'; health: any };

/**
 * What, if anything, is serving the configured port.
 *
 * Anything that answers HTTP is "something"; only a /health body that says
 * service "codelens" with the API version this extension speaks is ours to
 * adopt. The previous check adopted any server that returned 2xx from
 * /health, so an unrelated dev server on port 8000 was treated as the
 * backend and every search failed with a confusing error.
 */
export async function probePort(): Promise<PortProbe> {
    try {
        const res = await axios.get(`${apiUrl()}/health`, {
            timeout: PROBE_TIMEOUT_MS, validateStatus: () => true,
        });
        const health = res.data ?? {};
        if (res.status >= 200 && res.status < 300 && health && health.service === 'codelens') {
            return health.api_version === EXPECTED_API_VERSION
                ? { kind: 'codelens', health } : { kind: 'incompatible', health };
        }
        return { kind: 'other', health };
    } catch {
        return { kind: 'none' };
    }
}

export class BackendController {
    private child: ChildProcess | undefined;
    private state: BackendState = 'stopped';
    /** Set while stop() is running so the exit handler stays quiet. */
    private shuttingDown = false;
    /** Guards against two concurrent start() calls racing on one port. */
    private starting: Promise<boolean> | undefined;
    private stderrTail: string[] = [];
    /** Timestamps of recent automatic restarts, for the backoff. */
    private restarts: number[] = [];
    private restartTimer: NodeJS.Timeout | undefined;
    /** The most recent failure, for "Report Issue". */
    public lastError: string | undefined;

    private readonly emitter = new vscode.EventEmitter<BackendStatusEvent>();
    /** Fires on every state transition. */
    public readonly onDidChangeState = this.emitter.event;

    constructor(private readonly context: vscode.ExtensionContext) {}

    public getState(): BackendState {
        return this.state;
    }

    private setState(state: BackendState, detail?: string, remedy?: string) {
        this.state = state;
        this.emitter.fire({ state, detail, remedy });
    }

    /**
     * Provision the environment, spawn uvicorn and wait until /health answers.
     * Resolves true once the backend is serving, false on any failure (the
     * failure is reported through onDidChangeState and a notification).
     */
    public async start(): Promise<boolean> {
        if (this.state === 'ready') {
            return true;
        }
        if (this.starting) {
            return this.starting;
        }
        this.starting = this.doStart().finally(() => {
            this.starting = undefined;
        });
        return this.starting;
    }

    private async doStart(): Promise<boolean> {
        this.setState('starting');
        this.stderrTail = [];

        let env;
        try {
            env = await ensureBackendEnv(this.context);
        } catch (err) {
            return this.fail(err);
        }

        // If a compatible CodeLens backend is already serving the port (a
        // leftover process, or one the developer started by hand), adopt it.
        // Anything else on the port is reported, not adopted and not fought.
        const existing = await probePort();
        if (existing.kind === 'codelens') {
            log.info(`Adopting the CodeLens backend ${existing.health.version} already on ${apiUrl()}`);
            this.setState('ready');
            return true;
        }
        if (existing.kind === 'other') {
            return this.fail(new BackendSetupError(
                `Port ${getPort()} is already in use by another program, not CodeLens.`,
                'Stop that program, or set "codelens.port" to a free port and restart the backend.',
            ));
        }
        if (existing.kind === 'incompatible') {
            return this.fail(new BackendSetupError(
                `A different CodeLens backend (${existing.health.version}, API ${existing.health.api_version}) is running on port ${getPort()}; this extension needs API ${EXPECTED_API_VERSION}.`,
                'Stop the other backend (for example a manually started one), or set "codelens.port" to a free port.',
            ));
        }

        let exited: { code: number | null; signal: NodeJS.Signals | null } | undefined;

        // Locating Ollama is best-effort at spawn time: the backend talks to it
        // over HTTP, so a missing CLI is not fatal here. Finding it lets us put
        // its directory on PATH, which matters when VS Code was launched from a
        // GUI and did not inherit a login shell's PATH. /health reports the
        // real reachability, and activate() warns from that.
        // The index lives in the extension's global storage, never in the
        // install directory (wiped on every update) and never in the user's
        // repository. It survives upgrades; "Clear All Data" removes it.
        const indexPath = path.join(this.context.globalStorageUri.fsPath, 'index');
        try { fs.mkdirSync(indexPath, { recursive: true }); } catch { /* reported by the backend */ }
        const childEnv: NodeJS.ProcessEnv = {
            ...process.env,
            OLLAMA_HOST: getOllamaHost(),
            CODELENS_INDEX_PATH: indexPath,
            EMBED_MODEL: getSetting<string>('embedModel', 'nomic-embed-text'),
            EXPLAIN_MODEL: getSetting<string>('explainModel', 'mistral'),
            CODELENS_MAX_FILE_BYTES: String(Math.max(1, getSetting<number>('maxFileSizeKB', 1000)) * 1000),
            PYTHONUNBUFFERED: '1',
            PYTHONIOENCODING: 'utf-8',
        };
        try {
            const ollama = await resolveOllama(getOllamaSetting());
            const prefix = pathPrefixFor(ollama);
            if (prefix) {
                childEnv.PATH = `${prefix}${path.delimiter}${process.env.PATH ?? ''}`;
            }
        } catch (err) {
            const detail = err instanceof ToolResolutionError ? `${err.message} ${err.remedy}` : String(err);
            log.warn(detail);
        }

        try {
            this.child = spawn(
                env.pythonPath,
                ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', String(getPort())],
                {
                    cwd: env.extensionRoot,
                    detached: false,
                    env: childEnv,
                },
            );
        } catch (err) {
            return this.fail(
                new BackendSetupError(
                    `CodeLens could not launch the backend using ${env.pythonPath}: ${err instanceof Error ? err.message : String(err)}`,
                    'Check the "codelens.pythonPath" setting.',
                ),
            );
        }

        log.info(`Starting backend: ${env.pythonPath} -m uvicorn backend.main:app on ${apiUrl()}`);
        this.child.stdout?.on('data', (d) => log.backend('stdout', String(d)));
        this.child.stderr?.on('data', (d) => {
            const text = String(d);
            log.backend('stderr', text);
            // Keep a short tail so a startup failure can quote the real cause.
            this.stderrTail.push(text);
            if (this.stderrTail.length > 40) {
                this.stderrTail.shift();
            }
        });

        this.child.on('error', (err) => {
            this.fail(
                new BackendSetupError(
                    `CodeLens could not launch the backend process: ${err.message}`,
                    `Verify that ${env.pythonPath} is executable, or set "codelens.pythonPath".`,
                ),
            );
        });

        this.child.on('exit', (code, signal) => {
            exited = { code, signal };
            this.child = undefined;
            if (this.shuttingDown) {
                return;
            }
            if (this.state === 'ready') {
                // Crashed mid-session: surface it and offer a restart.
                this.reportCrash(code, signal);
            }
        });

        // Poll /health until it answers, the child dies, or we run out of time.
        const deadline = Date.now() + getStartupTimeoutMs();
        while (Date.now() < deadline) {
            if (exited) {
                return this.fail(
                    new BackendSetupError(
                        `The CodeLens backend exited during startup (${describeExit(exited.code, exited.signal)}).${this.stderrSummary()}`,
                        'Run "CodeLens: Show Logs" for the full traceback.',
                    ),
                );
            }
            const probe = await probePort();
            if (probe.kind === 'codelens') {
                this.setState('ready');
                return true;
            }
            await delay(POLL_INTERVAL_MS);
        }

        const waited = Math.round(getStartupTimeoutMs() / 1000);
        await this.stop();
        return this.fail(
            new BackendSetupError(
                `The CodeLens backend did not respond on ${apiUrl()}/health within ${waited}s.${this.stderrSummary()}`,
                'Increase "codelens.startupTimeoutSeconds" if the machine is slow, or check that nothing else is bound to the configured port.',
            ),
        );
    }

    /**
     * A mid-session crash: restart automatically with backoff, a limited
     * number of times, then stop and ask.
     *
     * The index is SQLite in WAL mode and every file is reconciled in its own
     * transaction, so a crash loses at most the file in flight; restarting is
     * safe. A backend that crashes repeatedly is broken, not unlucky, and
     * restarting it forever would hide that - hence the limit.
     */
    private reportCrash(code: number | null, signal: NodeJS.Signals | null) {
        const detail = `The CodeLens backend stopped unexpectedly (${describeExit(code, signal)}).${this.stderrSummary()}`;
        this.lastError = detail;
        log.error(detail);
        const now = Date.now();
        this.restarts = this.restarts.filter((t) => now - t < RESTART_WINDOW_MS);
        const attempt = this.restarts.length;

        if (getSetting<boolean>('autoRestart', true) && attempt < RESTART_BACKOFF_MS.length) {
            const wait = RESTART_BACKOFF_MS[attempt];
            this.restarts.push(now);
            this.setState('starting', `${detail} Restarting in ${wait / 1000}s (attempt ${attempt + 1} of ${RESTART_BACKOFF_MS.length}).`);
            log.warn(`Restarting the backend in ${wait} ms (attempt ${attempt + 1}/${RESTART_BACKOFF_MS.length})`);
            this.restartTimer = setTimeout(() => {
                this.restartTimer = undefined;
                this.state = 'stopped';
                void this.start();
            }, wait);
            return;
        }

        this.setState('failed', detail, 'Restart the backend to resume searching.');
        const why = attempt >= RESTART_BACKOFF_MS.length
            ? ` It crashed ${attempt + 1} times in five minutes, so CodeLens stopped restarting it.` : '';
        vscode.window.showErrorMessage(`${detail}${why}`, 'Restart Backend', 'Show Logs').then((choice) => {
            if (choice === 'Restart Backend') {
                this.restarts = [];
                void this.restart();
            } else if (choice === 'Show Logs') {
                log.show();
            }
        });
    }

    public async restart(): Promise<boolean> {
        await this.stop();
        return this.start();
    }

    /**
     * Terminate the backend and confirm it is actually gone.
     *
     * SIGINT is what uvicorn documents for a clean shutdown, but a wedged
     * worker can ignore it, so we escalate: SIGINT -> SIGTERM -> SIGKILL, each
     * with a grace period. On Windows none of these are real signals -
     * ChildProcess.kill() maps them onto TerminateProcess - so the escalation
     * collapses to a single effective kill, which is why we still confirm exit
     * rather than assuming it.
     */
    public async stop(): Promise<void> {
        if (this.restartTimer) {
            clearTimeout(this.restartTimer);
            this.restartTimer = undefined;
        }
        const child = this.child;
        if (!child || child.exitCode !== null || child.killed) {
            this.child = undefined;
            this.shuttingDown = false;
            this.setState('stopped');
            return;
        }

        this.shuttingDown = true;
        const dead = new Promise<void>((resolve) => child.once('exit', () => resolve()));

        for (const signal of ['SIGINT', 'SIGTERM', 'SIGKILL'] as const) {
            try {
                child.kill(signal);
            } catch {
                // Already reaped between the check and the call.
                break;
            }
            const settled = await Promise.race([dead.then(() => true), delay(SIGNAL_GRACE_MS).then(() => false)]);
            if (settled) {
                break;
            }
            log.warn(`Backend ignored ${signal}; escalating.`);
        }

        this.child = undefined;
        this.shuttingDown = false;
        this.setState('stopped');
    }

    public dispose() {
        void this.stop();
        this.emitter.dispose();
    }

    /** Report a startup failure once, as state + notification. */
    private fail(err: unknown): boolean {
        if (this.state === 'failed') {
            return false;
        }
        const isSetup = err instanceof BackendSetupError;
        const detail = err instanceof Error ? err.message : String(err);
        const remedy = isSetup ? (err as BackendSetupError).remedy : undefined;

        log.error(remedy ? `${detail} ${remedy}` : detail);
        this.lastError = detail;
        this.setState('failed', detail, remedy);
        vscode.window.showErrorMessage(remedy ? `${detail} ${remedy}` : detail, 'Show Logs').then((choice) => {
            if (choice === 'Show Logs') { log.show(); }
        });
        return false;
    }

    private stderrSummary(): string {
        const tail = this.stderrTail.join('').trim();
        if (!tail) {
            return '';
        }
        const lastLines = tail.split('\n').slice(-4).join(' ').trim();
        return ` Last output: ${lastLines}`;
    }
}

function describeExit(code: number | null, signal: NodeJS.Signals | null): string {
    if (signal) {
        return `killed by ${signal}`;
    }
    return `exit code ${code ?? 'unknown'}`;
}

function delay(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
}
