import fs from 'fs';
import path from 'path';
import crypto from 'crypto';

import { getProjectRoot } from './serverRuntime.js';

export function getUserStorePath() {
    return path.join(getProjectRoot(), 'deployment', 'env', 'ui-users.json');
}

function ensureStoreDir(filePath) {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
}

function readStore() {
    const filePath = getUserStorePath();
    if (!fs.existsSync(filePath)) {
        return { users: [] };
    }

    try {
        const parsed = JSON.parse(fs.readFileSync(filePath, 'utf8'));
        if (Array.isArray(parsed)) {
            return { users: parsed };
        }
        if (parsed && Array.isArray(parsed.users)) {
            return { users: parsed.users };
        }
        return { users: [] };
    } catch {
        return { users: [] };
    }
}

function writeStore(users) {
    const filePath = getUserStorePath();
    ensureStoreDir(filePath);
    fs.writeFileSync(filePath, `${JSON.stringify({ users }, null, 2)}\n`, 'utf8');
}

export function normalizeUsername(value) {
    return String(value || '').trim();
}

export function generatePassword(length = 16) {
    const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%^&*';
    const bytes = crypto.randomBytes(length);
    let password = '';
    for (let index = 0; index < length; index += 1) {
        password += alphabet[bytes[index] % alphabet.length];
    }
    return password;
}

export function loadUsers() {
    return readStore().users
        .filter((user) => user && typeof user === 'object' && normalizeUsername(user.username))
        .map((user) => ({
            username: normalizeUsername(user.username),
            password: String(user.password || ''),
            createdAt: String(user.createdAt || ''),
            updatedAt: String(user.updatedAt || ''),
        }))
        .sort((left, right) => left.username.localeCompare(right.username));
}

export function saveUsers(users) {
    writeStore(
        users.map((user) => ({
            username: normalizeUsername(user.username),
            password: String(user.password || ''),
            createdAt: String(user.createdAt || ''),
            updatedAt: String(user.updatedAt || ''),
        })),
    );
}

export function createUser(username, password = '') {
    const normalizedUsername = normalizeUsername(username);
    if (!normalizedUsername) {
        throw new Error('username is required');
    }

    const users = loadUsers();
    if (users.some((user) => user.username.toLowerCase() === normalizedUsername.toLowerCase())) {
        throw new Error('username already exists');
    }

    const now = new Date().toISOString();
    const user = {
        username: normalizedUsername,
        password: password || generatePassword(),
        createdAt: now,
        updatedAt: now,
    };

    users.push(user);
    saveUsers(users);
    return user;
}

export function updateUser(username, updates) {
    const normalizedUsername = normalizeUsername(username);
    const users = loadUsers();
    const index = users.findIndex((user) => user.username.toLowerCase() === normalizedUsername.toLowerCase());
    if (index < 0) {
        throw new Error('user not found');
    }

    const existing = users[index];
    const nextUsername = normalizeUsername(updates.username || existing.username);
    const providedPassword = typeof updates.password === 'string' ? updates.password.trim() : '';
    const nextPassword = updates.regeneratePassword ? generatePassword() : (providedPassword ? providedPassword : existing.password);

    if (nextUsername.toLowerCase() !== existing.username.toLowerCase()) {
        const duplicate = users.some(
            (user, userIndex) => userIndex !== index && user.username.toLowerCase() === nextUsername.toLowerCase(),
        );
        if (duplicate) {
            throw new Error('username already exists');
        }
    }

    const nextUser = {
        username: nextUsername,
        password: nextPassword,
        createdAt: existing.createdAt || new Date().toISOString(),
        updatedAt: new Date().toISOString(),
    };

    users[index] = nextUser;
    saveUsers(users);
    return nextUser;
}

export function deleteUser(username) {
    const normalizedUsername = normalizeUsername(username);
    const users = loadUsers();
    const filtered = users.filter((user) => user.username.toLowerCase() !== normalizedUsername.toLowerCase());

    if (filtered.length === users.length) {
        throw new Error('user not found');
    }

    saveUsers(filtered);
}