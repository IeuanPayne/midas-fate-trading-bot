import { clearSessionCookie, shouldUseSecureCookie } from '../../lib/auth.js';

export default function handler(req, res) {
    if (req.method !== 'POST') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    res.setHeader('Set-Cookie', clearSessionCookie({ secure: shouldUseSecureCookie(req) }));
    res.status(200).json({ message: 'Logged out.' });
}
