import { buildRuntimeSnapshot } from '../../lib/serverRuntime';

export default function handler(req, res) {
    if (req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    const snapshot = buildRuntimeSnapshot();
    res.status(200).json(snapshot);
}
