/**
 * The sidebar: a webview that renders search results, and the host side that
 * talks to the backend on its behalf.
 *
 * The webview never makes network requests. It posts messages here; this
 * class calls the backend through client.ts and posts results back. Every
 * result string is rendered with textContent in panel.js under a strict,
 * nonce-based Content-Security-Policy.
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as crypto from 'crypto';
import { api, ApiError } from './client';
import { QueryResult } from './apiTypes';
import { resolveInsideRoot } from './paths';
import { FolderLike, mergeFolderResults, SearchScope, targetFolders } from './folders';
import { getSetting } from './config';
import { log } from './logger';

export interface PanelHost {
    /** Index the given folders (or the default target) - incremental unless force. */
    reindex(force?: boolean): void;
    cancelIndex(): void;
}

type Mode = 'hybrid' | 'semantic' | 'keyword';

/** Workspace folders as plain data. */
export function workspaceFolders(): FolderLike[] {
    return (vscode.workspace.workspaceFolders ?? []).map((f) => ({ name: f.name, fsPath: f.uri.fsPath }));
}

/** The folders a search or index should target, per `codelens.searchScope`. */
export function currentTargets(scope?: SearchScope): FolderLike[] {
    const active = vscode.window.activeTextEditor?.document.uri;
    const activePath = active && active.scheme === 'file' ? active.fsPath : undefined;
    return targetFolders(workspaceFolders(), scope ?? getSetting<SearchScope>('searchScope', 'activeFolder'), activePath);
}

export class SearchPanelProvider implements vscode.WebviewViewProvider {
    private view?: vscode.WebviewView;
    private lastStatus: { state: string; text: string } = { state: 'starting', text: 'Starting…' };
    private flash = vscode.window.createTextEditorDecorationType
        ? vscode.window.createTextEditorDecorationType({
            backgroundColor: new vscode.ThemeColor('editor.findMatchHighlightBackground'),
            isWholeLine: true,
        })
        : undefined;

    constructor(private readonly extensionUri: vscode.Uri, private readonly host: PanelHost) {}

    public resolveWebviewView(webviewView: vscode.WebviewView) {
        this.view = webviewView;
        webviewView.webview.options = {
            enableScripts: true,
            localResourceRoots: [vscode.Uri.joinPath(this.extensionUri, 'extension', 'media')],
        };
        webviewView.webview.html = this.html(webviewView.webview);
        webviewView.webview.onDidReceiveMessage((msg) => this.onMessage(msg));
    }

    // -- host -> webview ---------------------------------------------------

    private post(message: Record<string, unknown>) {
        void this.view?.webview.postMessage(message);
    }

    public setStatus(state: string, text: string) {
        this.lastStatus = { state, text };
        this.post({ type: 'status', state, text });
    }

    public indexProgress(processedFiles: number, totalFiles: number, processedChunks: number) {
        const total = Math.max(1, totalFiles);
        // files/files: the units match, so the bar can never exceed 100%.
        const pct = Math.max(0, Math.min(100, (processedFiles / total) * 100));
        this.post({ type: 'indexProgress', processedFiles, totalFiles, processedChunks, pct });
    }

    public indexDone(message?: string, isError = false) {
        this.post({ type: 'indexDone', message, isError });
        void this.refreshSuggestions();
    }

    public notice(message: string) {
        this.post({ type: 'notice', message });
    }

    public setQuery(text: string, mode?: Mode) {
        this.post({ type: 'setQuery', text, mode });
    }

    public focusSearch() {
        this.post({ type: 'focus' });
    }

    public async refreshSuggestions() {
        const target = currentTargets()[0];
        if (!target) { return; }
        try {
            const data = await api.suggest(target.fsPath);
            this.post({ type: 'suggestions', items: data.suggestions });
        } catch {
            this.post({ type: 'suggestions', items: [] });
        }
    }

    // -- webview -> host -----------------------------------------------------

    private async onMessage(msg: any) {
        switch (msg?.type) {
            case 'ready':
                this.post({ type: 'status', ...this.lastStatus });
                void this.refreshSuggestions();
                break;
            case 'query':
                await this.runQuery(String(msg.text ?? ''), Number(msg.seq), !!msg.live, !!msg.explain,
                    (msg.mode as Mode) ?? getSetting<Mode>('searchMode', 'hybrid'));
                break;
            case 'jumpTo':
                await this.jumpTo(String(msg.file), Number(msg.line), Number(msg.endLine) || Number(msg.line),
                    msg.folder_path ? String(msg.folder_path) : undefined);
                break;
            case 'reindex':
                this.host.reindex(false);
                break;
            case 'cancelIndex':
                this.host.cancelIndex();
                break;
            case 'copy':
                await vscode.env.clipboard.writeText(String(msg.text ?? ''));
                break;
            case 'explainResult':
                await this.explainResult(Number(msg.id), msg.result as QueryResult, msg.question);
                break;
            case 'similar':
                await this.findSimilar(String(msg.result?.chunk_text ?? ''), msg.result as QueryResult, Number(msg.seq));
                break;
        }
    }

