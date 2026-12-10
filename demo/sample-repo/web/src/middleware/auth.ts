import { validateToken } from '../api/auth';

type Req = { headers: Record<string, string | undefined>; user?: unknown };
type Res = { status: (code: number) => { json: (body: unknown) => void } };
type Next = () => void;

/** Express-style middleware for the dev server: 401 unless a valid bearer token is sent. */
export function requireAuth(req: Req, res: Res, next: Next) {
    const header = req.headers['authorization'] ?? '';
    const token = header.startsWith('Bearer ') ? header.slice(7) : null;
    if (!validateToken(token)) {
        res.status(401).json({ error: 'unauthorized' });
        return;
    }
    next();
}
