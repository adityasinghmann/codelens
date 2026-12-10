/*
 * `vscode:uninstall` hook: remove what CodeLens created in VS Code's global
 * storage - the private Python environment and the indexes.
 *
 * VS Code runs this in a plain Node process, without the extension API, after
 * the extension is uninstalled (on the next restart). So the storage path is
 * reconstructed from VS Code's documented per-platform user-data locations,
 * for each product flavour that may have installed us. Only our own
 * `<publisher>.<name>` directory is ever removed, and failures are ignored:
 * VS Code may already have cleaned it up.
 */
const fs = require('fs');
const os = require('os');
const path = require('path');

const ID = 'adityasinghmann.codelens';
const PRODUCTS = ['Code', 'Code - Insiders', 'VSCodium', 'Cursor'];

function userDataRoots() {
    const home = os.homedir();
    switch (process.platform) {
        case 'win32':
            return PRODUCTS.map((p) => path.join(process.env.APPDATA || path.join(home, 'AppData', 'Roaming'), p));
        case 'darwin':
            return PRODUCTS.map((p) => path.join(home, 'Library', 'Application Support', p));
        default:
            return PRODUCTS.map((p) => path.join(process.env.XDG_CONFIG_HOME || path.join(home, '.config'), p));
    }
}

const candidates = [
    ...userDataRoots().map((r) => path.join(r, 'User', 'globalStorage', ID)),
    // Remote / server installs keep data under ~/.vscode-server.
    path.join(os.homedir(), '.vscode-server', 'data', 'User', 'globalStorage', ID),
];

for (const dir of candidates) {
    if (path.basename(dir) !== ID) { continue; }  // never anything but our own folder
    try {
        if (fs.existsSync(dir)) {
            fs.rmSync(dir, { recursive: true, force: true });
            console.log(`CodeLens: removed ${dir}`);
        }
    } catch (err) {
        console.log(`CodeLens: could not remove ${dir}: ${err.message}`);
    }
}
