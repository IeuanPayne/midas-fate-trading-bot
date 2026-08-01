import { readSessionCookie, verifySessionToken } from '../../lib/auth';
import {
    appendConfigAuditEntry,
    getDeploymentEnvPath,
    getProjectRoot,
    parseEnvFile,
    readRuntimeState,
    resolveStateDbPath,
    writeRuntimeState,
} from '../../lib/serverRuntime';
import { decryptConfigMap, encryptConfigMap, encryptConfigValue, maskConfigValueForAudit } from '../../lib/configCrypto';
import fs from 'fs';
import path from 'path';

const SEED_MARKER_KEY = 'db_seed_completed';
const UI_CONFIG_KEY = 'ui_config';
const MT5_PROFILES_KEY = 'mt5_account_profiles';

const CONFIG_EXCLUDED_KEYS = new Set([
    'CONFIG_DB_ENCRYPTION_KEY',
    'ADMIN_USERNAME',
    'ADMIN_PASSWORD',
    'UI_AUTH_SECRET',
    'RESTART_COMMAND',
]);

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

function splitCsv(rawValue) {
    return String(rawValue || '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean);
}

function normalizeProfileName(value) {
    return String(value || '').trim();
}

function parseAccountProfiles(rawValue) {
    if (!rawValue) {
        return {};
    }

    try {
        const parsed = JSON.parse(String(rawValue));
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            return {};
        }
        return parsed;
    } catch {
        return {};
    }
}

function sanitizeProfiles(input) {
    const result = {};
    const source = input && typeof input === 'object' && !Array.isArray(input) ? input : {};

    for (const [name, profile] of Object.entries(source)) {
        const profileName = normalizeProfileName(name);
        if (!profileName || !profile || typeof profile !== 'object' || Array.isArray(profile)) {
            continue;
        }

        result[profileName] = {
            login: String(profile.login || '').trim(),
            password: String(profile.password || ''),
            server: String(profile.server || '').trim(),
            terminal_path: String(profile.terminal_path || ''),
        };
    }

    return result;
}

function buildUiConfigSeed(envValues) {
    const result = {};
    for (const [key, value] of Object.entries(envValues || {})) {
        if (CONFIG_EXCLUDED_KEYS.has(key)) {
            continue;
        }
        const text = String(value ?? '').trim();
        if (!text) {
            continue;
        }
        result[key] = text;
    }
    return result;
}

function buildEffectiveEnvValues(projectRoot, primaryEnvPath) {
    const primary = parseEnvFile(primaryEnvPath);
    const fallbackPath = path.join(projectRoot, '.env');
    const fallback = fs.existsSync(fallbackPath) ? parseEnvFile(fallbackPath) : {};
    const runtime = process.env || {};

    const runtimeConfigKeys = Object.keys(runtime).filter((key) => /^(MT5_|TV_|MAX_|EMA\d?_?|SESSION|BINANCE_|ALLOW_|ALERT_|TWILIO_|PIP_|MODELED_)/.test(key));
    const keys = new Set([...Object.keys(primary), ...Object.keys(fallback), ...runtimeConfigKeys]);
    const merged = {};

    for (const key of keys) {
        const fromPrimary = String(primary[key] ?? '').trim();
        const fromFallback = String(fallback[key] ?? '').trim();
        const fromRuntime = String(runtime[key] ?? '').trim();
        const value = fromPrimary || fromFallback || fromRuntime;
        if (value) {
            merged[key] = value;
        }
    }

    return merged;
}

function buildMt5ProfilesSeed(envValues) {
    const profiles = sanitizeProfiles(parseAccountProfiles(envValues.MT5_ACCOUNT_PROFILES));
    const encryptedProfiles = {};

    for (const [name, profile] of Object.entries(profiles)) {
        encryptedProfiles[name] = {
            ...profile,
            password: profile.password ? encryptConfigValue(profile.password) : '',
        };
    }

    return {
        profiles: encryptedProfiles,
        accounts: splitCsv(envValues.MT5_ACCOUNTS),
        defaultAccount: normalizeProfileName(envValues.MT5_DEFAULT_ACCOUNT || ''),
        selectedAccount: normalizeProfileName(envValues.MT5_ACCOUNT || ''),
        updatedAt: new Date().toISOString(),
    };
}

function buildAuditSummary(values) {
    const summary = {};
    const changedKeys = Object.keys(values || {}).sort((left, right) => left.localeCompare(right));

    changedKeys.forEach((key) => {
        summary[key] = {
            old: '',
            new: maskConfigValueForAudit(key, values[key]),
            sensitive: maskConfigValueForAudit(key, 'x') === '[REDACTED]',
        };
    });

    return { changedKeys, summary };
}

