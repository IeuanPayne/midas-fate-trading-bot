import { exec } from 'child_process';
import path from 'path';

import { readSessionCookie, verifySessionToken } from '../../lib/auth.js';

export default async function handler(req, res) {
    if (req.method !== 'POST') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const token = readSessionCookie({
        cookies: {
            get: (name) => ({ value: req.cookies?.[name] || '' }),
        },
    });
    const session = await verifySessionToken(token);
    if (!session) {
        res.status(401).json({ message: 'Authentication required.' });
        return;
    }
    if (session.role !== 'admin') {
        res.status(403).json({ message: 'Admin access required.' });
        return;
    }

    const customCommand = process.env.RESTART_COMMAND;
    const defaultScriptPath = path.join(process.cwd(), '..', 'deployment', 'scripts', 'restart-bot.sh');
    const command = customCommand || (process.platform === 'win32' ? '' : defaultScriptPath);

    if (!command) {
        res.status(501).json({
            message: 'Restart command not configured for this host. Set RESTART_COMMAND in the UI process environment.',
        });
        return;
    }

    exec(command, (error, stdout, stderr) => {
        if (error) {
            res.status(500).json({ message: `Restart failed: ${stderr || error.message}` });
            return;
        }
        const output = (stdout || '').trim();
        res.status(200).json({ message: output || 'Restart command sent.' });
    });
}
