/*
 * CodeLens sidebar webview.
 *
 * Security rule for this file: backend data is NEVER inserted as HTML. Every
 * string from a search result (code, names, paths, explanations) reaches the
 * DOM through textContent or createTextNode. The previous panel built result
 * cards with innerHTML template strings, so a file containing
 * `<img src=x onerror=...>` executed script in the webview. Combined with the
 * page's Content-Security-Policy (no inline handlers, nonce-only scripts),
 * there is no path from indexed content to script execution.
 *
 * The pure helpers at the top are exported for Jest (extension/test/panel.test.ts);
 * the DOM wiring at the bottom only runs inside a VS Code webview.
 */
(function (root) {
    'use strict';

    // ------------------------------------------------------------------
    // Syntax highlighting: a single-pass scanner.
    //
    // Invariant (tested): the concatenation of all token texts equals the
    // input exactly. The old highlighter ran regex replacements over HTML it
    // had already produced, so a string literal containing a keyword, or a
    // quote inside a comment, was split into broken markup and the snippet
    // came out corrupted.
    // ------------------------------------------------------------------

    var KEYWORDS = new Set((
        'def class return if elif else for while in not and or is None True False import from as ' +
        'with try except finally raise yield lambda pass break continue async await global nonlocal ' +
        'function const let var new this typeof instanceof export default extends implements interface ' +
        'type enum public private protected static readonly abstract void null undefined true false ' +
        'switch case throw catch package func go defer chan map struct range select fn impl trait pub ' +
        'mut match use mod crate self Self where loop unsafe int float double char long short unsigned ' +
        'bool string auto template typename namespace virtual override __global__ __device__ __host__'
    ).split(' '));

    var HASH_COMMENT_LANGS = new Set(['python', 'yaml', 'toml', 'text']);

    function tokenize(code, language) {
        var tokens = [];
        var i = 0;
        var n = code.length;
        var hashComments = HASH_COMMENT_LANGS.has(language || '');
        var plainStart = 0;

        function flushPlain(end) {
            if (end > plainStart) { tokens.push({ type: 'plain', text: code.slice(plainStart, end) }); }
        }
        function push(type, start, end) {
            flushPlain(start);
            tokens.push({ type: type, text: code.slice(start, end) });
            plainStart = end;
            i = end;
        }

        while (i < n) {
            var c = code[i];
            var next = code[i + 1];

            // Comments.
            if ((c === '/' && next === '/') || (hashComments && c === '#')) {
                var eol = code.indexOf('\n', i);
                push('com', i, eol === -1 ? n : eol);
                continue;
            }
            if (c === '/' && next === '*') {
                var close = code.indexOf('*/', i + 2);
                push('com', i, close === -1 ? n : close + 2);
                continue;
            }
            // Strings, including Python triple quotes and template literals.
            if (c === '"' || c === "'" || c === '`') {
                var triple = (c === '"' || c === "'") && code.substr(i, 3) === c + c + c;
                var quote = triple ? c + c + c : c;
                var j = i + quote.length;
                while (j < n) {
                    if (code[j] === '\\') { j += 2; continue; }
                    if (code.substr(j, quote.length) === quote) { j += quote.length; break; }
                    // A single-line quote ends at a newline (unterminated).
                    if (!triple && c !== '`' && code[j] === '\n') { break; }
                    j++;
                }
                push('str', i, Math.min(j, n));
                continue;
            }
            // Numbers (not part of an identifier).
            if (/[0-9]/.test(c) && (i === 0 || !/[A-Za-z0-9_$]/.test(code[i - 1]))) {
                var k = i + 1;
                while (k < n && /[0-9A-Fa-fxX._]/.test(code[k])) { k++; }
                push('num', i, k);
                continue;
            }
            // Identifiers: keyword or plain.
            if (/[A-Za-z_$]/.test(c)) {
                var m = i + 1;
                while (m < n && /[A-Za-z0-9_$]/.test(code[m])) { m++; }
                var word = code.slice(i, m);
                if (KEYWORDS.has(word)) { push('kw', i, m); } else { i = m; }
                continue;
            }
            i++;
        }
        flushPlain(n);
        return tokens;
    }

    // ------------------------------------------------------------------
    // Query-term highlighting. Same invariant: pieces concatenate to input.
    // ------------------------------------------------------------------

    function escapeRegExp(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }

    function splitTerms(text, terms) {
        var usable = (terms || []).filter(function (t) { return t && t.length >= 2; })
            .sort(function (a, b) { return b.length - a.length; });
        if (!usable.length || !text) { return [{ text: text, hit: false }]; }
        var re = new RegExp('(' + usable.map(escapeRegExp).join('|') + ')', 'gi');
        var parts = [];
        var last = 0;
        var match;
        while ((match = re.exec(text)) !== null) {
            if (match[0] === '') { re.lastIndex++; continue; }
            if (match.index > last) { parts.push({ text: text.slice(last, match.index), hit: false }); }
            parts.push({ text: match[0], hit: true });
            last = match.index + match[0].length;
        }
        if (last < text.length) { parts.push({ text: text.slice(last), hit: false }); }
        return parts;
    }

    // ------------------------------------------------------------------
    // Filter pills.
    // ------------------------------------------------------------------

    /** Pills for the filters the backend understood, each knowing its token. */
    function pillsFor(filters) {
        var out = [];
        var f = filters || {};
        (f.in || []).forEach(function (v) { out.push({ label: 'in: ' + v, token: 'in:' + v, neg: false }); });
        (f.not_in || []).forEach(function (v) { out.push({ label: 'not in: ' + v, token: '-in:' + v, neg: true }); });
        (f.lang || []).forEach(function (v) { out.push({ label: 'lang: ' + v, token: 'lang:', neg: false }); });
        (f.kind || []).forEach(function (v) { out.push({ label: 'kind: ' + v, token: 'kind:', neg: false }); });
        return out;
    }

    /** Remove a filter token (and, for lang:/kind:, any value) from a query. */
    function removeFilter(query, token) {
        var re;
        if (token === 'lang:' || token === 'kind:') {
            re = new RegExp('(^|\\s)-?' + escapeRegExp(token) + '("[^"]*"?|\\S*)', 'gi');
        } else {
            var value = token.replace(/^-?in:/, '');
            var key = token.charAt(0) === '-' ? '-in:' : 'in:';
            re = new RegExp('(^|\\s)' + escapeRegExp(key) + '(?:"' + escapeRegExp(value) + '"|' +
                escapeRegExp(value) + '/?)(?=\\s|$)', 'gi');
        }
        return query.replace(re, ' ').replace(/\s+/g, ' ').trim();
    }

    function scoreLabel(result) {
        if (result.score === null || result.score === undefined) { return result.match; }
        return result.match + ' · ' + result.score.toFixed(2);
    }

    var exported = {
        tokenize: tokenize, splitTerms: splitTerms, pillsFor: pillsFor,
        removeFilter: removeFilter, scoreLabel: scoreLabel,
    };
    if (typeof module !== 'undefined' && module.exports) { module.exports = exported; }
    root.CodeLensPanel = exported;

    // ------------------------------------------------------------------
    // DOM wiring (webview only).
    // ------------------------------------------------------------------

    if (typeof document === 'undefined' || typeof acquireVsCodeApi !== 'function') { return; }

    var vscode = acquireVsCodeApi();
    var $ = function (id) { return document.getElementById(id); };
    var el = function (tag, cls, text) {
        var node = document.createElement(tag);
        if (cls) { node.className = cls; }
        if (text !== undefined && text !== null) { node.textContent = String(text); }
        return node;
    };

    var searchBox = $('search');
    var seq = 0;
    var latestShown = 0;
    var debounce = null;
    var terms = [];
    var saved = vscode.getState() || {};
    if (saved.query) { searchBox.value = saved.query; }
    if (saved.mode) { $('mode').value = saved.mode; }

    function persist() { vscode.setState({ query: searchBox.value, mode: $('mode').value }); }

    function send(live) {
        var text = searchBox.value.trim();
        persist();
        if (!text) { showEmpty(); return; }
        seq += 1;
        vscode.postMessage({
            type: 'query', text: text, seq: seq, live: live,
            explain: !live && $('explain').checked, mode: $('mode').value,
        });
    }

    searchBox.addEventListener('input', function () {
        clearTimeout(debounce);
        debounce = setTimeout(function () { send(true); }, 180);
    });
    searchBox.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { clearTimeout(debounce); send(false); }
        if (e.key === 'Escape') { searchBox.value = ''; showEmpty(); persist(); }
    });
    $('mode').addEventListener('change', function () { persist(); send(false); });
    $('reindex').addEventListener('click', function () { vscode.postMessage({ type: 'reindex' }); });
    $('cancel').addEventListener('click', function () { vscode.postMessage({ type: 'cancelIndex' }); });

    function showEmpty() {
        $('results').replaceChildren();
        $('pills').replaceChildren();
        $('meta').textContent = '';
        hideBanner();
        $('empty').classList.remove('hidden');
    }
    function showBanner(text, isError) {
        var b = $('banner');
        b.textContent = text;
        b.classList.toggle('error', !!isError);
        b.classList.remove('hidden');
    }
    function hideBanner() { $('banner').classList.add('hidden'); }

    function renderCode(pre, code, language) {
        tokenize(code || '', language).forEach(function (tok) {
            var target = tok.type === 'plain' ? pre : pre.appendChild(el('span', 'tok-' + tok.type));
            splitTerms(tok.text, terms).forEach(function (piece) {
                target.appendChild(piece.hit ? el('mark', null, piece.text) : document.createTextNode(piece.text));
            });
        });
    }

    function card(r, index) {
        var c = el('div', 'card');
        c.setAttribute('role', 'listitem');
        var head = el('div', 'card-head');
        head.tabIndex = 0;
        var top = el('div', 'row');
        top.appendChild(el('span', 'name', r.symbol_name || '(anonymous)'));
        top.appendChild(el('span', 'spacer'));
        top.appendChild(el('span', 'badge ' + r.match, scoreLabel(r)));
        head.appendChild(top);
        var where = (r.folder ? r.folder + ' · ' : '') + r.file_path + ':' + r.start_line +
            ' · ' + (r.symbol_type || '') + ' · ' + (r.language || '');
        var w = el('div', 'where', where);
        w.title = r.qualified_name || '';
        head.appendChild(w);
        var open = function () {
            vscode.postMessage({ type: 'jumpTo', file: r.file_path, line: r.start_line,
                                 endLine: r.end_line, folder_path: r.folder_path || null });
        };
        head.addEventListener('click', open);
        head.addEventListener('keydown', function (e) { if (e.key === 'Enter') { open(); } });
        c.appendChild(head);

        var pre = el('pre');
        renderCode(pre, r.chunk_text, r.language);
        c.appendChild(pre);

        var actions = el('div', 'row actions');
        var explainBox = el('div', 'explain hidden');
        var mk = function (label, title, fn) {
            var b = el('button', 'link', label);
            b.title = title;
            b.addEventListener('click', fn);
            actions.appendChild(b);
            return b;
        };
        mk('Open', 'Open at this line', open);
        var copy = mk('Copy', 'Copy this code', function () {
            vscode.postMessage({ type: 'copy', text: r.chunk_text });
            copy.textContent = 'Copied';
            setTimeout(function () { copy.textContent = 'Copy'; }, 1200);
        });
        mk('Explain', 'Explain this code with the local model', function () {
            explainBox.textContent = 'Explaining…';
            explainBox.classList.remove('hidden');
            vscode.postMessage({ type: 'explainResult', id: index, result: r,
                                 question: searchBox.value.trim() });
        });
        mk('Similar', 'Find code similar to this', function () {
            seq += 1;
            vscode.postMessage({ type: 'similar', result: r, seq: seq });
        });
        c.appendChild(actions);
        c.appendChild(explainBox);
        c.dataset.index = String(index);
        return c;
    }

    function renderPills(filters) {
        var box = $('pills');
        box.replaceChildren();
        pillsFor(filters).forEach(function (p) {
            var b = el('button', 'pill' + (p.neg ? ' neg' : ''), p.label + ' ×');
            b.title = 'Remove this filter';
            b.addEventListener('click', function () {
                searchBox.value = removeFilter(searchBox.value, p.token);
                send(false);
            });
            box.appendChild(b);
        });
    }

    function renderResults(msg) {
        // Search-as-you-type sends a request per pause; a slow response for an
        // older keystroke must never overwrite a newer one.
        // Results the host started itself (Find Similar from the editor) carry
        // no seq: they win, and claim the current number so any older
        // in-flight keystroke response is dropped when it arrives.
        if (msg.seq === undefined || msg.seq === null) {
            seq += 1;
            msg.seq = seq;
        }
        if (msg.seq < latestShown) { return; }
        latestShown = msg.seq;
        terms = msg.terms || [];
        $('empty').classList.add('hidden');
        renderPills(msg.filters);
        if (msg.warnings && msg.warnings.length) { showBanner(msg.warnings.join(' ')); } else { hideBanner(); }
        var list = $('results');
        list.replaceChildren();
        if (msg.explain_text) {
            var ex = el('div', 'card');
            var body = el('div', 'explain', msg.explain_text);
            ex.appendChild(body);
            list.appendChild(ex);
        }
        (msg.results || []).forEach(function (r, i) { list.appendChild(card(r, i)); });
        $('meta').textContent = (msg.results || []).length
            ? (msg.results.length + ' results · ' + msg.mode + ' · ' + msg.query_ms + ' ms')
            : 'No matches. Try fewer words, a different phrasing, or remove a filter.';
    }

    function renderSuggestions(items) {
        var box = $('suggestions');
        box.replaceChildren();
        (items || []).forEach(function (s) {
            var b = el('button', 'suggestion', s.query);
            b.title = s.why || '';
            b.addEventListener('click', function () { searchBox.value = s.query; send(false); });
            box.appendChild(b);
        });
        if (!items || !items.length) {
            box.appendChild(el('div', 'hint', 'Index the workspace to get suggestions from your own code.'));
        }
    }

    window.addEventListener('message', function (event) {
        var msg = event.data || {};
        switch (msg.type) {
            case 'status':
                $('status').textContent = msg.text || '';
                $('dot').className = 'dot' + (msg.state === 'ready' ? ' ok' : msg.state === 'failed' ? ' bad' : '');
                break;
            case 'results':
                renderResults(msg);
                break;
            case 'error':
                if (msg.seq && msg.seq < latestShown) { break; }
                showBanner(msg.message, true);
                break;
            case 'notice':
                showBanner(msg.message, false);
                break;
            case 'indexProgress':
                $('progress').classList.remove('hidden');
                $('cancel').classList.remove('hidden');
                $('reindex').classList.add('hidden');
                $('progressText').textContent = msg.processedFiles + ' / ' + msg.totalFiles + ' files · ' +
                    Math.round(msg.pct) + '% · ' + msg.processedChunks + ' chunks';
                $('bar').style.width = Math.max(0, Math.min(100, msg.pct)) + '%';
                break;
            case 'indexDone':
                $('progress').classList.add('hidden');
                $('cancel').classList.add('hidden');
                $('reindex').classList.remove('hidden');
                if (msg.message) { showBanner(msg.message, !!msg.isError); }
                break;
            case 'suggestions':
                renderSuggestions(msg.items);
                break;
            case 'explanation': {
                var target = document.querySelector('.card[data-index="' + Number(msg.id) + '"] .explain');
                if (target) { target.textContent = msg.text; }
                break;
            }
            case 'setQuery':
                searchBox.value = msg.text || '';
                if (msg.mode) { $('mode').value = msg.mode; }
                send(false);
                searchBox.focus();
                break;
            case 'focus':
                searchBox.focus();
                searchBox.select();
                break;
        }
    });

    vscode.postMessage({ type: 'ready' });
    if (searchBox.value.trim()) { send(false); } else { showEmpty(); }
})(typeof window !== 'undefined' ? window : globalThis);
