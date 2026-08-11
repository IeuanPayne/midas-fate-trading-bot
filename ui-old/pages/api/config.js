import fs from 'fs';
import path from 'path';
import { getDeploymentEnvPath, getProjectRoot, parseEnvFile, readPythonRuntimeConfig, readRuntimeConfigSnapshot } from '../../lib/serverRuntime';

function resolveStateDbPath(envMap, projectRoot) {
    const raw = envMap.MT5_STATE_FILE || 'mt5_trading_state.db';
    if (path.isAbsolute(raw)) {
        return raw;
    }
    return path.join(projectRoot, raw);
}

export default function handler(req, res) {
    if (req.method !== 'POST' && req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const envPath = getDeploymentEnvPath();
    const projectRoot = getProjectRoot();

    if (req.method === 'GET') {
        const values = parseEnvFile(envPath);
        const pythonRuntimeConfig = readPythonRuntimeConfig(envPath);
        const runtimeConfig = Object.keys(pythonRuntimeConfig).length > 0
            ? pythonRuntimeConfig
            : readRuntimeConfigSnapshot(resolveStateDbPath(values, projectRoot));
        const mergedValues = runtimeConfig && Object.keys(runtimeConfig).length > 0 ? { ...values, ...runtimeConfig } : values;
        res.status(200).json({ values: mergedValues });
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
