/**
 * @jest-environment jsdom
 *
 * The sidebar webview script: pure helpers, and that backend data can never
 * become markup or script.
 */
import * as fs from 'fs';
import * as path from 'path';

// eslint-disable-next-line @typescript-eslint/no-var-requires
const panel = require('../media/panel.js');

const SCRIPT = fs.readFileSync(path.join(__dirname, '..', 'media', 'panel.js'), 'utf-8');
const HTML = fs.readFileSync(path.join(__dirname, '..', 'media', 'panel.html'), 'utf-8');

describe('tokenize (syntax highlighting)', () => {
    const samples: [string, string][] = [
        ['python', 'def f(x):\n    s = "def return \\" # not a comment"\n    # if True: "quoted"\n    return """a\n"b"\n"""'],
        ['typescript', "const t = `x ${'y'} // not comment`; // real comment\n/* block \"q\" */ let n = 0x1F;"],
        ['go', 'func main() { s := "unterminated\n x := 3.14 }'],
        ['python', "it's a 'string' with \\'escapes\\' and 42abc and abc42"],
        ['cuda', '__global__ void k(float* a) { a[0] = 1.0f; }'],
        ['text', ''],
    ];

    it.each(samples)('concatenating tokens reproduces the input exactly (%s)', (lang, code) => {
        const tokens = panel.tokenize(code, lang);
        expect(tokens.map((t: any) => t.text).join('')).toBe(code);
    });

    it('keeps keywords inside strings as part of the string', () => {
        const tokens = panel.tokenize('x = "return if def"', 'python');
        const str = tokens.find((t: any) => t.type === 'str');
        expect(str.text).toBe('"return if def"');
        expect(tokens.filter((t: any) => t.type === 'kw')).toHaveLength(0);
    });

    it('treats # as a comment only where the language uses it', () => {
        expect(panel.tokenize('# c', 'python')[0].type).toBe('com');
        expect(panel.tokenize('#include <x>', 'cpp').some((t: any) => t.type === 'com')).toBe(false);
    });
});

describe('splitTerms (match highlighting)', () => {
    it('marks every case-insensitive occurrence, longest term first', () => {
        const parts = panel.splitTerms('Retry retryWithBackoff RETRY', ['retry', 'retrywithbackoff']);
        expect(parts.map((p: any) => p.text).join('')).toBe('Retry retryWithBackoff RETRY');
        expect(parts.filter((p: any) => p.hit).map((p: any) => p.text))
            .toEqual(['Retry', 'retryWithBackoff', 'RETRY']);
    });

    it('treats regex metacharacters in terms literally', () => {
        const parts = panel.splitTerms('a.b a+b (x)', ['a.b', '(x)', 'a+b']);
        expect(parts.filter((p: any) => p.hit).map((p: any) => p.text)).toEqual(['a.b', 'a+b', '(x)']);
    });
});

describe('filter pills', () => {
    it('builds pills from the filters the backend understood', () => {
        const pills = panel.pillsFor({ in: ['api'], not_in: ['tests'], lang: ['python'], kind: ['function'] });
        expect(pills.map((p: any) => p.label)).toEqual(['in: api', 'not in: tests', 'lang: python', 'kind: function']);
    });

    it('removes exactly the clicked filter from the query', () => {
        const q = 'auth in:api -in:tests lang:py kind:fn';
        expect(panel.removeFilter(q, '-in:tests')).toBe('auth in:api lang:py kind:fn');
        expect(panel.removeFilter(q, 'in:api')).toBe('auth -in:tests lang:py kind:fn');
        expect(panel.removeFilter(q, 'lang:')).toBe('auth in:api -in:tests kind:fn');
        expect(panel.removeFilter('x in:"my dir"', 'in:my dir')).toBe('x');
    });
});

