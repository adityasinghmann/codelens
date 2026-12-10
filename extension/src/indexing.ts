/**
 * Running an index from the extension: progress, cancel, and the summary.
 *
 * One index at a time per window. Progress shows in the sidebar and as a
 * cancellable notification; Cancel aborts the stream, and the backend - which
 * also notices the hang-up - stops at the next file boundary. Everything
 * indexed up to that point stays consistent and searchable.
 */
import * as vscode from 'vscode';
import { api, IndexHandle, streamIndex } from './client';
import { IndexCompleteEvent } from './apiTypes';
import { FolderLike } from './folders';
import { log } from './logger';

export interface IndexView {
    indexProgress(processedFiles: number, totalFiles: number, processedChunks: number): void;
    indexDone(message?: string, isError?: boolean): void;
    notice(message: string): void;
}

export function summarise(e: IndexCompleteEvent): string {
    const seconds = (e.duration_ms / 1000).toFixed(1);
    const skipped = Object.entries(e.skipped_files ?? {})
        .map(([why, n]) => `${n} ${why.replace('_', ' ')}`).join(', ');
    const mode = e.mode === 'hybrid'
        ? `${e.embedded_chunks}/${e.indexed_chunks} chunks embedded - hybrid search`
        : `${e.indexed_chunks} chunks, keyword search only (no embeddings yet)`;
    const parts = [
        `Indexed ${e.processed_files} files in ${seconds}s: ${e.stored} updated, ${e.skipped} unchanged`
            + (e.failed ? `, ${e.failed} without vectors` : '') + '.',
        mode + '.',
    ];
    if (skipped) { parts.push(`Skipped files: ${skipped}.`); }
    if (e.watching === false) {
        parts.push(`Not watching for edits${e.watch_error ? ` (${e.watch_error})` : ''}; re-index to pick up changes.`);
    }
    return parts.join(' ');
}

export class IndexRunner {
    private running: { handle: IndexHandle; folder: FolderLike } | undefined;
    private queue: { folder: FolderLike; force: boolean }[] = [];
    private readonly emitter = new vscode.EventEmitter<void>();
    /** Fires after each index finishes, for status bar refreshes. */
    public readonly onDidFinish = this.emitter.event;

    constructor(private readonly view: IndexView) {}

    public get busy(): boolean { return this.running !== undefined; }

    /** Index folders one after another. */
    public run(folders: FolderLike[], force: boolean, silent = false) {
        for (const folder of folders) {
            if (!this.queue.some((q) => q.folder.fsPath === folder.fsPath)
                && this.running?.folder.fsPath !== folder.fsPath) {
                this.queue.push({ folder, force });
            }
        }
        if (!this.running) { void this.next(silent); }
    }

    public async cancel() {
        const current = this.running;
        this.queue = [];
        if (!current) { return; }
        try {
            await api.cancelIndex(current.folder.fsPath);
        } catch (err) {
            log.warn(`Cancel request failed, aborting the stream instead: ${err}`);
        }
        current.handle.abort();
    }

    private async next(silent: boolean) {
        const job = this.queue.shift();
        if (!job) { return; }
        const { folder, force } = job;

        await vscode.window.withProgress({
            location: silent ? vscode.ProgressLocation.Window : vscode.ProgressLocation.Notification,
            title: `CodeLens: indexing ${folder.name}`,
            cancellable: true,
        }, (progress, token) => new Promise<void>((resolve) => {
            let lastPct = 0;
            log.info(`Indexing ${folder.fsPath}${force ? ' (full rebuild)' : ''}`);
            const handle = streamIndex({ repo_path: folder.fsPath, force_reindex: force }, {
                onEvent: (event) => {
                    switch (event.type) {
                        case 'progress': {
                            this.view.indexProgress(event.processed_files, event.total_files, event.processed_chunks);
                            const pct = (100 * event.processed_files) / Math.max(1, event.total_files);
                            progress.report({ increment: pct - lastPct, message: `${event.processed_files}/${event.total_files} files` });
                            lastPct = pct;
                            break;
                        }
                        case 'notice':
                            log.info(event.message);
                            this.view.notice(event.message);
                            break;
                        case 'error':
                            log.warn(`Index error in ${event.file}: ${event.message}`);
                            break;
                        case 'complete': {
                            const text = summarise(event);
                            log.info(text);
                            this.view.indexDone(text);
                            break;
                        }
                        case 'cancelled': {
                            const text = `Indexing cancelled after ${event.processed_files} of ${event.total_files} files. What was indexed is searchable; run Index again to finish.`;
                            log.info(text);
                            this.view.indexDone(text);
                            break;
                        }
                    }
                },
                onDone: (error) => {
                    if (error) {
                        log.error(error);
                        this.view.indexDone(error, true);
                        vscode.window.showErrorMessage(error, 'Show Logs').then((c) => { if (c) { log.show(); } });
                    }
                    this.running = undefined;
                    this.emitter.fire();
                    resolve();
                },
            });
            this.running = { handle, folder };
            token.onCancellationRequested(() => { void this.cancel(); });
        }));
        if (this.queue.length) { void this.next(silent); }
    }
}
