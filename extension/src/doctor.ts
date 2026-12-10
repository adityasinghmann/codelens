/**
 * "CodeLens: Doctor" - check everything CodeLens depends on and say what to fix.
 *
 * Each check is independent and never throws; a failure becomes a line in the
 * report with a concrete remedy. runDoctor() takes its probes as arguments so
 * the logic is testable without VS Code, a backend or Ollama.
 */

export type CheckStatus = 'pass' | 'warn' | 'fail';

export interface Check {
    name: string;
    status: CheckStatus;
    detail: string;
    fix?: string;
}

export interface DoctorProbes {
    /** Resolve the base interpreter; resolves to "python3 (3.12)" or throws with a remedy. */
    python: () => Promise<string>;
    /** Whether the private venv exists and matches the bundled requirements. */
    venv: () => Promise<{ ok: boolean; path: string }>;
    /** GET /health, or null if nothing answered. */
    health: () => Promise<Record<string, any> | null>;
    /** GET /status, or null. */
    status: () => Promise<Record<string, any> | null>;
    port: number;
    expectedApiVersion: number;
    embedModel: string;
    explainModel: string;
}

const MB = 1024 * 1024;

export async function runDoctor(p: DoctorProbes): Promise<Check[]> {
    const checks: Check[] = [];
    const add = (c: Check) => checks.push(c);

    try {
        add({ name: 'Python', status: 'pass', detail: await p.python() });
    } catch (err: any) {
        add({ name: 'Python', status: 'fail', detail: err?.message ?? String(err),
              fix: err?.remedy ?? 'Install Python 3.10+ or set "codelens.pythonPath".' });
    }

    try {
        const venv = await p.venv();
        add(venv.ok
            ? { name: 'Backend environment', status: 'pass', detail: venv.path }
            : { name: 'Backend environment', status: 'warn', detail: `not provisioned yet (${venv.path})`,
                fix: 'Run "CodeLens: Restart Backend"; the environment is built on first start.' });
    } catch (err: any) {
        add({ name: 'Backend environment', status: 'fail', detail: String(err?.message ?? err) });
    }

    const health = await p.health().catch(() => null);
    if (!health) {
        add({ name: 'Backend', status: 'fail', detail: `nothing answered on 127.0.0.1:${p.port}`,
              fix: 'Run "CodeLens: Restart Backend", then "CodeLens: Show Logs" for the reason.' });
    } else if (health.service !== 'codelens') {
        add({ name: 'Backend', status: 'fail',
              detail: `port ${p.port} is used by another program, not CodeLens`,
              fix: 'Stop that program, or set "codelens.port" to a free port.' });
    } else if (health.api_version !== p.expectedApiVersion) {
        add({ name: 'Backend', status: 'fail',
              detail: `backend ${health.version} speaks API ${health.api_version}, extension expects ${p.expectedApiVersion}`,
              fix: 'Stop the other CodeLens backend on this port, then "CodeLens: Restart Backend".' });
    } else {
        add({ name: 'Backend', status: 'pass', detail: `CodeLens ${health.version} on 127.0.0.1:${p.port}` });
    }

    if (health && health.service === 'codelens') {
        add(health.ollama
            ? { name: 'Ollama', status: 'pass', detail: 'reachable' }
            : { name: 'Ollama', status: 'warn', detail: `not reachable (${health.ollama_error ?? 'no answer'})`,
                fix: 'Optional. Install from https://ollama.com and start it for semantic search; keyword search works without it.' });
        if (health.ollama) {
            add(health.embed_model_pulled
                ? { name: 'Embedding model', status: 'pass', detail: p.embedModel }
                : { name: 'Embedding model', status: 'warn', detail: `${p.embedModel} is not pulled`,
                    fix: `Run: ollama pull ${p.embedModel}  - then re-index.` });
        }
        add({ name: 'Search mode', status: health.mode === 'hybrid' ? 'pass' : 'warn',
              detail: health.mode === 'hybrid' ? 'hybrid (semantic + keyword)' : 'keyword only',
              fix: health.mode === 'hybrid' ? undefined : 'Start Ollama and pull the embedding model for semantic search.' });
        add({ name: 'Vector backend', status: 'pass',
              detail: health.vector_backend === 'sqlite-vec' ? 'sqlite-vec (exact cosine in SQLite)'
                  : 'numpy (exact cosine; sqlite-vec could not be loaded)' });
        add({ name: 'Explain model', status: 'pass',
              detail: `${p.explainModel} (only needed for Explain; pull it with: ollama pull ${p.explainModel})` });
    }

    const status = health ? await p.status().catch(() => null) : null;
    if (status) {
        if (!status.repo_path) {
            add({ name: 'Index', status: 'warn', detail: 'nothing indexed yet',
                  fix: 'Run "CodeLens: Index Workspace".' });
        } else {
            const pct = status.indexed_chunks
                ? Math.round((100 * status.embedded_chunks) / status.indexed_chunks) : 0;
            add({ name: 'Index', status: 'pass',
                  detail: `${status.indexed_files} files, ${status.indexed_chunks} chunks (${pct}% embedded), schema ${status.schema_version}` });
            add(status.watching
                ? { name: 'File watcher', status: 'pass', detail: 'following edits' }
                : { name: 'File watcher', status: 'warn',
                    detail: `not running${status.watch_error ? `: ${status.watch_error}` : ''}`,
                    fix: 'Edits are picked up at the next index. On Linux, raise fs.inotify.max_user_watches.' });
        }
        const size = Number(status.index_bytes) || 0;
        add({ name: 'Disk usage', status: size > 2048 * MB ? 'warn' : 'pass',
              detail: `${(size / MB).toFixed(1)} MB across ${status.repositories} repositories`,
              fix: size > 2048 * MB ? 'Run "CodeLens: Clear All Data" to remove old indexes.' : undefined });
    }
    return checks;
}

const ICON: Record<CheckStatus, string> = { pass: 'PASS', warn: 'WARN', fail: 'FAIL' };

export function formatReport(checks: Check[]): string {
    const width = Math.max(...checks.map((c) => c.name.length), 4);
    const lines = checks.map((c) => {
        const head = `[${ICON[c.status]}] ${c.name.padEnd(width)}  ${c.detail}`;
        return c.fix ? `${head}\n       ${' '.repeat(width)}  -> ${c.fix}` : head;
    });
    const fails = checks.filter((c) => c.status === 'fail').length;
    const warns = checks.filter((c) => c.status === 'warn').length;
    const summary = fails ? `${fails} problem(s) to fix` : warns ? `working, ${warns} note(s)` : 'all good';
    return [`CodeLens Doctor - ${summary}`, '', ...lines].join('\n');
}