describe('the webview never turns result data into markup', () => {
    let posted: any[];

    beforeEach(() => {
        posted = [];
        const body = HTML.split('<body>')[1].split('<script')[0];
        document.body.innerHTML = body;
        (global as any).acquireVsCodeApi = () => ({
            postMessage: (m: any) => posted.push(m), getState: () => undefined, setState: () => undefined,
        });
        // eslint-disable-next-line no-new-func
        new Function(SCRIPT)();
    });

    afterEach(() => { delete (global as any).acquireVsCodeApi; });

    function deliver(data: any) {
        window.dispatchEvent(new MessageEvent('message', { data }));
    }

    it('renders hostile code, names, paths and explanations as text', () => {
        const evil = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=2</script>';
        deliver({
            type: 'results', seq: 1, mode: 'hybrid', query_ms: 3, terms: ['img'], warnings: [evil],
            filters: { in: [evil] }, explain_text: evil,
            results: [{
                chunk_id: 'c', symbol_name: evil, qualified_name: evil, symbol_type: evil,
                file_path: evil, start_line: 1, end_line: 2, language: 'python', chunk_text: evil,
                score: 0.5, rank_score: 0.03, match: 'both',
            }],
        });
        expect(document.querySelectorAll('img, script').length).toBe(0);
        expect((window as any).__pwned).toBeUndefined();
        expect(document.getElementById('results')!.textContent).toContain('<img src=x');
        expect(document.querySelector('.banner')!.textContent).toContain('<script>');
    });

    it('drops a response older than one already shown (search-as-you-type)', () => {
        const r = (name: string) => ({ chunk_id: name, symbol_name: name, qualified_name: name, symbol_type: 'function',
            file_path: 'a.py', start_line: 1, end_line: 1, language: 'python', chunk_text: name,
            score: null, rank_score: 0.01, match: 'keyword' });
        deliver({ type: 'results', seq: 5, results: [r('newer')], terms: [], filters: {}, warnings: [], mode: 'keyword', query_ms: 1 });
        deliver({ type: 'results', seq: 3, results: [r('older')], terms: [], filters: {}, warnings: [], mode: 'keyword', query_ms: 1 });
        const names = Array.from(document.querySelectorAll('.name')).map((n) => n.textContent);
        expect(names).toEqual(['newer']);
    });

    it('highlights query terms with <mark> elements, not markup strings', () => {
        deliver({ type: 'results', seq: 1, terms: ['retry'], filters: {}, warnings: [], mode: 'keyword', query_ms: 1,
            results: [{ chunk_id: 'c', symbol_name: 'retry', qualified_name: 'm.retry', symbol_type: 'function',
                file_path: 'a.py', start_line: 1, end_line: 2, language: 'python',
                chunk_text: 'def retry(): return "retry"', score: null, rank_score: 0.01, match: 'keyword' }] });
        const marks = Array.from(document.querySelectorAll('pre mark')).map((m) => m.textContent);
        expect(marks).toEqual(['retry', 'retry']);
        expect(document.querySelector('pre')!.textContent).toBe('def retry(): return "retry"');
    });

    it('copy goes through the extension host, not the webview clipboard', () => {
        deliver({ type: 'results', seq: 1, terms: [], filters: {}, warnings: [], mode: 'keyword', query_ms: 1,
            results: [{ chunk_id: 'c', symbol_name: 'f', qualified_name: 'm.f', symbol_type: 'function',
                file_path: 'a.py', start_line: 1, end_line: 2, language: 'python', chunk_text: 'def f(): pass',
                score: null, rank_score: 0.01, match: 'keyword' }] });
        const copy = Array.from(document.querySelectorAll('button')).find((b) => b.textContent === 'Copy')!;
        copy.click();
        expect(posted).toContainEqual({ type: 'copy', text: 'def f(): pass' });
    });

    it('declares a nonce-only Content-Security-Policy', () => {
        expect(HTML).toMatch(/default-src 'none'/);
        expect(HTML).toMatch(/script-src 'nonce-\{\{nonce\}\}'/);
        expect(HTML).not.toMatch(/unsafe-inline|unsafe-eval/);
        expect(HTML).not.toMatch(/\son[a-z]+=/i);  // no inline event handlers
    });
});
