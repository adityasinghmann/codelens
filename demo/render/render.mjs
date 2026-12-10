/**
 * Render the demo video, GIFs and screenshots from demo/out/capture.json.
 *
 *   node demo/render/render.mjs [--capture demo/out/capture.json]
 *
 * Draws the real sidebar (extension/media/panel.html + panel.js) inside
 * harness.html with headless Chrome (Playwright), one screenshot per frame
 * with an explicit duration, then encodes with ffmpeg:
 *
 *   media/demo.mp4            1920x1080, H.264 (-preset veryfast)
 *   media/demo.gif            ~960 px wide, for the README and Marketplace
 *   media/features/<scene>.gif   one short GIF per scene
 *   media/screenshots/<state>-<theme>.png   sidebar states, dark and light
 *
 * Every number and string on screen comes from the capture file. Chrome is
 * found via CHROME_PATH, then the usual install locations, then Playwright's
 * own download; ffmpeg must be on PATH.
 */
import { chromium } from 'playwright-core';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const OUT = path.join(ROOT, 'demo', 'out');
const MEDIA = path.join(ROOT, 'media');
const args = process.argv.slice(2);
const capturePath = args.includes('--capture') ? args[args.indexOf('--capture') + 1] : path.join(OUT, 'capture.json');
const cap = JSON.parse(fs.readFileSync(capturePath, 'utf-8'));
const PANEL_HTML = fs.readFileSync(path.join(ROOT, 'extension', 'media', 'panel.html'), 'utf-8');
const PANEL_JS = fs.readFileSync(path.join(ROOT, 'extension', 'media', 'panel.js'), 'utf-8');

const hybrid = cap.health.mode === 'hybrid';
const complete = cap.index.events.find((e) => e.type === 'complete');
const scenes = Object.fromEntries(cap.queries.filter((q) => q.scene).map((q) => [q.scene, q]));

