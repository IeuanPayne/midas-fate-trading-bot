import { readSessionCookie, verifySessionToken } from '../../lib/auth';
import {
    appendConfigAuditEntry,
    getDeploymentEnvPath,
    getProjectRoot,
    parseEnvFile,
    readPythonRuntimeConfig,
    readRuntimeConfigSnapshot,
    readRuntimeState,
    resolveStateDbPath,
    writeRuntimeState,
} from '../../lib/serverRuntime';
import { decryptConfigMap, encryptConfigMap, maskConfigValueForAudit } from '../../lib/configCrypto';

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

    return { ok: true, session };
}

function buildChangeSummary(previousValues, nextValues) {
    const changedKeys = [];
    const summary = {};
    const keys = new Set([...Object.keys(previousValues || {}), ...Object.keys(nextValues || {})]);

    for (const key of keys) {
        const oldValue = String(previousValues?.[key] ?? '');
        const newValue = String(nextValues?.[key] ?? '');
        if (oldValue === newValue) {
            continue;
        }

        changedKeys.push(key);
        summary[key] = {
            old: maskConfigValueForAudit(key, oldValue),
            new: maskConfigValueForAudit(key, newValue),
            sensitive: maskConfigValueForAudit(key, 'x') === '[REDACTED]',
        };
    }

    changedKeys.sort((left, right) => left.localeCompare(right));
    return { changedKeys, summary };
}

function isValidJsonObjectText(value) {
    const text = String(value ?? '').trim();
    if (!text) {
        return true;
    }

    try {
        const parsed = JSON.parse(text);
        return Boolean(parsed && typeof parsed === 'object' && !Array.isArray(parsed));
    } catch {
        return false;
    }
}

export default async function handler(req, res) {
    if (req.method !== 'POST' && req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const auth = await requireAdmin(req);
    if (!auth.ok) {
        res.status(auth.status).json({ message: auth.message });
        return;
    }

    const envPath = getDeploymentEnvPath();
    const projectRoot = getProjectRoot();
    const values = parseEnvFile(envPath);
    const stateDbPath = resolveStateDbPath(values, projectRoot);

    if (req.method === 'GET') {
        const pythonRuntimeConfig = readPythonRuntimeConfig(envPath);
        const dbConfigRaw = readRuntimeState(stateDbPath, 'ui_config');
        const dbConfig = decryptConfigMap(dbConfigRaw);
        const runtimeConfig = Object.keys(pythonRuntimeConfig).length > 0
            ? pythonRuntimeConfig
            : readRuntimeConfigSnapshot(stateDbPath);
        const mergedValues = {
            ...(runtimeConfig && typeof runtimeConfig === 'object' ? runtimeConfig : {}),
            ...(dbConfig && typeof dbConfig === 'object' ? dbConfig : {}),
        };
        res.status(200).json({ values: mergedValues });
        return;
    }

    const incoming = req.body && typeof req.body === 'object' && !Array.isArray(req.body) ? req.body : {};
    const normalized = Object.fromEntries(
        Object.entries(incoming)
            .filter(([key]) => typeof key === 'string' && key.trim())
            .map(([key, value]) => [key, value == null ? '' : String(value)]),
    );

    if (!isValidJsonObjectText(normalized.TV_SYMBOL_OVERRIDES)) {
        res.status(400).json({ message: 'TV_SYMBOL_OVERRIDES must be valid JSON object text.' });
        return;
    }

    try {
        const previousEncrypted = readRuntimeState(stateDbPath, 'ui_config');
        const previousPlain = decryptConfigMap(previousEncrypted);
        const nextEncrypted = encryptConfigMap(normalized);
        writeRuntimeState(stateDbPath, 'ui_config', nextEncrypted);

        const { changedKeys, summary } = buildChangeSummary(previousPlain, normalized);
        if (changedKeys.length > 0) {
            appendConfigAuditEntry(stateDbPath, {
                changedAt: new Date().toISOString(),
                changedBy: auth.session.username,
                source: 'ui.config',
                changedKeys,
                payload: summary,
            });
        }

        res.status(200).json({ message: 'Configuration saved to database. Restart the bot to apply updates.', changedKeys });
    } catch (error) {
        res.status(500).json({ message: error.message || 'Failed to save configuration to database.' });
    }
}
