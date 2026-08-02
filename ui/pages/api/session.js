import { readSessionCookie, verifySessionToken } from '../../lib/auth.js';
import { loadUsers } from '../../lib/userStore.js';
import { getDeploymentEnvPath, parseEnvFile, resolveMainMt5Account } from '../../lib/serverRuntime.js';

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
        let assignedAccount = String(matchedUser?.mt5Account || '').trim();
        const defaultAdminUsername = String(process.env.ADMIN_USERNAME || 'admin').trim().toLowerCase();
        if (!assignedAccount && session.role === 'admin' && session.username.toLowerCase() === defaultAdminUsername) {
            assignedAccount = resolveMainMt5Account(parseEnvFile(getDeploymentEnvPath()));
        }
        res.status(200).json({
            user: {
                username: session.username,
                role: session.role,
                mt5Account: assignedAccount,
            },
        });
    } catch (error) {
        res.status(500).json({ message: error.message || 'Unable to read session.' });
    }
}
