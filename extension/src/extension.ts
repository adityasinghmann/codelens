import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { SearchPanelProvider, currentTargets, workspaceFolders } from './searchPanel';
import { BackendController, probePort } from './backendProcess';
import { api } from './client';
import { EXPECTED_API_VERSION, getPort, getPythonSetting, getSetting } from './config';
import { IndexRunner } from './indexing';
import { runDoctor, formatReport } from './doctor';
import { buildIssueUrl } from './issueReport';
import { resolveBasePython, venvPython } from './pythonEnv';
import { log } from './logger';
import { HealthResponse, QueryResult } from './apiTypes';

let statusBarItem: vscode.StatusBarItem;
let pollInterval: NodeJS.Timeout | undefined;
let backend: BackendController | undefined;
let panel: SearchPanelProvider;
let indexer: IndexRunner;
let lastHealth: HealthResponse | undefined;

/** How often the status bar refreshes once the backend is up. */
const STATUS_POLL_MS = 30000;
const WALKTHROUGH_ID = 'adityasinghmann.codelens#codelens.gettingStarted';

export async function activate(context: vscode.ExtensionContext) {
    log.info(`CodeLens ${context.extension?.packageJSON?.version ?? ''} activating on ${process.platform}`
        + (vscode.env.remoteName ? ` (remote: ${vscode.env.remoteName})` : ''));

    statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
    statusBarItem.text = '$(sync~spin) CodeLens starting...';
    statusBarItem.command = 'codelens.search';
    statusBarItem.show();
    context.subscriptions.push(statusBarItem);

    panel = new SearchPanelProvider(context.extensionUri, {
        reindex: (force) => indexer.run(currentTargets(), !!force),
        cancelIndex: () => void indexer.cancel(),
    });
    indexer = new IndexRunner(panel);
    context.subscriptions.push(
        vscode.window.registerWebviewViewProvider('codelens.sidebar', panel, {
            webviewOptions: { retainContextWhenHidden: true },
        }),
        indexer.onDidFinish(() => void pollStatus()),
    );

    backend = new BackendController(context);
    context.subscriptions.push(backend);
    registerCommands(context);

    context.subscriptions.push(backend.onDidChangeState((event) => {
        switch (event.state) {
            case 'starting':
                setStatus('$(sync~spin) CodeLens starting...', event.detail ?? 'Starting the local backend', 'starting', 'Starting…');
                break;
            case 'ready':
                setStatus('$(search) CodeLens: ready', 'CodeLens backend is running', 'ready', 'Ready');
                startStatusPolling();
                break;
            case 'failed':
                stopStatusPolling();
                setStatus('$(error) CodeLens: offline', event.detail ?? 'The backend is not running', 'failed',
                    'Backend offline - see "CodeLens: Doctor"');
                break;
            case 'stopped':
                stopStatusPolling();
                setStatus('$(circle-slash) CodeLens: stopped', 'The backend is stopped', 'failed', 'Stopped');
                break;
        }
    }));

    // Settings the backend reads at startup need a restart to apply.
    context.subscriptions.push(vscode.workspace.onDidChangeConfiguration(async (e) => {
        const needsRestart = ['port', 'ollamaHost', 'pythonPath', 'embedModel', 'explainModel', 'maxFileSizeKB']
            .some((k) => e.affectsConfiguration(`codelens.${k}`));
        if (needsRestart) {
            const choice = await vscode.window.showInformationMessage(
                'CodeLens settings changed. Restart the backend to apply them?', 'Restart Backend');
            if (choice) { await backend?.restart(); }
        }
    }));

    maybeShowWalkthrough(context);

    // Restricted Mode: an untrusted folder could ship a .gitignore or files
    // crafted to exercise the parsers, so nothing is started or indexed until
    // the user trusts the workspace.
    if (vscode.workspace.isTrusted === false) {
        setStatus('$(shield) CodeLens: restricted', 'Trust this workspace to enable CodeLens', 'failed',
            'Trust this workspace to enable search');
        context.subscriptions.push(vscode.workspace.onDidGrantWorkspaceTrust(async () => {
            if (await backend?.start()) { await afterStart(context); }
        }));
        return;
    }

    const started = await backend.start();
    if (started) {
        await afterStart(context);
    }
}

function setStatus(text: string, tooltip: string, state: string, panelText: string) {
    statusBarItem.text = text;
    statusBarItem.tooltip = tooltip;
    panel?.setStatus(state, panelText);
}

