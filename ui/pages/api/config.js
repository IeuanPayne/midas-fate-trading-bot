import fs from 'fs';
import path from 'path';
import { getDeploymentEnvPath, parseEnvFile } from '../../lib/serverRuntime';

export default function handler(req, res) {
    if (req.method !== 'POST' && req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const envPath = getDeploymentEnvPath();

    if (req.method === 'GET') {
        const values = parseEnvFile(envPath);
        res.status(200).json({ values });
        return;
    }

    const lines = [];

    if (fs.existsSync(envPath)) {
        lines.push(...fs.readFileSync(envPath, 'utf8').split(/\r?\n/));
    }

    const incoming = req.body || {};
    const updated = new Map();

    for (const line of lines) {
        if (!line || line.startsWith('#')) {
            continue;
        }
        const idx = line.indexOf('=');
        if (idx > 0) {
            const key = line.slice(0, idx);
            updated.set(key, line);
        }
    }

    for (const [key, value] of Object.entries(incoming)) {
        updated.set(key, `${key}=${value}`);
    }

    const output = [];
    for (const [key, value] of updated.entries()) {
        output.push(value);
    }
    output.push('');

    fs.writeFileSync(envPath, output.join('\n'));
    res.status(200).json({ message: 'Configuration saved successfully.' });
}
