/**
 * The "CodeLens" Output channel.
 *
 * One place for the extension's own messages and the backend's stdout/stderr,
 * so "CodeLens: Show Logs" shows everything needed to diagnose a problem. The
 * previous code wrote to console.log, which only appears in the Developer
 * Tools console that most users never open.
 *
 * Level comes from `codelens.logLevel` and is re-read on every call, so
 * changing the setting takes effect immediately.
 */
import * as vscode from 'vscode';

export type LogLevel = 'error' | 'warn' | 'info' | 'debug';
const ORDER: Record<LogLevel, number> = { error: 0, warn: 1, info: 2, debug: 3 };

let channel: vscode.OutputChannel | undefined;

function threshold(): LogLevel {
    const configured = vscode.workspace.getConfiguration('codelens').get<string>('logLevel');
    return configured && configured in ORDER ? (configured as LogLevel) : 'info';
}

function out(): vscode.OutputChannel | undefined {
    if (!channel && typeof vscode.window.createOutputChannel === 'function') {
        channel = vscode.window.createOutputChannel('CodeLens');
    }
    return channel;
}

function write(level: LogLevel, message: string) {
    if (ORDER[level] > ORDER[threshold()]) {
        return;
    }
    const line = `${new Date().toISOString()} [${level}] ${message}`;
    const target = out();
    if (target) {
        target.appendLine(line);
    } else {
        // Unit tests and very early activation: no channel yet.
        (level === 'error' ? console.error : console.log)(line);
    }
}

export const log = {
    error: (m: string) => write('error', m),
    warn: (m: string) => write('warn', m),
    info: (m: string) => write('info', m),
    debug: (m: string) => write('debug', m),
    /** Backend process output, attributed and trimmed. */
    backend: (stream: 'stdout' | 'stderr', text: string) => {
        for (const raw of text.split(/\r?\n/)) {
            const lineText = raw.trimEnd();
            if (!lineText) { continue; }
            // uvicorn and Python logging put the level in the line; surface
            // genuine errors at error level and everything else at info.
            const isError = stream === 'stderr' && /\b(ERROR|CRITICAL|Traceback)\b/.test(lineText);
            write(isError ? 'error' : 'info', `[backend] ${lineText}`);
        }
    },
    show: () => out()?.show(true),
    dispose: () => { channel?.dispose(); channel = undefined; },
};