async function afterStart(context: vscode.ExtensionContext) {
    try {
        lastHealth = await api.health();
    } catch { lastHealth = undefined; }
    if (lastHealth && lastHealth.mode !== 'hybrid') {
        // A notice, not an error: CodeLens works without Ollama.
        const hint = lastHealth.ollama
            ? `The embedding model ${lastHealth.embed_model} is not pulled. Run "ollama pull ${lastHealth.embed_model}" and re-index for semantic search.`
            : 'Ollama is not running, so CodeLens is using keyword search. Install and start Ollama for semantic search.';
        log.info(hint);
        panel.notice(hint);
        const key = 'codelens.keywordOnlyNoticeShown';
        if (!context.globalState.get(key)) {
            void context.globalState.update(key, true);
            vscode.window.showInformationMessage(`CodeLens: ${hint}`, 'Get Ollama').then((c) => {
                if (c) { void vscode.env.openExternal(vscode.Uri.parse('https://ollama.com')); }
            });
        }
    }
    await maybeAutoIndex(context);
}

/**
 * Index on first open, per `codelens.autoIndex`:
 *   ask    - ask once per workspace; the answer is remembered
 *   always - just index
 *   never  - do nothing
 * Folders already indexed get a quick incremental pass instead (unchanged
 * files cost nothing), which also re-attaches the file watcher.
 */
async function maybeAutoIndex(context: vscode.ExtensionContext) {
    const policy = getSetting<string>('autoIndex', 'ask');
    const folders = workspaceFolders();
    if (policy === 'never' || !folders.length) { return; }

    let indexed = new Set<string>();
    try {
        const repos = (await api.repositories()).repositories;
        const norm = (p: string) => (process.platform === 'win32' ? path.resolve(p).toLowerCase() : path.resolve(p));
        indexed = new Set(repos.map((r) => norm(r.root_path)));
        const fresh = folders.filter((f) => !indexed.has(norm(f.fsPath)));
        const known = folders.filter((f) => indexed.has(norm(f.fsPath)));
        if (known.length) { indexer.run(known, false, true); }
        if (!fresh.length) { return; }

        const remembered = context.workspaceState.get<string>('codelens.autoIndexChoice');
        if (policy === 'always' || remembered === 'yes') {
            indexer.run(fresh, false);
            return;
        }
        if (remembered === 'no') { return; }
        const names = fresh.map((f) => f.name).join(', ');
        const choice = await vscode.window.showInformationMessage(
            `Index ${names} for CodeLens search? Everything stays on this machine.`,
            'Index Now', 'Not Now', 'Never for This Workspace');
        if (choice === 'Index Now') {
            await context.workspaceState.update('codelens.autoIndexChoice', 'yes');
            indexer.run(fresh, false);
        } else if (choice === 'Never for This Workspace') {
            await context.workspaceState.update('codelens.autoIndexChoice', 'no');
        }
    } catch (err) {
        log.warn(`Auto-index check failed: ${err}`);
    }
}

function maybeShowWalkthrough(context: vscode.ExtensionContext) {
    const key = 'codelens.walkthroughShown';
    if (context.globalState.get(key)) { return; }
    void context.globalState.update(key, true);
    void vscode.commands.executeCommand('workbench.action.openWalkthrough', WALKTHROUGH_ID, false);
}

function registerCommands(context: vscode.ExtensionContext) {
    const reg = (id: string, fn: (...args: any[]) => unknown) =>
        context.subscriptions.push(vscode.commands.registerCommand(id, fn));

    reg('codelens.search', async () => {
        await vscode.commands.executeCommand('codelens.sidebar.focus');
        panel.focusSearch();
    });
    reg('codelens.searchQuickPick', () => quickPickSearch());
    reg('codelens.indexWorkspace', () => indexer.run(currentTargets(), false));
    reg('codelens.reindex', () => indexer.run(currentTargets(), true));
    reg('codelens.indexAllFolders', () => indexer.run(workspaceFolders(), false));
    reg('codelens.cancelIndex', () => indexer.cancel());
    reg('codelens.showStatus', () => vscode.commands.executeCommand('codelens.doctor'));
    reg('codelens.showLogs', () => log.show());
    reg('codelens.restartBackend', async () => {
        stopStatusPolling();
        if (await backend?.restart()) { await afterStart(context); }
    });
    reg('codelens.explainSelection', () => explainSelection());
    reg('codelens.findSimilar', async () => {
        const editor = vscode.window.activeTextEditor;
        const text = editor && !editor.selection.isEmpty
            ? editor.document.getText(editor.selection)
            : editor?.document.lineAt(editor.selection.active.line).text;
        if (!text?.trim()) {
            vscode.window.showInformationMessage('Select some code to find code like it.');
            return;
        }
        await panel.findSimilar(text);
    });
    reg('codelens.doctor', () => doctor(context));
    reg('codelens.reportIssue', () => reportIssue(context));
    reg('codelens.clearIndex', async () => {
        const folders = currentTargets();
        if (!folders.length) { return; }
        const ok = await vscode.window.showWarningMessage(
            `Delete the CodeLens index for ${folders.map((f) => f.name).join(', ')}? Your files are not touched; you can re-index at any time.`,
            { modal: true }, 'Delete Index');
        if (!ok) { return; }
        for (const f of folders) {
            try { await api.clear(f.fsPath); } catch (err) { log.warn(String(err)); }
        }
        vscode.window.showInformationMessage('CodeLens index deleted.');
        void pollStatus();
    });
    reg('codelens.clearAllData', () => clearAllData(context));
}

