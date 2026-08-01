import { loadUsers, saveUsers } from '../../lib/userStore.js';
import {
    getDeploymentEnvPath,
    getProjectRoot,
    parseEnvFile,
    readRuntimeState,
    resolveStateDbPath,
    writeRuntimeState,
} from '../../lib/serverRuntime.js';
import { decryptConfigValue, encryptConfigValue } from '../../lib/configCrypto.js';

const MT5_PROFILES_STATE_KEY = 'mt5_account_profiles';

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

function normalizeProfileName(value) {
    return String(value || '').trim();
}

function decryptProfilePassword(value) {
    const text = String(value || '');
    if (!text) {
        return '';
    }

    if (!text.startsWith('enc:v1:')) {
        return text;
    }

    try {
        return decryptConfigValue(text);
    } catch (error) {
        throw new Error(error?.message || 'Unable to decrypt MT5 profile password.');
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

function readProfilesFromDb(stateDbPath) {
    const raw = readRuntimeState(stateDbPath, MT5_PROFILES_STATE_KEY);
    const payload = raw && typeof raw === 'object' ? raw : {};
    const profiles = sanitizeProfiles(payload.profiles);
    const accountOptions = Array.isArray(payload.accounts) ? payload.accounts.map((item) => String(item || '').trim()).filter(Boolean) : [];
    const defaultAccount = normalizeProfileName(payload.defaultAccount || '');
    const selectedAccount = normalizeProfileName(payload.selectedAccount || '');

    const decryptedProfiles = {};
    for (const [name, profile] of Object.entries(profiles)) {
        const decryptedPassword = decryptProfilePassword(profile.password);
        decryptedProfiles[name] = {
            ...profile,
            password: decryptedPassword,
        };
    }

    return {
        profiles: decryptedProfiles,
        accountOptions,
        defaultAccount,
        selectedAccount,
    };
}

function persistProfilesToDb(stateDbPath, payload) {
    const profiles = sanitizeProfiles(payload.profiles);
    const encryptedProfiles = {};
    for (const [name, profile] of Object.entries(profiles)) {
        encryptedProfiles[name] = {
            ...profile,
            password: profile.password ? encryptConfigValue(profile.password) : '',
        };
    }

    writeRuntimeState(stateDbPath, MT5_PROFILES_STATE_KEY, {
        profiles: encryptedProfiles,
        accounts: Array.isArray(payload.accounts) ? payload.accounts : [],
        defaultAccount: normalizeProfileName(payload.defaultAccount || ''),
        selectedAccount: normalizeProfileName(payload.selectedAccount || ''),
        updatedAt: new Date().toISOString(),
    });
}

function getProfilesFromState() {
    const envPath = getDeploymentEnvPath();
    const envValues = parseEnvFile(envPath);
    const stateDbPath = resolveStateDbPath(envValues, getProjectRoot());

    const dbState = readProfilesFromDb(stateDbPath);
    const profiles = dbState.profiles;

    const accountOptions = mergeUnique([
        dbState.defaultAccount,
        dbState.selectedAccount,
        ...dbState.accountOptions,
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
        stateDbPath,
        dbState,
        profiles,
        accountOptions,
        list,
    };
}

function persistProfilesAndAccounts(stateDbPath, dbState, profiles, options = {}) {
    const excluded = new Set(
        (options.excludeAccounts || []).map((value) => String(value || '').trim().toLowerCase()).filter(Boolean),
    );
    const currentAccounts = (dbState.accountOptions || []).filter(
        (value) => !excluded.has(String(value || '').trim().toLowerCase()),
    );

    const accountOptions = mergeUnique([
        dbState.defaultAccount,
        dbState.selectedAccount,
        ...currentAccounts,
        ...Object.keys(profiles),
        ...loadUsers().map((user) => user.mt5Account),
    ]);

    persistProfilesToDb(stateDbPath, {
        profiles,
        accounts: accountOptions,
        defaultAccount: dbState.defaultAccount,
        selectedAccount: dbState.selectedAccount,
    });

    return accountOptions;
}

export default function handler(req, res) {
    if (req.method === 'GET') {
        try {
            const { list, accountOptions } = getProfilesFromState();
            res.status(200).json({ accounts: list, accountOptions });
        } catch (error) {
            badRequest(res, error.message || 'Unable to load MT5 account profiles.');
        }
        return;
    }

    if (req.method === 'POST') {
        try {
            const { stateDbPath, dbState, profiles } = getProfilesFromState();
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

            const accountOptions = persistProfilesAndAccounts(stateDbPath, dbState, profiles);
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
            const { stateDbPath, dbState, profiles } = getProfilesFromState();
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

            const accountOptions = persistProfilesAndAccounts(stateDbPath, dbState, profiles, { excludeAccounts: [name] });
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
            const { stateDbPath, dbState, profiles } = getProfilesFromState();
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
            const accountOptions = persistProfilesAndAccounts(stateDbPath, dbState, profiles, { excludeAccounts: [name] });
            res.status(200).json({ message: 'MT5 account profile deleted.', accountOptions });
        } catch (error) {
            badRequest(res, error.message || 'Unable to delete MT5 account profile.');
        }
        return;
    }

    res.status(405).json({ message: 'Method not allowed' });
}