    /**
     * Run a query across the target folders and post the merged results.
     * `seq` is echoed back so the webview can drop out-of-order responses.
     */
    public async runQuery(text: string, seq: number | undefined, live: boolean, explain: boolean,
                          mode: Mode, exclude?: { file_path: string; start_line: number },
                          highlight = true) {
        const folders = currentTargets();
        if (!folders.length) {
            this.post({ type: 'error', seq, message: 'Open a folder to search it.' });
            return;
        }
        const topK = Math.max(1, Math.min(20, getSetting<number>('topK', 10)));
        try {
            const responses = await Promise.all(folders.map(async (folder) => {
                try {
                    return { folder, data: await api.query({
                        query: text, top_k: topK + (exclude ? 1 : 0), explain: explain && folders.length === 1,
                        repo_path: folder.fsPath, mode, live,
                    }) };
                } catch (err) {
                    // One unindexed folder must not fail the others.
                    if (folders.length > 1 && err instanceof ApiError && err.status === 400) { return null; }
                    throw err;
                }
            }));
            const ok = responses.filter((r): r is NonNullable<typeof r> => r !== null);
            if (!ok.length) {
                this.post({ type: 'error', seq, message: 'None of the workspace folders is indexed yet. Run "CodeLens: Index Workspace".' });
                return;
            }
            let results = mergeFolderResults(ok.map((r) => ({ folder: r.folder, results: r.data.results })), topK + 1);
            if (exclude) {
                results = results.filter((r) => !(r.file_path === exclude.file_path && r.start_line === exclude.start_line));
            }
            if (folders.length === 1) {
                // Single folder: no need to show folder names on every card.
                results = results.map((r) => ({ ...r, folder: '' }));
            }
            const first = ok[0].data;
            this.post({
                type: 'results', seq, results: results.slice(0, topK),
                // A whole code chunk as the query (Find Similar) would mark
                // nearly every token, so it highlights nothing.
                terms: highlight ? first.terms : [], filters: first.filters, mode: first.mode,
                warnings: Array.from(new Set(ok.flatMap((r) => r.data.warnings))),
                query_ms: Math.max(...ok.map((r) => r.data.query_ms)),
                explain_text: first.explain_text,
            });
        } catch (err) {
            this.post({ type: 'error', seq, message: err instanceof Error ? err.message : String(err) });
        }
    }

    /** "Find Similar": the code itself is the query, semantic when possible. */
    public async findSimilar(code: string, source?: Partial<QueryResult>, seq?: number) {
        const text = code.slice(0, 1500).trim();
        if (!text) { return; }
        await vscode.commands.executeCommand('codelens.sidebar.focus');
        let mode: Mode = 'semantic';
        try {
            const health = await api.health();
            if (health.mode !== 'hybrid') { mode = 'keyword'; }
        } catch { mode = 'keyword'; }
        await this.runQuery(text, Number.isFinite(seq) ? seq : undefined, false, false, mode,
            source?.file_path ? { file_path: source.file_path, start_line: Number(source.start_line) } : undefined,
            false);
    }

    private async explainResult(id: number, r: QueryResult, question?: string) {
        try {
            const data = await api.explain({
                code: r.chunk_text, file_path: r.file_path, symbol_name: r.symbol_name,
                language: r.language, question: question || null,
            });
            this.post({ type: 'explanation', id, text: data.explanation });
        } catch (err) {
            this.post({ type: 'explanation', id, text: err instanceof Error ? err.message : String(err) });
        }
    }

    private async jumpTo(file: string, line: number, endLine: number, folderPath?: string) {
        const root = folderPath ?? currentTargets()[0]?.fsPath;
        if (!root) { return; }
        // Containment: `file` comes from the index via the webview and is
        // untrusted by the time it gets here; path.join alone would happily
        // resolve "../../../etc/passwd".
        const absolute = resolveInsideRoot(root, file);
        if (absolute === null) {
            log.warn(`Refusing to open a path outside the workspace: ${file}`);
            vscode.window.showErrorMessage(`CodeLens refused to open "${file}" because it resolves outside the workspace.`);
            return;
        }
        try {
            const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(absolute));
            const editor = await vscode.window.showTextDocument(doc, { preview: true });
            const start = Math.max(0, line - 1);
            const end = Math.max(start, Math.min(doc.lineCount - 1, endLine - 1));
            const range = new vscode.Range(start, 0, start, 0);
            editor.selection = new vscode.Selection(range.start, range.end);
            editor.revealRange(new vscode.Range(start, 0, end, 0), vscode.TextEditorRevealType.InCenterIfOutsideViewport);
            if (this.flash) {
                // A brief highlight of the whole symbol, so the eye finds it.
                const span = new vscode.Range(start, 0, end, 0);
                editor.setDecorations(this.flash, [span]);
                setTimeout(() => editor.setDecorations(this.flash!, []), 1500);
            }
        } catch (e: any) {
            vscode.window.showErrorMessage(`Cannot open ${file}: ${e.message}`);
        }
    }

    // -- HTML ------------------------------------------------------------------

    private html(webview: vscode.Webview): string {
        const media = vscode.Uri.joinPath(this.extensionUri, 'extension', 'media');
        const htmlPath = vscode.Uri.joinPath(media, 'panel.html');
        const nonce = crypto.randomBytes(16).toString('base64');
        try {
            return fs.readFileSync(htmlPath.fsPath, 'utf-8')
                .replace(/{{nonce}}/g, nonce)
                .replace(/{{cspSource}}/g, webview.cspSource)
                .replace(/{{panelScript}}/g, webview.asWebviewUri(vscode.Uri.joinPath(media, 'panel.js')).toString());
        } catch (err: any) {
            const message = `CodeLens could not load its sidebar UI from ${htmlPath.fsPath}: ${err.message}`;
            log.error(message);
            vscode.window.showErrorMessage(`${message} Reinstall the CodeLens extension.`);
            // Static text only - no interpolation of anything into markup.
            return '<!DOCTYPE html><html><body><p>CodeLens failed to load its interface. '
                + 'Run "CodeLens: Show Logs" for details.</p></body></html>';
        }
    }
}