async function quickPickSearch() {
    type Item = vscode.QuickPickItem & { result?: QueryResult & { folder_path?: string } };
    const qp = vscode.window.createQuickPick<Item>();
    qp.placeholder = 'Search code (hybrid) - in:, -in:, lang:, kind: filters work here too';
    qp.matchOnDescription = false;
    qp.matchOnDetail = false;
    let seq = 0;
    let timer: NodeJS.Timeout | undefined;
    const run = async (text: string, live: boolean) => {
        const mine = ++seq;
        if (!text.trim()) { qp.items = []; return; }
        qp.busy = true;
        const folders = currentTargets();
        try {
            const data = await api.query({ query: text, top_k: 15, explain: false,
                repo_path: folders[0]?.fsPath, live, mode: getSetting('searchMode', 'hybrid') });
            if (mine !== seq) { return; }  // a newer keystroke won
            qp.items = data.results.map((r) => ({
                label: r.symbol_name || '(anonymous)',
                description: `${r.file_path}:${r.start_line}`,
                detail: `${r.symbol_type} · ${r.language} · ${r.match}${r.score !== null ? ` ${r.score.toFixed(2)}` : ''}`,
                // Webview results can be invisible to Quick Pick filtering;
                // alwaysShow keeps the backend's ranking.
                alwaysShow: true,
                result: { ...r, folder_path: folders[0]?.fsPath },
            }));
        } catch (err) {
            if (mine === seq) { qp.items = [{ label: '$(error) ' + (err instanceof Error ? err.message : String(err)), alwaysShow: true }]; }
        } finally {
            if (mine === seq) { qp.busy = false; }
        }
    };
    qp.onDidChangeValue((v) => {
        if (timer) { clearTimeout(timer); }
        timer = setTimeout(() => void run(v, true), 150);
    });
    qp.onDidAccept(async () => {
        const item = qp.selectedItems[0];
        qp.hide();
        const r = item?.result;
        if (!r || !r.folder_path) { return; }
        const uri = vscode.Uri.file(path.join(r.folder_path, r.file_path));
        const doc = await vscode.workspace.openTextDocument(uri);
        const editor = await vscode.window.showTextDocument(doc);
        const pos = new vscode.Position(Math.max(0, r.start_line - 1), 0);
        editor.selection = new vscode.Selection(pos, pos);
        editor.revealRange(new vscode.Range(pos, pos), vscode.TextEditorRevealType.InCenter);
    });
    qp.onDidHide(() => qp.dispose());
    qp.show();
}

async function explainSelection() {
    const editor = vscode.window.activeTextEditor;
    if (!editor) { return; }
    const code = editor.selection.isEmpty ? '' : editor.document.getText(editor.selection);
    if (!code.trim()) {
        vscode.window.showInformationMessage('Select the code you want explained.');
        return;
    }
    const folder = vscode.workspace.getWorkspaceFolder(editor.document.uri);
    const rel = folder ? path.relative(folder.uri.fsPath, editor.document.uri.fsPath) : path.basename(editor.document.uri.fsPath);
    await vscode.window.withProgress({
        location: vscode.ProgressLocation.Notification, title: 'CodeLens: explaining selection', cancellable: false,
    }, async () => {
        try {
            const data = await api.explain({ code, file_path: rel, language: editor.document.languageId });
            const doc = await vscode.workspace.openTextDocument({
                language: 'markdown',
                content: `# ${rel}:${editor.selection.start.line + 1}\n\n${data.explanation}\n\n`
                    + `_Explained locally by ${data.model} in ${(data.explain_ms / 1000).toFixed(1)}s._\n`,
            });
            await vscode.window.showTextDocument(doc, { viewColumn: vscode.ViewColumn.Beside, preview: true });
        } catch (err) {
            vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
        }
    });
}

