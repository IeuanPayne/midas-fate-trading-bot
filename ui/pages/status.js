import { useEffect, useState } from 'react';

function formatUptime(seconds) {
    const total = Math.max(0, Number(seconds || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return `${h}h ${m}m ${s}s`;
}

export default function StatusPage() {
    const [snapshot, setSnapshot] = useState({
        running: false,
        pid: null,
        uptimeSeconds: 0,
        openPositions: 0,
        totalVolume: 0,
        accountBalanceUsd: 0,
        pnlTodayUsd: 0,
        pnlTodayPct: 0,
        exposurePct: 0,
    });
    const [lastCheck, setLastCheck] = useState(null);
    const [isAdmin, setIsAdmin] = useState(false);

    const load = async () => {
        const res = await fetch('/api/status');
        const data = await res.json();
        setSnapshot((prev) => ({ ...prev, ...data }));
        setLastCheck(new Date());
    };

    const loadViewer = async () => {
        const res = await fetch('/api/session');
        if (!res.ok) {
            return;
        }
        const data = await res.json();
        setIsAdmin(data?.user?.role === 'admin');
    };

    useEffect(() => {
        load();
        loadViewer();
    }, []);

    const status = snapshot.running ? 'Running' : 'Stopped';
    const chipClass = snapshot.running ? 'status-chip ok' : 'status-chip bad';

    return (
        <main className="status-page">
            <section className="status-card">
                <h1>Trading Bot Status</h1>
                <p className="muted">Last checked: {lastCheck ? lastCheck.toLocaleTimeString() : '--:--:--'}</p>
                <span className={chipClass}>{status}</span>
                <p>
                    The server watchdog reports the webhook execution process as <strong>{status}</strong>.
                </p>
                <div className="status-metrics">
                    <div><span>Process ID</span><strong>{snapshot.pid || '-'}</strong></div>
                    <div><span>Uptime</span><strong>{formatUptime(snapshot.uptimeSeconds)}</strong></div>
                    <div><span>Open Positions</span><strong>{snapshot.openPositions}</strong></div>
                    <div><span>Total Volume</span><strong>{snapshot.totalVolume || 0}</strong></div>
                    <div><span>Balance</span><strong>${Number(snapshot.accountBalanceUsd || 0).toFixed(2)}</strong></div>
                    <div><span>Today PnL</span><strong>${Number(snapshot.pnlTodayUsd || 0).toFixed(2)}</strong></div>
                    <div><span>PnL %</span><strong>{Number(snapshot.pnlTodayPct || 0).toFixed(2)}%</strong></div>
                    <div><span>Exposure</span><strong>{Number(snapshot.exposurePct || 0).toFixed(2)}%</strong></div>
                </div>
                <div className="status-actions">
                    <button className="btn-gold" onClick={load}>Refresh Status</button>
                    <a href="/" className="btn-outline">Back to Dashboard</a>
                    {isAdmin ? <a href="/users" className="btn-outline">Manage Users</a> : null}
                    <button
                        className="btn-outline"
                        onClick={async () => {
                            await fetch('/api/logout', { method: 'POST' });
                            window.location.href = '/login';
                        }}
                    >
                        Logout
                    </button>
                </div>
            </section>
        </main>
    );
}
