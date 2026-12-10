/** Client-side session handling. */

export interface Session {
    token: string;
    expiresAt: number;
}

/** Decode a JWT's payload without verifying it (the server verifies). */
export function decodeToken(token: string): Record<string, unknown> {
    const [, payload] = token.split('.');
    return JSON.parse(atob(payload.replace(/-/g, '+').replace(/_/g, '/')));
}

/** Is this token well-formed and not yet expired? Used before every API call. */
export function validateToken(token: string | null, now = Date.now()): boolean {
    if (!token || token.split('.').length !== 3) { return false; }
    try {
        const claims = decodeToken(token);
        return typeof claims.exp === 'number' && claims.exp * 1000 > now;
    } catch {
        return false;
    }
}

/** Swap an expiring session for a fresh one. */
export async function refreshSession(session: Session, baseUrl: string): Promise<Session> {
    const res = await fetch(`${baseUrl}/auth/refresh`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${session.token}` },
    });
    if (!res.ok) { throw new Error('session expired, please sign in again'); }
    return res.json();
}
