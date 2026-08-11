import fs from 'fs';

import { loadUsers, saveUsers } from '../../lib/userStore.js';
import { getDeploymentEnvPath, parseEnvFile } from '../../lib/serverRuntime.js';

function badRequest(res, message) {
    res.status(400).json({ message });
}

function splitCsv(rawValue) {
    return String(rawValue || '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean);
}

function mergeUnique(values) {
    const seen = new Set();
    const result = [];

    values.forEach((value) => {
        const text = String(value || '').trim();
        if (!text) {
            return;
        }
        const key = text.toLowerCase();
        if (seen.has(key)) {
            return;
        }
        seen.add(key);
        result.push(text);
    });

    return result;
}

function readEnvLines(envPath) {
    return fs.existsSync(envPath) ? fs.readFileSync(envPath, 'utf8').split(/\r?\n/) : [];
}

function writeEnvValues(envPath, updates) {
    const lines = readEnvLines(envPath);
    const keys = Object.keys(updates);
    const nextLines = lines.slice();

    keys.forEach((key) => {
        let found = false;
        for (let index = 0; index < nextLines.length; index += 1) {
            const line = nextLines[index];
            if (!line || line.trimStart().startsWith('#')) {
                continue;
            }
            const sep = line.indexOf('=');
            if (sep <= 0) {
                continue;
            }
            const existingKey = line.slice(0, sep).trim();
            if (existingKey !== key) {
                continue;
            }
            nextLines[index] = `${key}=${updates[key]}`;
            found = true;
            break;
        }
        if (!found) {
            nextLines.push(`${key}=${updates[key]}`);
        }
    });

    fs.writeFileSync(envPath, `${nextLines.join('\n').replace(/\n*$/, '\n')}`, 'utf8');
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

function normalizeProfileName(value) {
    return String(value || '').trim();
}

function parseCsvItems(value) {
    if (Array.isArray(value)) {
        return value.map((item) => String(item || '').trim()).filter(Boolean);
    }
    return String(value || '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean);
}

function parseMagicFilter(value) {
    return parseCsvItems(value)
        .map((item) => Number.parseInt(item, 10))
        .filter((item) => Number.isFinite(item));
}

function parseJsonMap(value) {
    if (!value) {
        return {};
    }
    if (value && typeof value === 'object' && !Array.isArray(value)) {
        return value;
    }
    try {
        const parsed = JSON.parse(String(value));
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            return {};
        }
        return parsed;
    } catch {
        return {};
    }
}

function normalizeBoolean(value, defaultValue = false) {
    if (typeof value === 'boolean') {
        return value;
    }
    if (typeof value === 'string') {
        const normalized = value.trim().toLowerCase();
        if (!normalized) {
            return defaultValue;
        }
        return ['1', 'true', 'yes', 'on'].includes(normalized);
    }
    if (typeof value === 'number') {
        return Boolean(value);
    }
    return defaultValue;
}

function normalizeNumber(value, defaultValue = 0) {
    const parsed = Number.parseFloat(String(value ?? ''));
    return Number.isFinite(parsed) ? parsed : defaultValue;
}

function serializeProfile(name, profile) {
    const allowedSymbols = Array.isArray(profile.allowed_symbols) ? profile.allowed_symbols : parseCsvItems(profile.allowed_symbols);
    const magicFilter = Array.isArray(profile.magic_filter) ? profile.magic_filter : parseMagicFilter(profile.magic_filter);
    const symbolMap = parseJsonMap(profile.symbol_map);
    return {
        name,
        login: String(profile.login || ''),
        server: String(profile.server || ''),
        terminalPath: String(profile.terminal_path || ''),
        hasPassword: Boolean(String(profile.password || '')),
        role: String(profile.role || '').trim() || 'follower',
        enabled: normalizeBoolean(profile.enabled, true),
        sourceAccount: String(profile.source_account || '').trim(),
        riskMode: String(profile.risk_mode || '').trim() || 'risk_pct',
        riskPct: normalizeNumber(profile.risk_pct, 1.0),
        fixedLot: normalizeNumber(profile.fixed_lot, 0.0),
        multiplier: normalizeNumber(profile.multiplier, 1.0),
        syncSl: normalizeBoolean(profile.sync_sl, true),
        syncTp: normalizeBoolean(profile.sync_tp, true),
        syncClose: normalizeBoolean(profile.sync_close, true),
        allowedSymbols: allowedSymbols.join(','),
        magicFilter: magicFilter.join(','),
        commentFilter: String(profile.comment_filter || ''),
        copyManualTrades: normalizeBoolean(profile.copy_manual_trades, true),
        symbolMapText: JSON.stringify(symbolMap),
    };
}

function buildProfileFromBody(body, existingProfile = {}) {
    const role = String(body.role || existingProfile.role || 'follower').trim().toLowerCase() === 'master' ? 'master' : 'follower';
    const nextProfile = {
        ...existingProfile,
        login: String(body.login || '').trim(),
        password: typeof body.password === 'string' && body.password !== '' ? body.password : String(existingProfile.password || ''),
        server: String(body.server || '').trim(),
        terminal_path: String(body.terminalPath || '').trim(),
        role,
        enabled: normalizeBoolean(body.enabled, normalizeBoolean(existingProfile.enabled, true)),
        source_account: role === 'follower' ? String(body.sourceAccount || '').trim() : '',
        risk_mode: role === 'follower' ? String(body.riskMode || existingProfile.risk_mode || 'risk_pct').trim() || 'risk_pct' : '',
        risk_pct: role === 'follower' ? normalizeNumber(body.riskPct, normalizeNumber(existingProfile.risk_pct, 1.0)) : 0,
        fixed_lot: role === 'follower' ? normalizeNumber(body.fixedLot, normalizeNumber(existingProfile.fixed_lot, 0.0)) : 0,
        multiplier: role === 'follower' ? normalizeNumber(body.multiplier, normalizeNumber(existingProfile.multiplier, 1.0)) : 1.0,
        sync_sl: role === 'follower' ? normalizeBoolean(body.syncSl, normalizeBoolean(existingProfile.sync_sl, true)) : false,
        sync_tp: role === 'follower' ? normalizeBoolean(body.syncTp, normalizeBoolean(existingProfile.sync_tp, true)) : false,
        sync_close: role === 'follower' ? normalizeBoolean(body.syncClose, normalizeBoolean(existingProfile.sync_close, true)) : false,
        allowed_symbols: role === 'master' ? parseCsvItems(body.allowedSymbols || existingProfile.allowed_symbols) : [],
        magic_filter: role === 'master' ? parseMagicFilter(body.magicFilter || existingProfile.magic_filter) : [],
        comment_filter: role === 'master' ? String(body.commentFilter || existingProfile.comment_filter || '').trim() : '',
        copy_manual_trades: role === 'master' ? normalizeBoolean(body.copyManualTrades, normalizeBoolean(existingProfile.copy_manual_trades, true)) : false,
        symbol_map: role === 'follower' ? parseJsonMap(body.symbolMapText || existingProfile.symbol_map) : {},
    };
    return nextProfile;
}

function getProfilesFromEnv() {
    const envPath = getDeploymentEnvPath();
    const envValues = parseEnvFile(envPath);
    const profiles = parseAccountProfiles(envValues.MT5_ACCOUNT_PROFILES);
    const accountOptions = mergeUnique([
        envValues.MT5_DEFAULT_ACCOUNT,
        envValues.MT5_ACCOUNT,
        ...splitCsv(envValues.MT5_ACCOUNTS),
        ...Object.keys(profiles),
        ...loadUsers().map((user) => user.mt5Account),
    ]);

    const list = Object.entries(profiles)
        .filter(([name, profile]) => name && profile && typeof profile === 'object' && !Array.isArray(profile))
        .map(([name, profile]) => serializeProfile(name, profile))
        .sort((left, right) => left.name.localeCompare(right.name));

    return {
        envPath,
        envValues,
        profiles,
        accountOptions,
        list,
    };
}

function persistProfilesAndAccounts(envPath, envValues, profiles, options = {}) {
    const excluded = new Set(
        (options.excludeAccounts || []).map((value) => String(value || '').trim().toLowerCase()).filter(Boolean),
    );
    const currentAccounts = splitCsv(envValues.MT5_ACCOUNTS).filter(
        (value) => !excluded.has(String(value || '').trim().toLowerCase()),
    );

    const accountOptions = mergeUnique([
        envValues.MT5_DEFAULT_ACCOUNT,
        envValues.MT5_ACCOUNT,
        ...currentAccounts,
        ...Object.keys(profiles),
        ...loadUsers().map((user) => user.mt5Account),
    ]);

    writeEnvValues(envPath, {
        MT5_ACCOUNT_PROFILES: JSON.stringify(profiles),
        MT5_ACCOUNTS: accountOptions.join(','),
    });

    return accountOptions;
}

export default function handler(req, res) {
    if (req.method === 'GET') {
        try {
            const { list, accountOptions } = getProfilesFromEnv();
            res.status(200).json({ accounts: list, accountOptions });
        } catch (error) {
            badRequest(res, error.message || 'Unable to load MT5 account profiles.');
        }
        return;
    }

    if (req.method === 'POST') {
        try {
            const { envPath, envValues, profiles } = getProfilesFromEnv();
            const body = req.body || {};
            const name = normalizeProfileName(body.name);
            const login = String(body.login || '').trim();
            const password = String(body.password || '');
            const server = String(body.server || '').trim();
            const terminalPath = String(body.terminalPath || '').trim();

            if (!name || !login || !password || !server) {
                badRequest(res, 'name, login, password, and server are required');
                return;
            }

            if (Object.prototype.hasOwnProperty.call(profiles, name)) {
                badRequest(res, 'account profile already exists');
                return;
            }

            profiles[name] = buildProfileFromBody({ ...body, terminalPath, password, login, server }, { password: '' });

            const accountOptions = persistProfilesAndAccounts(envPath, envValues, profiles);
            res.status(201).json({
                message: 'MT5 account profile created.',
                account: serializeProfile(name, profiles[name]),
                accountOptions,
            });
        } catch (error) {
            badRequest(res, error.message || 'Unable to create MT5 account profile.');
        }
        return;
    }

    if (req.method === 'PATCH') {
        try {
            const { envPath, envValues, profiles } = getProfilesFromEnv();
            const body = req.body || {};
            const name = normalizeProfileName(body.name);
            const nextName = normalizeProfileName(body.nextName || name);
            const login = String(body.login || '').trim();
            const server = String(body.server || '').trim();
            const terminalPath = String(body.terminalPath || '').trim();
            const password = typeof body.password === 'string' ? body.password : null;

            if (!name) {
                badRequest(res, 'name is required');
                return;
            }
            if (!Object.prototype.hasOwnProperty.call(profiles, name)) {
                badRequest(res, 'account profile not found');
                return;
            }
            if (!nextName || !login || !server) {
                badRequest(res, 'nextName, login, and server are required');
                return;
            }
            if (nextName !== name && Object.prototype.hasOwnProperty.call(profiles, nextName)) {
                badRequest(res, 'target account profile already exists');
                return;
            }

            const existing = profiles[name] || {};
            const nextProfile = buildProfileFromBody(
                { ...body, password, login, server, terminalPath },
                existing,
            );

            if (!nextProfile.password) {
                badRequest(res, 'password is required');
                return;
            }

            delete profiles[name];
            profiles[nextName] = nextProfile;

            const users = loadUsers();
            let linkedUsersUpdated = false;
            users
                .filter((user) => String(user.mt5Account || '').trim() === name)
                .forEach((user) => {
                    user.mt5Account = nextName;
                    linkedUsersUpdated = true;
                });
            if (linkedUsersUpdated) {
                saveUsers(users);
            }

            const accountOptions = persistProfilesAndAccounts(envPath, envValues, profiles, { excludeAccounts: [name] });
            res.status(200).json({
                message: 'MT5 account profile updated.',
                account: serializeProfile(nextName, profiles[nextName]),
                accountOptions,
            });
        } catch (error) {
            badRequest(res, error.message || 'Unable to update MT5 account profile.');
        }
        return;
    }

    if (req.method === 'DELETE') {
        try {
            const { envPath, envValues, profiles } = getProfilesFromEnv();
            const body = req.body || {};
            const name = normalizeProfileName(req.query.name || body.name || '');
            if (!name) {
                badRequest(res, 'name is required');
                return;
            }
            if (!Object.prototype.hasOwnProperty.call(profiles, name)) {
                badRequest(res, 'account profile not found');
                return;
            }

            const linkedUsers = loadUsers().filter((user) => String(user.mt5Account || '').trim() === name);
            if (linkedUsers.length > 0) {
                badRequest(res, `account is linked to ${linkedUsers.length} user(s); reassign users first`);
                return;
            }

            delete profiles[name];
            const accountOptions = persistProfilesAndAccounts(envPath, envValues, profiles, { excludeAccounts: [name] });
            res.status(200).json({ message: 'MT5 account profile deleted.', accountOptions });
        } catch (error) {
            badRequest(res, error.message || 'Unable to delete MT5 account profile.');
        }
        return;
    }

    res.status(405).json({ message: 'Method not allowed' });
}
