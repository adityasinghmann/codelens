/**
 * "CodeLens: Report Issue" - a prefilled GitHub issue.
 *
 * Contains versions, platform, backend mode and index COUNTS only. Never file
 * paths, repository names, queries or source code: a bug report must not leak
 * what the user is working on. buildIssueBody is pure so that guarantee is
 * tested rather than assumed.
 */

export const ISSUES_URL = 'https://github.com/adityasinghmann/codelens/issues/new';

export interface IssueFacts {
    extensionVersion: string;
    vscodeVersion: string;
    platform: string;
    arch: string;
    remoteName?: string | null;
    python?: string | null;
    backendVersion?: string | null;
    backendState: string;
    mode?: string | null;
    vectorBackend?: string | null;
    ollama?: boolean | null;
    embedModelPulled?: boolean | null;
    indexedChunks?: number | null;
    embeddedChunks?: number | null;
    indexedFiles?: number | null;
    schemaVersion?: number | null;
    watching?: boolean | null;
    /** Last backend error, with anything path-like stripped. */
    lastError?: string | null;
}

/** Remove things that look like file system paths or URLs with paths. */
export function scrub(text: string): string {
    return text
        .replace(/[A-Za-z]:\\[^\s'"]*/g, '<path>')
        .replace(/(?:~|\/)[\w.\-]+(?:\/[\w.\-]+)+/g, '<path>')
        .slice(0, 500);
}

function v(value: unknown): string {
    return value === null || value === undefined || value === '' ? 'unknown' : String(value);
}

export function buildIssueBody(f: IssueFacts): string {
    return [
        '### What happened',
        '',
        '<!-- Describe what you did, what you expected, and what happened instead. -->',
        '',
        '### Environment (generated - contains no code, paths or queries)',
        '',
        `- CodeLens extension: ${v(f.extensionVersion)}`,
        `- CodeLens backend: ${v(f.backendVersion)} (${v(f.backendState)})`,
        `- VS Code: ${v(f.vscodeVersion)}${f.remoteName ? ` (remote: ${f.remoteName})` : ''}`,
        `- OS: ${v(f.platform)} ${v(f.arch)}`,
        `- Python: ${v(f.python)}`,
        `- Search mode: ${v(f.mode)}; vector backend: ${v(f.vectorBackend)}`,
        `- Ollama reachable: ${v(f.ollama)}; embedding model pulled: ${v(f.embedModelPulled)}`,
        `- Index: ${v(f.indexedFiles)} files, ${v(f.indexedChunks)} chunks, ${v(f.embeddedChunks)} embedded; schema ${v(f.schemaVersion)}; watching ${v(f.watching)}`,
        f.lastError ? `- Last error: ${scrub(f.lastError)}` : '',
    ].filter((line) => line !== '').join('\n');
}

export function buildIssueUrl(f: IssueFacts, title = ''): string {
    const params = new URLSearchParams({ title, body: buildIssueBody(f), labels: 'bug' });
    return `${ISSUES_URL}?${params.toString()}`;
}
