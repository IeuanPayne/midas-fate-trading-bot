const SESSION_COOKIE = 'mf_session';
const SESSION_TTL_SECONDS = 60 * 60 * 12;
const encoder = new TextEncoder();
const decoder = new TextDecoder();

function getAuthSecret() {
    return process.env.UI_AUTH_SECRET || process.env.ADMIN_PASSWORD || 'midas-fate-ui-secret';
}

function parseBooleanEnv(value) {
    if (typeof value !== 'string') {
        return null;
    }
    const normalized = value.trim().toLowerCase();
    if (normalized === 'true' || normalized === '1' || normalized === 'yes') {
        return true;
    }
    if (normalized === 'false' || normalized === '0' || normalized === 'no') {
        return false;
    }
    return null;
}

export function shouldUseSecureCookie(req) {
    const envOverride = parseBooleanEnv(process.env.UI_AUTH_COOKIE_SECURE || '');
    if (envOverride !== null) {
        return envOverride;
    }

    if (!req) {
        return process.env.NODE_ENV === 'production';
    }

    const forwarded = req.headers?.['x-forwarded-proto'];
    const forwardedProto = Array.isArray(forwarded) ? forwarded[0] : String(forwarded || '');
    const firstProto = forwardedProto.split(',')[0].trim().toLowerCase();
    if (firstProto === 'https') {
        return true;
    }

    return Boolean(req.socket?.encrypted || req.connection?.encrypted);
}

function toBase64(binary) {
    if (typeof Buffer !== 'undefined') {
        return Buffer.from(binary, 'binary').toString('base64');
    }
    if (typeof btoa !== 'undefined') {
        return btoa(binary);
    }
    throw new Error('Base64 encoder unavailable in this runtime');
}

function fromBase64(base64Value) {
    if (typeof Buffer !== 'undefined') {
        return Buffer.from(base64Value, 'base64').toString('binary');
    }
    if (typeof atob !== 'undefined') {
        return atob(base64Value);
    }
    throw new Error('Base64 decoder unavailable in this runtime');
}

function toBase64Url(bytes) {
    const array = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    let binary = '';
    for (let index = 0; index < array.length; index += 1) {
        binary += String.fromCharCode(array[index]);
    }
    return toBase64(binary).replace(/=/g, '').replace(/\+/g, '-').replace(/\//g, '_');
}

function fromBase64Url(value) {
    const normalized = String(value).replace(/-/g, '+').replace(/_/g, '/');
    const padded = normalized + '==='.slice((normalized.length + 3) % 4);
    const binary = fromBase64(padded);
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) {
        bytes[index] = binary.charCodeAt(index);
    }
    return bytes;
}

async function signPayload(payloadText) {
    if (!globalThis.crypto?.subtle) {
        throw new Error('Web Crypto subtle API is unavailable in this runtime');
    }

    const key = await globalThis.crypto.subtle.importKey(
        'raw',
        encoder.encode(getAuthSecret()),
        { name: 'HMAC', hash: 'SHA-256' },
        false,
        ['sign'],
    );
    const signature = await globalThis.crypto.subtle.sign('HMAC', key, encoder.encode(payloadText));
    return toBase64Url(signature);
}

function cookieParts(name, value, maxAge, secure) {
    const parts = [`${name}=${value}`, 'Path=/', 'HttpOnly', 'SameSite=Lax', `Max-Age=${maxAge}`];
    if (secure) {
        parts.push('Secure');
    }
    return parts;
}

export function buildSessionCookie(token, options = {}) {
    return cookieParts(SESSION_COOKIE, token, SESSION_TTL_SECONDS, Boolean(options.secure)).join('; ');
}

export function clearSessionCookie(options = {}) {
    return cookieParts(SESSION_COOKIE, '', 0, Boolean(options.secure)).join('; ');
}

export async function createSessionToken(session) {
    const payload = {
        username: String(session.username || '').trim(),
        role: session.role === 'admin' ? 'admin' : 'user',
        exp: Date.now() + (SESSION_TTL_SECONDS * 1000),
    };
    const encodedPayload = toBase64Url(encoder.encode(JSON.stringify(payload)));
    const signature = await signPayload(encodedPayload);
    return `${encodedPayload}.${signature}`;
}

export async function verifySessionToken(token) {
    const text = String(token || '').trim();
    if (!text || !text.includes('.')) {
        return null;
    }

    const [encodedPayload, signature] = text.split('.');
    if (!encodedPayload || !signature) {
        return null;
    }

    const expectedSignature = await signPayload(encodedPayload);
    if (expectedSignature !== signature) {
        return null;
    }

    try {
        const payload = JSON.parse(decoder.decode(fromBase64Url(encodedPayload)));
        if (!payload || typeof payload !== 'object') {
            return null;
        }
        if (typeof payload.username !== 'string' || !payload.username.trim()) {
            return null;
        }
        if (typeof payload.exp !== 'number' || payload.exp < Date.now()) {
            return null;
        }
        return {
            username: payload.username.trim(),
            role: payload.role === 'admin' ? 'admin' : 'user',
            exp: payload.exp,
        };
    } catch {
        return null;
    }
}

export function readSessionCookie(request) {
    return request.cookies.get(SESSION_COOKIE)?.value || '';
}

export function isAdminCredentials(username, password) {
    const expectedUser = process.env.ADMIN_USERNAME || 'admin';
    const expectedPass = process.env.ADMIN_PASSWORD || 'changeme';
    return String(username || '').trim() === expectedUser && String(password || '') === expectedPass;
}

export async function authenticateUserCredentials(username, password) {
    if (isAdminCredentials(username, password)) {
        return { username: String(username || '').trim(), role: 'admin' };
    }

    const normalizedUsername = String(username || '').trim();
    const normalizedPassword = String(password || '');
    if (!normalizedUsername || !normalizedPassword) {
        return null;
    }

    const { loadUsers } = await import('./userStore.js');
    const users = loadUsers();
    const loadedUser = users.find((entry) => entry.username.toLowerCase() === normalizedUsername.toLowerCase());
    if (!loadedUser || loadedUser.password !== normalizedPassword) {
        return null;
    }

    return { username: loadedUser.username, role: 'user' };
}
