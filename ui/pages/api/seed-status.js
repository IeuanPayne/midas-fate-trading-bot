import { readSessionCookie, verifySessionToken } from '../../lib/auth';
import {
    getDeploymentEnvPath,
    getProjectRoot,
    parseEnvFile,
    readRuntimeState,
    resolveStateDbPath,
} from '../../lib/serverRuntime';

const SEED_MARKER_KEY = 'db_seed_completed';

async function requireAdmin(req) {
    const token = readSessionCookie({
        cookies: {
            get: (name) => ({ value: req.cookies?.[name] || '' }),
        },
    });

    const session = await verifySessionToken(token);
    if (!session) {
        return { ok: false, status: 401, message: 'Authentication required.' };
    }
    if (session.role !== 'admin') {
        return { ok: false, status: 403, message: 'Admin access required.' };
    }

    return { ok: true };
}

export default async function handler(req, res) {
    if (req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const auth = await requireAdmin(req);
    if (!auth.ok) {
        res.status(auth.status).json({ message: auth.message });
        return;
    }

    try {
        const envPath = getDeploymentEnvPath();
        const envValues = parseEnvFile(envPath);
        const stateDbPath = resolveStateDbPath(envValues, getProjectRoot());
        const marker = readRuntimeState(stateDbPath, SEED_MARKER_KEY);

        const completed = Boolean(marker && typeof marker === 'object' && marker.completed === true);
        res.status(200).json({
            completed,
            seededAt: completed ? String(marker.seededAt || '') : '',
            seededBy: completed ? String(marker.seededBy || '') : '',
            source: completed ? String(marker.source || '') : '',
            stateDbPath,
        });
    } catch (error) {
        res.status(500).json({ message: error.message || 'Unable to load seed status.' });
    }
}
