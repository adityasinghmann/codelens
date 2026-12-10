/*
 * Runs INSIDE the freshly downloaded VS Code with the packaged extension
 * installed. Plain CommonJS on purpose: nothing here is compiled.
 */
const assert = require('assert');
const vscode = require('vscode');

const PORT = process.env.CODELENS_SMOKE_PORT || '8123';
const WORKSPACE = process.env.CODELENS_SMOKE_WORKSPACE;
const BASE = `http://127.0.0.1:${PORT}`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function json(path, body) {
    const res = await fetch(BASE + path, body ? {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    } : undefined);
    const data = await res.json();
    if (!res.ok) { throw new Error(`${path} -> HTTP ${res.status}: ${JSON.stringify(data)}`); }
    return data;
}

async function until(what, fn, timeoutMs) {
    const deadline = Date.now() + timeoutMs;
    let last;
    while (Date.now() < deadline) {
        try {
            const value = await fn();
            if (value) { return value; }
        } catch (err) { last = err; }
        await sleep(1000);
    }
    throw new Error(`Timed out waiting for ${what}${last ? `: ${last.message}` : ''}`);
}

exports.run = async function run() {
    const started = Date.now();
    const log = (m) => console.log(`[smoke +${((Date.now() - started) / 1000).toFixed(0)}s] ${m}`);

    const ext = vscode.extensions.getExtension('adityasinghmann.codelens');
    assert.ok(ext, 'the CodeLens extension is not installed');
    log(`activating ${ext.packageJSON.version}`);
    // activate() provisions the private venv (pip install) on a clean
    // machine, then starts the backend - minutes, not seconds.
    await ext.activate();

    const health = await until('the backend to answer /health',
        async () => { const h = await json('/health'); return h.service === 'codelens' && h; }, 15 * 60 * 1000);
    log(`backend ${health.version} up: mode=${health.mode}, vectors=${health.vector_backend}`);
    assert.strictEqual(health.service, 'codelens');

    await vscode.commands.executeCommand('codelens.indexWorkspace');
    const status = await until('indexing to finish', async () => {
        const s = await json('/status');
        return s.indexed_chunks > 50 && !s.indexing && s;
    }, 5 * 60 * 1000);
    log(`indexed ${status.indexed_files} files, ${status.indexed_chunks} chunks (${status.embedded_chunks} embedded)`);

    const ask = (query) => json('/query', { query, repo_path: WORKSPACE, top_k: 5 });

    const exact = await ask('validateToken');
    assert.ok(['validateToken', 'validate_token', 'ValidateToken'].includes(exact.results[0].symbol_name),
        `exact symbol: got ${exact.results[0].symbol_name}`);

    const retry = await ask('where do we retry failed requests');
    assert.ok(retry.results.some((r) => r.symbol_name === 'retry_with_backoff' || r.symbol_name === 'fetchWithRetry'),
        `retry: got ${retry.results.map((r) => r.qualified_name).join(', ')}`);

    const filtered = await ask('auth in:api -in:tests lang:ts');
    assert.ok(filtered.results.length > 0, 'filtered query returned nothing');
    assert.ok(filtered.results.every((r) => r.file_path.startsWith('web/src/api/')),
        `filtered: got ${filtered.results.map((r) => r.file_path).join(', ')}`);
    log(`queries ok (mode ${exact.mode}${exact.warnings.length ? `, warning: ${exact.warnings[0]}` : ''})`);

    // The commands a user reaches for when something is wrong must not throw.
    await vscode.commands.executeCommand('codelens.doctor');
    await vscode.commands.executeCommand('codelens.showLogs');
    log('smoke test passed');
};
