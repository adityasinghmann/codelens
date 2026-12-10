/*
 * Clean-machine smoke test (CI: ubuntu, windows, macos).
 *
 *   node extension/test/smoke/run.js codelens.vsix
 *
 * 1. Downloads a fresh VS Code (stable) into .vscode-test/.
 * 2. Installs the PACKAGED .vsix into an empty extensions directory - the
 *    same artifact users get, not the development folder.
 * 3. Opens a copy of demo/sample-repo with an empty user profile.
 * 4. Runs suite/index.js inside that VS Code: the extension must provision
 *    its own Python environment, start the backend, index WITHOUT Ollama and
 *    answer three keyword queries correctly.
 *
 * Needs only Node and a Python 3.10+ on PATH - which is the promise.
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const cp = require('child_process');
const { downloadAndUnzipVSCode, resolveCliArgsFromVSCodeExecutablePath, runTests } = require('@vscode/test-electron');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const PORT = '8123';

async function main() {
    const vsix = path.resolve(process.argv[2] || path.join(ROOT, 'codelens.vsix'));
    if (!fs.existsSync(vsix)) { throw new Error(`No .vsix at ${vsix} - run "npx vsce package" first.`); }

    const vscodeExecutablePath = await downloadAndUnzipVSCode('stable');
    const [cli, ...cliArgs] = resolveCliArgsFromVSCodeExecutablePath(vscodeExecutablePath);

    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'codelens-smoke-'));
    const extensionsDir = path.join(tmp, 'extensions');
    const userDataDir = path.join(tmp, 'user');

    const install = cp.spawnSync(cli, [...cliArgs, '--extensions-dir', extensionsDir, '--install-extension', vsix],
        { stdio: 'inherit', shell: process.platform === 'win32' });
    if (install.status !== 0) { throw new Error(`Installing ${vsix} failed (exit ${install.status}).`); }

    const workspace = path.join(tmp, 'acme-orders');
    fs.cpSync(path.join(ROOT, 'demo', 'sample-repo'), workspace, { recursive: true });
    fs.mkdirSync(path.join(workspace, '.vscode'), { recursive: true });
    fs.writeFileSync(path.join(workspace, '.vscode', 'settings.json'), JSON.stringify({
        'codelens.autoIndex': 'never',     // the suite indexes explicitly
        'codelens.port': Number(PORT),
        'codelens.startupTimeoutSeconds': 120,
    }, null, 2));
    fs.mkdirSync(path.join(userDataDir, 'User'), { recursive: true });
    fs.writeFileSync(path.join(userDataDir, 'User', 'settings.json'), JSON.stringify({
        'security.workspace.trust.enabled': false,
        'workbench.startupEditor': 'none',
        'extensions.autoUpdate': false,
    }, null, 2));

    await runTests({
        vscodeExecutablePath,
        // A do-nothing development extension: the code under test is the
        // installed .vsix, never this folder.
        extensionDevelopmentPath: path.join(__dirname, 'runner'),
        extensionTestsPath: path.join(__dirname, 'suite', 'index.js'),
        launchArgs: [workspace, '--extensions-dir', extensionsDir, '--user-data-dir', userDataDir,
                     '--disable-workspace-trust', '--skip-welcome', '--skip-release-notes'],
        extensionTestsEnv: { CODELENS_SMOKE_PORT: PORT, CODELENS_SMOKE_WORKSPACE: workspace },
    });
}

main().catch((err) => {
    console.error(`Smoke test failed: ${err && err.stack || err}`);
    process.exit(1);
});
