import { useState } from 'react';

export default function Home() {
    const [form, setForm] = useState({
        TV_POSITION_POLICY: 'single_timeframe',
        TV_WEBHOOK_SECRET: '',
        MT5_ENABLED: 'True',
        MT5_LOGIN: '',
        MT5_PASSWORD: '',
        MT5_SERVER: '',
        MT5_SYMBOL: 'XAUUSD',
        TV_ALLOWED_SYMBOLS: 'XAUUSD,EURUSD,EURAUD',
    });
    const [status, setStatus] = useState('');

    const updateField = (e) => {
        setForm((prev) => ({ ...prev, [e.target.name]: e.target.value }));
    };

    const saveConfig = async (e) => {
        e.preventDefault();
        setStatus('Saving...');
        const res = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(form),
        });
        const data = await res.json();
        setStatus(data.message || 'Saved');
    };

    const restartBot = async () => {
        const confirmed = window.confirm('Restart the trading bot now?');
        if (!confirmed) {
            return;
        }

        setStatus('Restarting bot...');
        const res = await fetch('/api/restart', { method: 'POST' });
        const data = await res.json();
        setStatus(data.message || 'Restarted');
    };

    return (
        <main style={{ maxWidth: 900, margin: '40px auto', fontFamily: 'Arial, sans-serif' }}>
            <h1>Trading Bot Admin</h1>
            <p>Update the bot configuration and restart the bot from this panel.</p>

            <form onSubmit={saveConfig} style={{ display: 'grid', gap: 12 }}>
                {Object.entries(form).map(([key, value]) => (
                    <label key={key} style={{ display: 'grid', gap: 6 }}>
                        <span>{key}</span>
                        <input
                            name={key}
                            value={value}
                            onChange={updateField}
                            style={{ padding: '8px', border: '1px solid #ccc' }}
                        />
                    </label>
                ))}
                <button type="submit" style={{ padding: '10px 14px', cursor: 'pointer' }}>
                    Save config
                </button>
            </form>

            <div style={{ display: 'flex', gap: 12, marginTop: 16 }}>
                <button onClick={restartBot} style={{ padding: '10px 14px', cursor: 'pointer' }}>
                    Restart bot
                </button>
                <a href="/status" style={{ padding: '10px 14px', border: '1px solid #ccc', textDecoration: 'none' }}>
                    View status
                </a>
            </div>

            {status ? <p style={{ marginTop: 16 }}>{status}</p> : null}
        </main>
    );
}