function buildSeedPreview(stateDbPath, envValues) {
    const uiConfigSeed = buildUiConfigSeed(envValues);
    const existingEncryptedConfig = readRuntimeState(stateDbPath, UI_CONFIG_KEY);
    const existingConfig = decryptConfigMap(existingEncryptedConfig);
    const existingConfigObj = existingConfig && typeof existingConfig === 'object' ? existingConfig : {};

    const upsertKeys = Object.keys(uiConfigSeed).filter((key) => String(existingConfigObj[key] ?? '') !== String(uiConfigSeed[key] ?? ''));
    const unchangedKeys = Object.keys(uiConfigSeed).filter((key) => String(existingConfigObj[key] ?? '') === String(uiConfigSeed[key] ?? ''));

    const mt5ProfilesSeed = buildMt5ProfilesSeed(envValues);
    const existingMt5Profiles = readRuntimeState(stateDbPath, MT5_PROFILES_KEY);
    const existingProfileCount = existingMt5Profiles
        && typeof existingMt5Profiles === 'object'
        && existingMt5Profiles.profiles
        && typeof existingMt5Profiles.profiles === 'object'
        ? Object.keys(existingMt5Profiles.profiles).length
        : 0;

    return {
        source: {
            uiConfigKeysFromSeed: Object.keys(uiConfigSeed).length,
            mt5ProfilesFromSeed: Object.keys(mt5ProfilesSeed.profiles || {}).length,
            mt5AccountsFromSeed: Array.isArray(mt5ProfilesSeed.accounts) ? mt5ProfilesSeed.accounts.length : 0,
        },
        db: {
            existingUiConfigKeys: Object.keys(existingConfigObj).length,
            existingMt5Profiles: existingProfileCount,
        },
        changes: {
            uiConfigKeysToUpsert: upsertKeys.length,
            uiConfigKeysUnchanged: unchangedKeys.length,
            sampleUpsertKeys: upsertKeys.slice(0, 25),
        },
    };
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

    const force = String(req.query.force || '').toLowerCase() === 'true';

    try {
        const envPath = getDeploymentEnvPath();
        const projectRoot = getProjectRoot();
        const envValues = buildEffectiveEnvValues(projectRoot, envPath);
        const stateDbPath = resolveStateDbPath(envValues, projectRoot);

        if (req.method === 'GET') {
            const preview = buildSeedPreview(stateDbPath, envValues);
            res.status(200).json({
                message: 'Seed preview generated.',
                stateDbPath,
                preview,
            });
            return;
        }

        const seedMarker = readRuntimeState(stateDbPath, SEED_MARKER_KEY);
        if (!force && seedMarker && typeof seedMarker === 'object' && seedMarker.completed === true) {
            res.status(409).json({
                message: 'Seed already completed. Use ?force=true to seed again intentionally.',
                seededAt: seedMarker.seededAt || null,
                seededBy: seedMarker.seededBy || null,
            });
            return;
        }

        const uiConfigSeed = buildUiConfigSeed(envValues);
        const existingEncryptedConfig = readRuntimeState(stateDbPath, UI_CONFIG_KEY);
        const existingConfig = decryptConfigMap(existingEncryptedConfig);
        const mergedConfig = {
            ...(existingConfig && typeof existingConfig === 'object' ? existingConfig : {}),
            ...uiConfigSeed,
        };
        const encryptedConfig = encryptConfigMap(mergedConfig);
        const mt5ProfilesSeed = buildMt5ProfilesSeed(envValues);
        const existingMt5Profiles = readRuntimeState(stateDbPath, MT5_PROFILES_KEY);

        const hasSeedProfiles = Object.keys(mt5ProfilesSeed.profiles || {}).length > 0;
        const hasExistingProfiles = existingMt5Profiles
            && typeof existingMt5Profiles === 'object'
            && existingMt5Profiles.profiles
            && typeof existingMt5Profiles.profiles === 'object'
            && Object.keys(existingMt5Profiles.profiles).length > 0;

        const finalMt5ProfilesSeed = hasSeedProfiles
            ? mt5ProfilesSeed
            : (hasExistingProfiles ? existingMt5Profiles : mt5ProfilesSeed);

        writeRuntimeState(stateDbPath, UI_CONFIG_KEY, encryptedConfig);
        writeRuntimeState(stateDbPath, MT5_PROFILES_KEY, finalMt5ProfilesSeed);
        writeRuntimeState(stateDbPath, SEED_MARKER_KEY, {
            completed: true,
            seededAt: new Date().toISOString(),
            seededBy: auth.session.username,
            source: 'ui.seed-config-from-env',
        });

        const { changedKeys, summary } = buildAuditSummary(uiConfigSeed);
        appendConfigAuditEntry(stateDbPath, {
            changedAt: new Date().toISOString(),
            changedBy: auth.session.username,
            source: force ? 'ui.seed-config-from-env.force' : 'ui.seed-config-from-env',
            changedKeys,
            payload: summary,
        });

        res.status(200).json({
            message: 'Database seed from env completed.',
            stateDbPath,
            seeded: {
                uiConfigKeys: Object.keys(mergedConfig).length,
                uiConfigKeysFromSeed: Object.keys(uiConfigSeed).length,
                mt5Profiles: Object.keys(finalMt5ProfilesSeed.profiles || {}).length,
                mt5Accounts: Array.isArray(finalMt5ProfilesSeed.accounts) ? finalMt5ProfilesSeed.accounts.length : 0,
            },
            forced: force,
        });
    } catch (error) {
        res.status(500).json({ message: error.message || 'Failed to seed database from env.' });
    }
}
