import crypto from 'crypto';

const ENCRYPTION_PREFIX = 'enc:v1:';
const SENSITIVE_KEY_RE = /(PASSWORD|SECRET|TOKEN|KEY|AUTH)/i;

function decodeBase64Url(text) {
    const normalized = String(text || '').replace(/-/g, '+').replace(/_/g, '/');
    const padded = normalized + '='.repeat((4 - (normalized.length % 4)) % 4);
    return Buffer.from(padded, 'base64');
}

function encodeBase64Url(buffer) {
    return Buffer.from(buffer).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

function deriveKeyFromSecret(secret) {
    const text = String(secret || '').trim();
    if (!text) {
        return null;
    }

    try {
        const decoded = decodeBase64Url(text);
        if (decoded.length === 32) {
            return decoded;
        }
    } catch {
        // Fall through to deterministic derivation.
    }

    return crypto.createHash('sha256').update(text, 'utf8').digest();
}

export function getConfigEncryptionKey() {
    const explicit = deriveKeyFromSecret(process.env.CONFIG_DB_ENCRYPTION_KEY || '');
    if (explicit) {
        return explicit;
    }

    return null;
}

export function isSensitiveConfigKey(key) {
    return SENSITIVE_KEY_RE.test(String(key || ''));
}

export function encryptConfigValue(value) {
    const key = getConfigEncryptionKey();
    if (!key) {
        throw new Error('CONFIG_DB_ENCRYPTION_KEY is required to encrypt sensitive configuration values.');
    }

    const nonce = crypto.randomBytes(12);
    const cipher = crypto.createCipheriv('aes-256-gcm', key, nonce);
    const plaintext = Buffer.from(String(value ?? ''), 'utf8');
    const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
    const tag = cipher.getAuthTag();
    const payload = Buffer.concat([nonce, tag, ciphertext]);
    return `${ENCRYPTION_PREFIX}${encodeBase64Url(payload)}`;
}

export function decryptConfigValue(value) {
    const text = String(value ?? '');
    if (!text.startsWith(ENCRYPTION_PREFIX)) {
        return text;
    }

    const key = getConfigEncryptionKey();
    if (!key) {
        throw new Error('CONFIG_DB_ENCRYPTION_KEY is required to decrypt sensitive configuration values.');
    }

    const encoded = text.slice(ENCRYPTION_PREFIX.length);
    const payload = decodeBase64Url(encoded);
    if (payload.length < 29) {
        throw new Error('Encrypted configuration payload is invalid.');
    }

    const nonce = payload.subarray(0, 12);
    const tag = payload.subarray(12, 28);
    const ciphertext = payload.subarray(28);

    const decipher = crypto.createDecipheriv('aes-256-gcm', key, nonce);
    decipher.setAuthTag(tag);
    const plaintext = Buffer.concat([decipher.update(ciphertext), decipher.final()]);
    return plaintext.toString('utf8');
}

export function encryptConfigMap(values) {
    const input = values && typeof values === 'object' ? values : {};
    const output = {};

    for (const [key, rawValue] of Object.entries(input)) {
        const textValue = rawValue == null ? '' : String(rawValue);
        if (isSensitiveConfigKey(key) && textValue) {
            output[key] = encryptConfigValue(textValue);
        } else {
            output[key] = textValue;
        }
    }

    return output;
}

export function decryptConfigMap(values) {
    const input = values && typeof values === 'object' ? values : {};
    const output = {};

    for (const [key, rawValue] of Object.entries(input)) {
        const textValue = rawValue == null ? '' : String(rawValue);
        if (textValue.startsWith(ENCRYPTION_PREFIX)) {
            output[key] = decryptConfigValue(textValue);
        } else {
            output[key] = textValue;
        }
    }

    return output;
}

export function maskConfigValueForAudit(key, value) {
    if (!isSensitiveConfigKey(key)) {
        return String(value ?? '');
    }
    return String(value ?? '') ? '[REDACTED]' : '';
}
