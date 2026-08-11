import fs from 'fs';

import { createUser, deleteUser, loadUsers, updateUser } from '../../lib/userStore.js';
import { getDeploymentEnvPath, parseEnvFile, readPythonRuntimeConfig } from '../../lib/serverRuntime.js';

function badRequest(res, message) {
    res.status(400).json({ message });
}

function resolveMt5AccountOptions(configValues) {
    const values = configValues || {};
    const result = [];
    const seen = new Set();

    const add = (value) => {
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
    };

    add(values.MT5_DEFAULT_ACCOUNT);
    add(values.MT5_ACCOUNT);

    String(values.MT5_ACCOUNTS || '')
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
        .forEach(add);

    try {
        const profiles = JSON.parse(String(values.MT5_ACCOUNT_PROFILES || '{}'));
        if (profiles && typeof profiles === 'object' && !Array.isArray(profiles)) {
            Object.keys(profiles).forEach(add);
        }
    } catch {
        // Ignore invalid profile JSON.
    }

    return result;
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

function writeEnvValue(envPath, key, value) {
    const lines = fs.existsSync(envPath) ? fs.readFileSync(envPath, 'utf8').split(/\r?\n/) : [];
    let updated = false;

    const nextLines = lines.map((line) => {
        if (!line || line.trimStart().startsWith('#')) {
            return line;
        }
        const sep = line.indexOf('=');
        if (sep <= 0) {
            return line;
        }
        const existingKey = line.slice(0, sep).trim();
        if (existingKey !== key) {
            return line;
        }
        updated = true;
        return `${key}=${value}`;
    });

    if (!updated) {
        nextLines.push(`${key}=${value}`);
    }

    fs.writeFileSync(envPath, `${nextLines.join('\n').replace(/\n*$/, '\n')}`, 'utf8');
}

function syncAssignedMt5AccountsToBotConfig() {
    const envPath = getDeploymentEnvPath();
    const envValues = parseEnvFile(envPath);
    const currentAccounts = splitCsv(envValues.MT5_ACCOUNTS);
    const userAssignedAccounts = loadUsers().map((user) => String(user.mt5Account || '').trim()).filter(Boolean);
    const mergedAccounts = mergeUnique([...currentAccounts, ...userAssignedAccounts]);
    writeEnvValue(envPath, 'MT5_ACCOUNTS', mergedAccounts.join(','));
}

function readMt5AccountOptions() {
    const envPath = getDeploymentEnvPath();
    const envValues = parseEnvFile(envPath);
    const runtimeValues = readPythonRuntimeConfig(envPath);
    const merged = Object.keys(runtimeValues).length > 0 ? { ...envValues, ...runtimeValues } : envValues;
    const baseOptions = resolveMt5AccountOptions(merged);
    const userAssignedOptions = loadUsers().map((user) => String(user.mt5Account || '').trim()).filter(Boolean);
    return mergeUnique([...baseOptions, ...userAssignedOptions]);
}

export default function handler(req, res) {
    if (req.method === 'GET') {
        try {
            res.status(200).json({ users: loadUsers(), accountOptions: readMt5AccountOptions() });
        } catch (error) {
            badRequest(res, error.message || 'Unable to load users.');
        }
        return;
    }

    if (req.method === 'POST') {
        try {
            const body = req.body || {};
            const user = createUser(body.username, body.password || '', body.mt5Account || '');
            syncAssignedMt5AccountsToBotConfig();
            res.status(201).json({ message: 'User created.', user });
        } catch (error) {
            badRequest(res, error.message || 'Unable to create user.');
        }
        return;
    }

    if (req.method === 'PATCH') {
        try {
            const body = req.body || {};
            const username = String(body.username || '').trim();
            if (!username) {
                badRequest(res, 'username is required');
                return;
            }

            const user = updateUser(username, {
                username: body.nextUsername,
                password: body.password,
                mt5Account: body.mt5Account,
                regeneratePassword: Boolean(body.regeneratePassword),
            });
            syncAssignedMt5AccountsToBotConfig();
            res.status(200).json({ message: 'User updated.', user });
        } catch (error) {
            badRequest(res, error.message || 'Unable to update user.');
        }
        return;
    }

    if (req.method === 'DELETE') {
        try {
            const username = String(req.query.username || req.body?.username || '').trim();
            if (!username) {
                badRequest(res, 'username is required');
                return;
            }
            deleteUser(username);
            syncAssignedMt5AccountsToBotConfig();
            res.status(200).json({ message: 'User deleted.' });
        } catch (error) {
            badRequest(res, error.message || 'Unable to delete user.');
        }
        return;
    }

    res.status(405).json({ message: 'Method not allowed' });
}