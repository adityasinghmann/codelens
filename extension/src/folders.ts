/**
 * Multi-root workspace logic.
 *
 * Each workspace folder is its own repository with its own index. Searches
 * target either the folder of the active editor (the default - usually what
 * "this project" means) or every folder. Kept free of `vscode` so it can be
 * tested directly.
 */
import * as path from 'path';

export interface FolderLike {
    name: string;
    fsPath: string;
}

export type SearchScope = 'activeFolder' | 'allFolders';

function pathFor(platform: string): typeof path.posix {
    return platform === 'win32' ? path.win32 : path.posix;
}

function norm(p: string, platform: string): string {
    const resolved = pathFor(platform).resolve(p);
    return platform === 'win32' ? resolved.toLowerCase() : resolved;
}

/** The workspace folder containing `filePath`, preferring the deepest. */
export function folderFor(
    folders: readonly FolderLike[], filePath: string, platform: string = process.platform,
): FolderLike | undefined {
    const P = pathFor(platform);
    const target = norm(filePath, platform);
    let best: FolderLike | undefined;
    for (const folder of folders) {
        const root = norm(folder.fsPath, platform);
        const rel = P.relative(root, target);
        const inside = rel === '' || (!rel.startsWith('..') && !P.isAbsolute(rel));
        if (inside && (!best || root.length > norm(best.fsPath, platform).length)) {
            best = folder;
        }
    }
    return best;
}

/**
 * Which folders a search should cover.
 *
 * activeFolder: the active editor's folder, else the first folder.
 * allFolders:   every folder, in workspace order.
 */
export function targetFolders(
    folders: readonly FolderLike[], scope: SearchScope, activeFile?: string,
    platform: string = process.platform,
): FolderLike[] {
    if (folders.length === 0) { return []; }
    if (scope === 'allFolders') { return [...folders]; }
    const active = activeFile ? folderFor(folders, activeFile, platform) : undefined;
    return [active ?? folders[0]];
}

/**
 * Merge per-folder results into one list, best first.
 *
 * rank_score is a reciprocal-rank fusion score: it depends only on positions
 * within each folder's own lists, so it is comparable across folders in a way
 * raw BM25 or cosine values are not. Results without one (filter listings)
 * keep folder order.
 */
export function mergeFolderResults<T extends { rank_score: number | null }>(
    perFolder: { folder: FolderLike; results: T[] }[], topK: number,
): (T & { folder: string; folder_path: string })[] {
    const tagged = perFolder.flatMap(({ folder, results }) =>
        results.map((r, i) => ({ ...r, folder: folder.name, folder_path: folder.fsPath, _i: i })));
    tagged.sort((a, b) => {
        const ra = a.rank_score ?? -1;
        const rb = b.rank_score ?? -1;
        return rb - ra || a._i - b._i;
    });
    return tagged.slice(0, topK).map(({ _i, ...rest }) => rest as T & { folder: string; folder_path: string });
}