function chromePath() {
    const candidates = [process.env.CHROME_PATH, '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable',
        '/usr/bin/chromium', '/usr/bin/chromium-browser',
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'];
    return candidates.find((p) => p && fs.existsSync(p));
}

function resultsMessage(response, seq) {
    return {
        type: 'results', seq, results: response.results, terms: response.terms, filters: response.filters,
        mode: response.mode, warnings: response.warnings, query_ms: response.query_ms,
        explain_text: response.explain_text,
    };
}

async function main() {
    fs.rmSync(path.join(OUT, 'frames'), { recursive: true, force: true });
    fs.mkdirSync(path.join(OUT, 'frames'), { recursive: true });
    fs.mkdirSync(path.join(MEDIA, 'features'), { recursive: true });
    fs.mkdirSync(path.join(MEDIA, 'screenshots'), { recursive: true });

    const browser = await chromium.launch({ executablePath: chromePath(), args: ['--allow-file-access-from-files'] });
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
    await page.goto('file://' + path.join(HERE, 'harness.html'));

    const frames = []; // { file, duration, scene }
    let scene = 'intro';
    let n = 0;
    let seq = 0;
    const shot = async (duration) => {
        const file = path.join(OUT, 'frames', `${String(n++).padStart(5, '0')}.png`);
        await page.screenshot({ path: file });
        frames.push({ file, duration, scene });
    };
    const call = (fn, ...a) => page.evaluate(([f, a]) => window.demo[f](...a), [fn, a]);
    const settle = () => page.waitForTimeout(60);

    const typeQuery = async (q) => {
        // Live results are the backend's real responses to each typed prefix.
        const live = q.live ?? [];
        // Clear the previous scene so stale results never sit under new typing.
        await call('send', { type: 'results', seq: ++seq, results: [], terms: [], filters: {}, warnings: [],
            mode: 'none', query_ms: 0 });
        let shownWords = 0;
        for (let i = 1; i <= q.q.length; i += 2) {
            const text = q.q.slice(0, i);
            await call('type', text);
            // Words completed so far: each space typed finishes one.
            const done = (text.match(/ /g) || []).length;
            if (done > shownWords && live[done - 1]) {
                shownWords = done;
                await call('send', resultsMessage(live[done - 1].response, ++seq));
            }
            await settle();
            await shot(0.06);
        }
        await call('type', q.q);
        await call('send', resultsMessage(q.response, ++seq));
        await settle();
    };

    await call('init', PANEL_HTML, PANEL_JS, 'dark');
    await call('send', { type: 'status', state: 'ready', text: 'Ready' });
    await call('send', { type: 'suggestions', items: cap.suggest.suggestions });
    await call('status', 'CodeLens: ready', '');

    // 0. Title
    scene = 'intro';
    await call('card', 'CodeLens', 'Search your code by meaning and by name — locally.',
        hybrid ? 'Captured with Ollama: hybrid semantic + keyword search'
               : 'This capture ran without Ollama, so results are keyword search (BM25). Semantic search turns on when Ollama is available.');
    await settle();
    await shot(3.2);
    await call('card', '');

    // 1. Index
    scene = 'index';
    await call('caption', 'Index the workspace', 'tree-sitter chunks · .gitignore respected · everything stays local');
    const progress = cap.index.progress;
    const steps = [1, Math.floor(progress.length / 3), Math.floor((2 * progress.length) / 3), progress.length];
    for (const k of steps) {
        const p = progress[Math.max(0, k - 1)];
        await call('send', { type: 'indexProgress', processedFiles: p.processed_files, totalFiles: p.total_files,
            processedChunks: p.processed_chunks, pct: (100 * p.processed_files) / p.total_files });
        await settle();
        await shot(0.5);
    }
    const doneText = `Indexed ${complete.processed_files} files in ${(complete.duration_ms / 1000).toFixed(2)}s: `
        + `${complete.stored} updated, ${complete.skipped} unchanged. `
        + (complete.mode === 'hybrid' ? `${complete.embedded_chunks}/${complete.indexed_chunks} chunks embedded - hybrid search.`
            : `${complete.indexed_chunks} chunks, keyword search only (no embeddings yet).`);
    await call('send', { type: 'indexDone', message: doneText });
    await call('status', `CodeLens: ${complete.indexed_chunks} chunks · ${hybrid ? 'hybrid' : 'keyword'}`, 'acme-orders');
    await settle();
    await shot(2.2);

    // 2. Describe it
    scene = 'semantic';
    const sem = scenes.semantic;
    // The badge on each card says how it was found; the caption says it too
    // when this capture had no semantic search.
    await call('caption', 'Describe what the code does', `“${sem.q}”${hybrid ? '' : ' · keyword search in this capture'}`);
    await typeQuery(sem);
    await shot(2.6);

    // 3. Jump to code
    scene = 'jump';
    const top = sem.response.results[0];
    if (cap.files[top.file_path]) {
        await call('caption', 'Click a result to jump to it', `${top.file_path}:${top.start_line} · ${top.match}`);
        await call('openFile', path.basename(top.file_path), cap.files[top.file_path], top.start_line, top.end_line);
        await settle();
        await shot(2.6);
    }

    // 4. Exact symbol
    scene = 'exact';
    const ex = scenes.exact;
    await call('caption', 'Or type a name — in any naming style', 'validateToken · validate_token · ValidateToken');
    await typeQuery(ex);
    await shot(2.6);

    // 5. Filters
    scene = 'filters';
    const fl = scenes.filtered;
    await call('caption', 'Narrow with filters', fl.q);
    await typeQuery(fl);
    await shot(2.8);

    // 6. Explain
    scene = 'explain';
    if (cap.explain) {
        const t = cap.explain.target;
        await call('openFile', path.basename(t.file_path), cap.files[t.file_path] ?? t.chunk_text,
            t.start_line, t.end_line, true);
        const ok = !cap.explain.response._status;
        await call('caption', 'Explain selection', ok ? `local model · ${(cap.explain.wall_ms / 1000).toFixed(1)}s` : 'needs a local chat model');
        await call('explain', ok ? `${t.file_path}:${t.start_line} — explained locally` : 'Explain is unavailable in this capture',
            ok ? cap.explain.response.explanation : cap.explain.response.detail, !ok);
        await settle();
        await shot(3.4);
        await call('explain', '');
    }

    // 7. Find similar
    scene = 'similar';
    if (cap.similar) {
        const src = cap.similar.source;
        await call('openFile', path.basename(src.file_path), cap.files[src.file_path] ?? src.chunk_text, src.start_line, src.end_line, true);
        await call('caption', 'Find similar code', `from ${src.qualified_name} — across languages`);
        await call('type', '');
        // As in the extension: a code-as-query search highlights nothing.
        await call('send', { ...resultsMessage(cap.similar.response, ++seq), terms: [] });
        await settle();
        await shot(3.0);
    }

    // 8. Offline / keyword-only
    scene = 'offline';
    const off = scenes.offline;
    await call('caption', hybrid ? 'Keyword search is always there' : 'No Ollama? Keyword search still answers',
        off.response.warnings?.[0] ? 'and the sidebar says why' : '');
    await typeQuery(off);
    if (cap.files['gateway/ratelimit/limiter.go']) {
        const hit = off.response.results.find((r) => r.file_path === 'gateway/ratelimit/limiter.go');
        if (hit) { await call('openFile', 'limiter.go', cap.files['gateway/ratelimit/limiter.go'], hit.start_line, hit.end_line); }
    }
    await settle();
    await shot(3.0);

    // 9. End card - every number from the capture.
    scene = 'outro';
    await call('caption', '');
    const ms = cap.queries.map((q) => q.response.query_ms).sort((a, b) => a - b);
    const p50 = ms[Math.floor(ms.length / 2)];
    await call('card', 'CodeLens', 'Offline. No telemetry. Your code never leaves the machine.',
        `${complete.processed_files} files · ${complete.indexed_chunks} chunks · indexed in ${complete.duration_ms} ms · median query ${p50} ms`);
    await settle();
    await shot(3.0);
    await call('card', '');

    // -- screenshots: sidebar states in both themes ---------------------------
    const states = async (theme) => {
        await call('init', PANEL_HTML, PANEL_JS, theme, 520);
        await page.setViewportSize({ width: 1400, height: 900 });
        const clip = { x: 52, y: 34, width: 520, height: 900 - 34 - 24 };
        const snap = async (name) => {
            await settle();
            await page.screenshot({ path: path.join(MEDIA, 'screenshots', `${name}-${theme}.png`), clip });
        };
        await call('caption', '');
        await call('send', { type: 'status', state: 'ready', text: `${complete.indexed_chunks} chunks · ${hybrid ? 'hybrid' : 'keyword'}` });
        await call('send', { type: 'suggestions', items: cap.suggest.suggestions });
        await snap('empty');
        await call('type', sem.q); await call('send', resultsMessage(sem.response, ++seq)); await snap('results');
        await call('type', fl.q); await call('send', resultsMessage(fl.response, ++seq)); await snap('filtered');
        if (cap.explain) {
            await call('type', ex.q); await call('send', resultsMessage(ex.response, ++seq));
            const ok = !cap.explain.response._status;
            await page.evaluate((text) => {
                const doc = window.demo.panel().document;
                const box = doc.querySelector('.card .explain');
                if (box) { box.textContent = text; box.classList.remove('hidden'); }
            }, ok ? cap.explain.response.explanation : cap.explain.response.detail);
            await snap('explain');
        }
        await call('send', { type: 'error', message: 'Could not reach the CodeLens backend at http://127.0.0.1:8000 (ECONNREFUSED).' });
        await snap('error');
        await call('type', off.q); await call('send', resultsMessage(off.response, ++seq)); await snap('offline');
    };
    await states('dark');
    await states('light');
    await browser.close();

    // -- encode -----------------------------------------------------------------
    const concat = (list, file) => {
        const lines = [];
        for (const f of list) { lines.push(`file '${f.file}'`, `duration ${f.duration}`); }
        lines.push(`file '${list[list.length - 1].file}'`);  // concat demuxer quirk: repeat the last frame
        fs.writeFileSync(file, lines.join('\n'));
    };
    const ff = (a) => execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', ...a], { stdio: 'inherit' });

    const all = path.join(OUT, 'frames.txt');
    concat(frames, all);
    ff(['-f', 'concat', '-safe', '0', '-i', all, '-vf', 'fps=30,format=yuv420p', '-c:v', 'libx264',
        '-preset', 'veryfast', '-crf', '20', '-movflags', '+faststart', path.join(MEDIA, 'demo.mp4')]);

    const gif = (list, file, width) => {
        const txt = file + '.txt';
        concat(list, txt);
        ff(['-f', 'concat', '-safe', '0', '-i', txt, '-vf',
            `fps=10,scale=${width}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4`,
            file]);
        fs.rmSync(txt);
    };
    gif(frames.filter((f) => !['intro'].includes(f.scene)), path.join(MEDIA, 'demo.gif'), 960);
    for (const name of [...new Set(frames.map((f) => f.scene))].filter((s) => !['intro', 'outro'].includes(s))) {
        gif(frames.filter((f) => f.scene === name), path.join(MEDIA, 'features', `${name}.gif`), 800);
    }

    const seconds = frames.reduce((s, f) => s + f.duration, 0);
    const size = (f) => `${(fs.statSync(f).size / 1048576).toFixed(2)} MB`;
    console.log(`Rendered ${frames.length} frames, ${seconds.toFixed(1)}s from ${path.relative(ROOT, capturePath)} (mode: ${cap.health.mode})`);
    console.log(`media/demo.mp4 ${size(path.join(MEDIA, 'demo.mp4'))}, media/demo.gif ${size(path.join(MEDIA, 'demo.gif'))}`);
}

main().catch((err) => { console.error(err); process.exit(1); });
