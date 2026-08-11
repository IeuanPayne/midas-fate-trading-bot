import { readSessionCookie, verifySessionToken } from '../../lib/auth.js';
import { loadUsers } from '../../lib/userStore.js';
import {
    buildRuntimeSnapshot,
    getDeploymentEnvPath,
    getProjectRoot,
    parseEnvFile,
    resolveMainMt5Account,
} from '../../lib/serverRuntime';

import path from 'path';

function resolveStateDbPath(envMap) {
    const projectRoot = getProjectRoot();
    const raw = String(envMap.MT5_STATE_FILE || 'mt5_trading_state.db').trim();
    if (!raw) {
        return path.join(projectRoot, 'mt5_trading_state.db');
    }
    if (path.isAbsolute(raw)) {
        return raw;
    }
    return path.join(projectRoot, raw);
}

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
            const envMap = parseEnvFile(getDeploymentEnvPath());
            assignedAccount = resolveMainMt5Account(envMap, resolveStateDbPath(envMap));
        }
        const snapshot = buildRuntimeSnapshot({ mt5Account: assignedAccount });
        res.status(200).json(snapshot);
    } catch (error) {
        res.status(500).json({ message: error.message || 'Unable to load runtime status.' });
    }
}
