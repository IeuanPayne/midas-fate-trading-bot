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
        .map(([name, profile]) => ({
            name,
            login: String(profile.login || ''),
            server: String(profile.server || ''),
            terminalPath: String(profile.terminal_path || ''),
            hasPassword: Boolean(String(profile.password || '')),
        }))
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

            profiles[name] = {
                login,
                password,
                server,
                terminal_path: terminalPath,
            };

            const accountOptions = persistProfilesAndAccounts(envPath, envValues, profiles);
            res.status(201).json({
                message: 'MT5 account profile created.',
                account: { name, login, server, terminalPath, hasPassword: true },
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
            const nextProfile = {
                login,
                password: password !== null && password !== '' ? password : String(existing.password || ''),
                server,
                terminal_path: terminalPath,
            };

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
                account: {
                    name: nextName,
                    login,
                    server,
                    terminalPath,
                    hasPassword: true,
                },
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