async function doctor(context: vscode.ExtensionContext) {
    const checks = await runDoctor({
        python: async () => {
            const cmd = await resolveBasePython(getPythonSetting());
            return cmd.join(' ');
        },
        venv: async () => {
            const venvDir = path.join(context.globalStorageUri.fsPath, 'venv');
            return { ok: fs.existsSync(venvPython(venvDir)) && fs.existsSync(path.join(venvDir, '.codelens-stamp')), path: venvDir };
        },
        health: async () => {
            const probe = await probePort();
            return probe.kind === 'none' ? null : probe.health;
        },
        status: async () => api.status() as unknown as Record<string, any>,
        port: getPort(),
        expectedApiVersion: EXPECTED_API_VERSION,
        embedModel: getSetting('embedModel', 'nomic-embed-text'),
        explainModel: getSetting('explainModel', 'mistral'),
    });
    const report = formatReport(checks);
    log.info('\n' + report);
    const doc = await vscode.workspace.openTextDocument({ language: 'plaintext', content: report + '\n' });
    await vscode.window.showTextDocument(doc, { preview: true });
}

async function reportIssue(context: vscode.ExtensionContext) {
    let health: HealthResponse | undefined;
    let status: any;
    try { health = await api.health(); } catch { /* offline */ }
    try { status = health ? await api.status() : undefined; } catch { /* offline */ }
    let python: string | null = null;
    try { python = (await resolveBasePython(getPythonSetting())).join(' '); } catch { /* reported as unknown */ }
    const url = buildIssueUrl({
        extensionVersion: context.extension?.packageJSON?.version ?? 'unknown',
        vscodeVersion: vscode.version,
        platform: `${process.platform} ${os.release()}`,
        arch: process.arch,
        remoteName: vscode.env.remoteName ?? null,
        python,
        backendVersion: health?.version ?? null,
        backendState: backend?.getState() ?? 'unknown',
        mode: health?.mode ?? null,
        vectorBackend: health?.vector_backend ?? null,
        ollama: health?.ollama ?? null,
        embedModelPulled: health?.embed_model_pulled ?? null,
        indexedChunks: status?.indexed_chunks ?? null,
        embeddedChunks: status?.embedded_chunks ?? null,
        indexedFiles: status?.indexed_files ?? null,
        schemaVersion: status?.schema_version ?? null,
        watching: status?.watching ?? null,
        lastError: backend?.lastError ?? null,
    });
    await vscode.env.openExternal(vscode.Uri.parse(url));
}

async function clearAllData(context: vscode.ExtensionContext) {
    const storage = context.globalStorageUri.fsPath;
    const ok = await vscode.window.showWarningMessage(
        'Delete ALL CodeLens data: every index and the backend\'s Python environment? '
        + 'Your source files are not touched. The environment is rebuilt on next start, and folders must be re-indexed.',
        { modal: true }, 'Delete Everything');
    if (!ok) { return; }
    try { await api.clearAll(); } catch { /* backend may be down; files are removed below */ }
    await backend?.stop();
    let freed = 0;
    for (const sub of ['index', 'venv']) {
        const dir = path.join(storage, sub);
        freed += dirSize(dir);
        fs.rmSync(dir, { recursive: true, force: true });
    }
    log.info(`Clear All Data removed ${(freed / 1048576).toFixed(1)} MB from ${storage}`);
    const choice = await vscode.window.showInformationMessage(
        `CodeLens data deleted (${(freed / 1048576).toFixed(1)} MB).`, 'Restart Backend');
    if (choice && await backend?.start()) { await afterStart(context); }
}

function dirSize(dir: string): number {
    let total = 0;
    try {
        for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
            const p = path.join(dir, entry.name);
            total += entry.isDirectory() ? dirSize(p) : (fs.statSync(p).size || 0);
        }
    } catch { /* missing */ }
    return total;
}

function startStatusPolling() {
    stopStatusPolling();
    void pollStatus();
    pollInterval = setInterval(() => void pollStatus(), STATUS_POLL_MS);
}

function stopStatusPolling() {
    if (pollInterval) {
        clearInterval(pollInterval);
        pollInterval = undefined;
    }
}

async function pollStatus() {
    if (backend?.getState() !== 'ready') { return; }
    try {
        const [status, health] = await Promise.all([api.status(), api.health()]);
        lastHealth = health;
        const mode = health.mode === 'hybrid' ? 'hybrid' : 'keyword';
        const chunks = status.indexed_chunks.toLocaleString();
        setStatus(
            `$(search) CodeLens: ${chunks} · ${mode}`,
            `${status.repo_path ?? 'Nothing indexed'}\n${status.indexed_files} files, ${status.indexed_chunks} chunks, `
                + `${status.embedded_chunks} embedded\nSearch: ${health.mode}; vectors: ${health.vector_backend}`
                + `\nWatching: ${status.watching ? 'yes' : `no${status.watch_error ? ` (${status.watch_error})` : ''}`}`,
            'ready', `${chunks} chunks · ${mode}${status.watching ? ' · watching' : ''}`);
    } catch {
        setStatus('$(warning) CodeLens: not responding', 'The CodeLens backend stopped answering /status', 'failed', 'Not responding');
    }
}

export async function deactivate() {
    stopStatusPolling();
    await backend?.stop();
    log.dispose();
}
