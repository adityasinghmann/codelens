/** Pure extension logic: multi-root, Doctor, the issue report, index summaries. */
import { folderFor, mergeFolderResults, targetFolders } from '../src/folders';
import { runDoctor, formatReport, DoctorProbes } from '../src/doctor';
import { buildIssueBody, buildIssueUrl, scrub } from '../src/issueReport';
import { summarise } from '../src/indexing';

const A = { name: 'api', fsPath: '/w/api' };
const B = { name: 'web', fsPath: '/w/web' };
const NESTED = { name: 'inner', fsPath: '/w/api/packages/inner' };

describe('multi-root folders', () => {
    it('finds the deepest folder containing a file', () => {
        expect(folderFor([A, B, NESTED], '/w/api/packages/inner/x.ts', 'linux')).toBe(NESTED);
        expect(folderFor([A, B], '/w/web/src/a.ts', 'linux')).toBe(B);
        expect(folderFor([A, B], '/elsewhere/a.ts', 'linux')).toBeUndefined();
        expect(folderFor([A], '/w/apiary/x.ts', 'linux')).toBeUndefined();  // prefix sibling
    });

    it('is case-insensitive on Windows only', () => {
        const W = { name: 'w', fsPath: 'C:\\Repo' };
        expect(folderFor([W], 'c:\\repo\\a.ts', 'win32')).toBe(W);
    });

    it('targets the active folder by default and every folder on request', () => {
        expect(targetFolders([A, B], 'activeFolder', '/w/web/x.ts', 'linux')).toEqual([B]);
        expect(targetFolders([A, B], 'activeFolder', undefined, 'linux')).toEqual([A]);
        expect(targetFolders([A, B], 'allFolders', '/w/web/x.ts', 'linux')).toEqual([A, B]);
        expect(targetFolders([], 'activeFolder')).toEqual([]);
    });

    it('merges folders by fused rank and tags each result', () => {
        const merged = mergeFolderResults([
            { folder: A, results: [{ id: 'a1', rank_score: 0.03 }, { id: 'a2', rank_score: 0.01 }] },
            { folder: B, results: [{ id: 'b1', rank_score: 0.02 }] },
        ] as any, 10);
        expect(merged.map((r: any) => r.id)).toEqual(['a1', 'b1', 'a2']);
        expect(merged[1]).toMatchObject({ folder: 'web', folder_path: '/w/web' });
    });
});

describe('Doctor', () => {
    const base: DoctorProbes = {
        python: async () => 'python3 (3.12)',
        venv: async () => ({ ok: true, path: '/s/venv' }),
        health: async () => ({ service: 'codelens', version: '0.5.0', api_version: 2, ollama: false,
            ollama_error: 'connection refused', mode: 'keyword_only', embed_model_pulled: false,
            vector_backend: 'sqlite-vec' }),
        status: async () => ({ repo_path: '/w', indexed_files: 10, indexed_chunks: 100, embedded_chunks: 0,
            schema_version: 3, watching: false, watch_error: 'inotify limit', index_bytes: 5 * 1048576,
            repositories: 1 }),
        port: 8000, expectedApiVersion: 2, embedModel: 'nomic-embed-text', explainModel: 'mistral',
    };

    it('reports keyword-only and a dead watcher as notes, not failures', async () => {
        const checks = await runDoctor(base);
        expect(checks.filter((c) => c.status === 'fail')).toEqual([]);
        const byName = Object.fromEntries(checks.map((c) => [c.name, c]));
        expect(byName['Ollama'].status).toBe('warn');
        expect(byName['Search mode'].detail).toBe('keyword only');
        expect(byName['File watcher'].detail).toContain('inotify');
        expect(formatReport(checks)).toMatch(/working, \d+ note/);
    });

    it('names a foreign program on the port as the problem', async () => {
        const checks = await runDoctor({ ...base, health: async () => ({ detail: 'Not Found' }) });
        const backend = checks.find((c) => c.name === 'Backend')!;
        expect(backend.status).toBe('fail');
        expect(backend.detail).toMatch(/another program/);
        expect(backend.fix).toMatch(/codelens\.port/);
    });

    it('survives every probe throwing', async () => {
        const boom = async () => { throw Object.assign(new Error('no python'), { remedy: 'install it' }); };
        const checks = await runDoctor({ ...base, python: boom, venv: boom, health: boom, status: boom });
        expect(checks.find((c) => c.name === 'Python')!.fix).toBe('install it');
        expect(checks.find((c) => c.name === 'Backend')!.status).toBe('fail');
    });
});

describe('Report Issue', () => {
    const facts = {
        extensionVersion: '0.5.0', vscodeVersion: '1.95.0', platform: 'linux 6.1', arch: 'x64',
        backendState: 'failed', python: '/usr/bin/python3.12',
        lastError: 'Traceback in /home/alice/secret-project/backend/x.py and C:\\Users\\alice\\proj\\a.py',
        indexedChunks: 120,
    };

    it('contains counts and versions but no paths', () => {
        const body = buildIssueBody(facts);
        expect(body).toContain('CodeLens extension: 0.5.0');
        expect(body).toContain('120 chunks');
        expect(body).not.toMatch(/alice|secret-project/);
        expect(scrub('see /a/b/c.py')).toBe('see <path>');
    });

    it('builds a GitHub new-issue URL', () => {
        const url = new URL(buildIssueUrl(facts, 'Search returns nothing'));
        expect(url.origin + url.pathname).toBe('https://github.com/adityasinghmann/codelens/issues/new');
        expect(url.searchParams.get('title')).toBe('Search returns nothing');
    });
});

describe('index summary', () => {
    it('says what happened in plain words', () => {
        const text = summarise({
            type: 'complete', total_files: 12, processed_files: 12, total_chunks: 90, stored: 4, skipped: 86,
            failed: 0, duration_ms: 1500, embedded_chunks: 90, indexed_chunks: 90, mode: 'hybrid',
            skipped_files: { gitignored: 3, too_large: 1 }, watching: false, watch_error: 'inotify limit',
        });
        expect(text).toContain('Indexed 12 files in 1.5s: 4 updated, 86 unchanged.');
        expect(text).toContain('hybrid search');
        expect(text).toContain('3 gitignored, 1 too large');
        expect(text).toContain('inotify limit');
    });
});
