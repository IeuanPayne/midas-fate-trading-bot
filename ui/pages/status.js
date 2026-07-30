import { useEffect, useState } from 'react';

export default function StatusPage() {
    const [status, setStatus] = useState('Checking...');

    useEffect(() => {
        const load = async () => {
            const res = await fetch('/api/status');
            const data = await res.json();
            setStatus(data.running ? 'Running' : 'Stopped');
        };
        load();
    }, []);

    return (
        <main style={{ maxWidth: 700, margin: '40px auto', fontFamily: 'Arial, sans-serif' }}>
            <h1>Bot Status</h1>
            <p>The trading bot is currently: <strong>{status}</strong></p>
            <a href="/" style={{ display: 'inline-block', marginTop: 12 }}>Back to admin</a>
        </main>
    );
}
