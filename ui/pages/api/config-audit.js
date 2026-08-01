import { readSessionCookie, verifySessionToken } from '../../lib/auth.js';
import { getDeploymentEnvPath, getProjectRoot, parseEnvFile, resolveStateDbPath } from '../../lib/serverRuntime.js';
import { execFileSync } from 'child_process';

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

    return { ok: true };
}

function asPositiveInt(value, fallback, maxValue) {
    const num = Number.parseInt(String(value ?? ''), 10);
    if (!Number.isFinite(num) || num <= 0) {
        return fallback;
    }
    return Math.min(num, maxValue);
}

function readAuditRows(dbPath, limit, offset) {
    const script = `
import json
import sqlite3
import sys

db_path = sys.argv[1]
limit = int(sys.argv[2])
offset = int(sys.argv[3])

conn = sqlite3.connect(db_path)
cur = conn.cursor()
cur.execute(
    '''
    CREATE TABLE IF NOT EXISTS config_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        changed_at TEXT NOT NULL,
        changed_by TEXT NOT NULL,
        source TEXT NOT NULL,
        changed_keys TEXT NOT NULL,
        payload TEXT NOT NULL
    )
    '''
)

rows = cur.execute(
    'SELECT id, changed_at, changed_by, source, changed_keys, payload FROM config_audit ORDER BY id DESC LIMIT ? OFFSET ?',
    (limit, offset),
).fetchall()
count_row = cur.execute('SELECT COUNT(1) FROM config_audit').fetchone()
conn.close()

result = []
for row in rows:
    changed_keys = []
    payload = {}
    try:
        changed_keys = json.loads(row[4])
    except Exception:
        changed_keys = []
    try:
        payload = json.loads(row[5])
    except Exception:
        payload = {}

    result.append({
        'id': int(row[0]),
        'changedAt': str(row[1]),
        'changedBy': str(row[2]),
        'source': str(row[3]),
        'changedKeys': changed_keys if isinstance(changed_keys, list) else [],
        'payload': payload if isinstance(payload, dict) else {},
    })

print(json.dumps({
    'rows': result,
    'total': int(count_row[0] if count_row else 0),
}))
`;

    const output = execFileSync('python', ['-c', script, dbPath, String(limit), String(offset)], {
        encoding: 'utf8',
    }).trim();

    if (!output) {
        return { rows: [], total: 0 };
    }

    const parsed = JSON.parse(output);
    return {
        rows: Array.isArray(parsed?.rows) ? parsed.rows : [],
        total: Number(parsed?.total || 0),
    };
}

export default async function handler(req, res) {
    if (req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const auth = await requireAdmin(req);
    if (!auth.ok) {
        res.status(auth.status).json({ message: auth.message });
        return;
    }

    try {
        const envPath = getDeploymentEnvPath();
        const values = parseEnvFile(envPath);
        const stateDbPath = resolveStateDbPath(values, getProjectRoot());
        const limit = asPositiveInt(req.query.limit, 15, 100);
        const page = asPositiveInt(req.query.page, 1, 100000);
        const offset = (page - 1) * limit;
        const { rows, total } = readAuditRows(stateDbPath, limit, offset);

        res.status(200).json({
            rows,
            pagination: {
                page,
                limit,
                total,
                totalPages: Math.max(1, Math.ceil(total / limit)),
            },
        });
    } catch (error) {
        res.status(500).json({ message: error.message || 'Unable to load config audit history.' });
    }
}
