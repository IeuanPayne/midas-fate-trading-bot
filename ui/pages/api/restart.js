import { exec } from 'child_process';

export default function handler(req, res) {
    if (req.method !== 'POST') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const scriptPath = '/Users/ieuanpayne/code/trading-bot-binance/deployment/scripts/restart-bot.sh';
    exec(scriptPath, (error, stdout, stderr) => {
        if (error) {
            res.status(500).json({ message: `Restart failed: ${stderr || error.message}` });
            return;
        }
        res.status(200).json({ message: 'Restart command sent.' });
    });
}
