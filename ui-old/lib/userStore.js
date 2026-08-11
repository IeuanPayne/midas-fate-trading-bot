import fs from 'fs';
import path from 'path';
import crypto from 'crypto';
import Database from 'better-sqlite3';

import { getProjectRoot } from './serverRuntime.js';

const DB_FILENAME = 'ui-users.db';
const LEGACY_JSON_FILENAME = 'ui-users.json';
let dbInstance = null;

export function getUserStorePath() {
    return path.join(getProjectRoot(), 'deployment', 'env', DB_FILENAME);
}

function getLegacyStorePath() {
    return path.join(getProjectRoot(), 'deployment', 'env', LEGACY_JSON_FILENAME);
}

function ensureStoreDir(filePath) {
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
}

function getEncryptionSecret() {
    return process.env.UI_USERS_ENCRYPTION_KEY || process.env.UI_AUTH_SECRET || 'midas-fate-ui-users-secret';
}

function getEncryptionKey() {
    return crypto.createHash('sha256').update(getEncryptionSecret(), 'utf8').digest();
}

function encryptPassword(password) {
    const iv = crypto.randomBytes(12);
    const cipher = crypto.createCipheriv('aes-256-gcm', getEncryptionKey(), iv);
    const ciphertext = Buffer.concat([cipher.update(String(password || ''), 'utf8'), cipher.final()]);
    const tag = cipher.getAuthTag();
    return `${iv.toString('base64')}.${tag.toString('base64')}.${ciphertext.toString('base64')}`;
}

function decryptPassword(serialized) {
    const text = String(serialized || '');
    const parts = text.split('.');
    if (parts.length !== 3) {
        throw new Error('invalid encrypted password format');
    }

    const [ivBase64, tagBase64, ciphertextBase64] = parts;
    const decipher = crypto.createDecipheriv(
        'aes-256-gcm',
        getEncryptionKey(),
        Buffer.from(ivBase64, 'base64'),
    );
    decipher.setAuthTag(Buffer.from(tagBase64, 'base64'));
    const plaintext = Buffer.concat([
        decipher.update(Buffer.from(ciphertextBase64, 'base64')),
        decipher.final(),
    ]);
    return plaintext.toString('utf8');
}

function normalizeLegacyUsers(rawUsers) {
    const users = Array.isArray(rawUsers) ? rawUsers : [];
    return users
        .filter((user) => user && typeof user === 'object' && normalizeUsername(user.username))
        .map((user) => ({
            username: normalizeUsername(user.username),
            password: String(user.password || ''),
            mt5Account: String(user.mt5Account || ''),
            createdAt: String(user.createdAt || ''),
            updatedAt: String(user.updatedAt || ''),
        }));
}

function readLegacyUsers() {
    const filePath = getLegacyStorePath();
    if (!fs.existsSync(filePath)) {
        return [];
    }

    try {
        const parsed = JSON.parse(fs.readFileSync(filePath, 'utf8'));
        if (Array.isArray(parsed)) {
            return normalizeLegacyUsers(parsed);
        }
        if (parsed && Array.isArray(parsed.users)) {
            return normalizeLegacyUsers(parsed.users);
        }
        return [];
    } catch {
        return [];
    }
}

function initializeSchema(db) {
    db.exec(`
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            password_enc TEXT NOT NULL,
            mt5_account TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    `);

    const columns = db.prepare("PRAGMA table_info(users)").all();
    const hasMt5Account = columns.some((column) => column && column.name === 'mt5_account');
    if (!hasMt5Account) {
        db.exec("ALTER TABLE users ADD COLUMN mt5_account TEXT NOT NULL DEFAULT ''");
    }
}

function migrateLegacyJsonIfNeeded(db) {
    const row = db.prepare('SELECT COUNT(*) AS count FROM users').get();
    if ((row?.count || 0) > 0) {
        return;
    }

    const legacyUsers = readLegacyUsers();
    if (legacyUsers.length === 0) {
        return;
    }

    const insert = db.prepare(
        'INSERT INTO users (username, password_enc, mt5_account, created_at, updated_at) VALUES (?, ?, ?, ?, ?)',
    );
    const now = new Date().toISOString();
    const transaction = db.transaction((users) => {
        users.forEach((user) => {
            const createdAt = user.createdAt || now;
            const updatedAt = user.updatedAt || createdAt;
            insert.run(
                user.username,
                encryptPassword(user.password),
                String(user.mt5Account || ''),
                createdAt,
                updatedAt,
            );
        });
    });

    transaction(legacyUsers);
}

function getDb() {
    if (dbInstance) {
        return dbInstance;
    }

    const filePath = getUserStorePath();
    ensureStoreDir(filePath);
    const db = new Database(filePath);
    initializeSchema(db);
    migrateLegacyJsonIfNeeded(db);
    dbInstance = db;
    return dbInstance;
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
    const db = getDb();
    const rows = db.prepare('SELECT username, password_enc, mt5_account, created_at, updated_at FROM users ORDER BY username COLLATE NOCASE').all();

    return rows
        .map((row) => ({
            username: normalizeUsername(row.username),
            password: decryptPassword(row.password_enc),
            mt5Account: String(row.mt5_account || ''),
            createdAt: String(row.created_at || ''),
            updatedAt: String(row.updated_at || ''),
        }))
        .sort((left, right) => left.username.localeCompare(right.username));
}

export function saveUsers(users) {
    const db = getDb();
    const clear = db.prepare('DELETE FROM users');
    const insert = db.prepare('INSERT INTO users (username, password_enc, mt5_account, created_at, updated_at) VALUES (?, ?, ?, ?, ?)');
    const now = new Date().toISOString();

    const transaction = db.transaction((items) => {
        clear.run();
        items.forEach((user) => {
            const username = normalizeUsername(user.username);
            if (!username) {
                return;
            }
            const createdAt = String(user.createdAt || now);
            const updatedAt = String(user.updatedAt || createdAt);
            insert.run(
                username,
                encryptPassword(String(user.password || '')),
                String(user.mt5Account || ''),
                createdAt,
                updatedAt,
            );
        });
    });

    transaction(users || []);
}

export function createUser(username, password = '', mt5Account = '') {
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
        mt5Account: String(mt5Account || ''),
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
    const hasMt5AccountUpdate = Object.prototype.hasOwnProperty.call(updates || {}, 'mt5Account');
    const nextMt5Account = hasMt5AccountUpdate ? String(updates.mt5Account || '').trim() : String(existing.mt5Account || '');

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
        mt5Account: nextMt5Account,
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