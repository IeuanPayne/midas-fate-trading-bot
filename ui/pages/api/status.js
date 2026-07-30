import { exec } from 'child_process';

export default function handler(req, res) {
    if (req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    exec('ps -ef | grep -v grep | grep -E "python -m trading_bot.bot|uvicorn"', (error, stdout) => {
        const running = Boolean(stdout && stdout.includes('trading_bot.bot'));
        res.status(200).json({ running });
    });
}
