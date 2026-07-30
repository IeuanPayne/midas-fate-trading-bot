import { readSessionCookie, verifySessionToken } from '../../lib/auth.js';
import { loadUsers } from '../../lib/userStore.js';

export default async function handler(req, res) {
    if (req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    try {
        const token = readSessionCookie({
            cookies: {
                get: (name) => ({ value: req.cookies?.[name] || '' }),
            },
        });
        const session = await verifySessionToken(token);
        if (!session) {
            res.status(401).json({ message: 'Not authenticated.' });
            return;
        }

        const matchedUser = loadUsers().find((user) => user.username.toLowerCase() === session.username.toLowerCase());
        res.status(200).json({
            user: {
                username: session.username,
                role: session.role,
                mt5Account: matchedUser?.mt5Account || '',
            },
        });
    } catch (error) {
        res.status(500).json({ message: error.message || 'Unable to read session.' });
    }
}
