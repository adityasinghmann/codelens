/**
 * `npm run demo`: capture real results, then render every demo asset.
 *
 * Uses the Python on PATH (or $PYTHON) with the backend's dependencies
 * installed - the project .venv from ./setup.sh is picked up automatically.
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const venv = process.platform === 'win32' ? path.join(ROOT, '.venv', 'Scripts', 'python.exe')
    : path.join(ROOT, '.venv', 'bin', 'python');
const python = process.env.PYTHON || (fs.existsSync(venv) ? venv : (process.platform === 'win32' ? 'python' : 'python3'));

execFileSync(python, [path.join(ROOT, 'demo', 'capture.py')], { stdio: 'inherit', cwd: ROOT });
execFileSync(process.execPath, [path.join(ROOT, 'demo', 'render', 'render.mjs')], { stdio: 'inherit', cwd: ROOT });
