import { buildSessionCookie, createSessionToken, shouldUseSecureCookie } from '../../lib/auth.js';
import { authenticateUserCredentials } from '../../lib/authServer.js';

export default async function handler(req, res) {
    if (req.method !== 'POST') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    try {
        const body = req.body || {};
        const session = await authenticateUserCredentials(body.username, body.password);
        if (!session) {
            res.status(401).json({ message: 'Invalid username or password.' });
            return;
        }

        const token = await createSessionToken(session);
        res.setHeader('Set-Cookie', buildSessionCookie(token, { secure: shouldUseSecureCookie(req) }));
        res.status(200).json({ message: 'Logged in.', user: { username: session.username, role: session.role } });
    } catch (error) {
        res.status(500).json({ message: error.message || 'Unable to log in.' });
    }
}
