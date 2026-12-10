import { validateToken } from '../src/api/auth';

test('validateToken rejects garbage', () => {
    expect(validateToken('not-a-token')).toBe(false);
    expect(validateToken(null)).toBe(false);
});
