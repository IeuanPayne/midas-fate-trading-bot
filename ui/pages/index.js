import { useEffect, useMemo, useState } from 'react';

const NAV_ITEMS = [
    { id: 'dashboard', label: 'Dashboard', tag: 'DB', href: '/' },
    { id: 'positions', label: 'Positions', tag: 'PS', href: '/positions' },
    { id: 'configuration', label: 'Configuration', tag: 'CF', href: '/configuration' },
    { id: 'seed', label: 'DB Seed', tag: 'SD', href: '/seed', adminOnly: true },
    { id: 'risk', label: 'Risk Management', tag: 'RK', href: '/configuration' },
    { id: 'strategies', label: 'Strategies', tag: 'ST', href: '/configuration' },
    { id: 'logs', label: 'Logs', tag: 'LG', href: '/status' },
    { id: 'performance', label: 'Performance', tag: 'PF', href: '/status' },
    { id: 'alerts', label: 'Alerts', tag: 'AL', href: '/configuration' },
    { id: 'backups', label: 'Backups', tag: 'BK', href: '/configuration' },
    { id: 'settings', label: 'Settings', tag: 'SG', href: '/configuration' },
    { id: 'users', label: 'Users', tag: 'US', href: '/users', adminOnly: true },
];

const SUMMARY_FIELDS = [
    {
        key: 'TV_POSITION_POLICY',
        label: 'Trading Mode',
        description: 'Position policy strategy for incoming webhook signals',
    },
    {
        key: 'MT5_RISK_PCT',
        label: 'Max Risk Per Trade',
        description: 'Risk percentage used for size calculations',
    },
    {
        key: 'MAX_DAILY_LOSS_USDT',
        label: 'Max Daily Loss',
        description: 'Daily drawdown guardrail in account currency',
    },
    {
        key: 'MAX_TRADES_PER_DAY',
        label: 'Max Trades Per Day',
        description: 'Stops opening new positions after cap is reached',
    },
    {
        key: 'MT5_SYMBOL',
        label: 'Default Symbol',
        description: 'Symbol used when payload symbol is missing',
    },
    {
        key: 'TV_ALLOWED_TIMEFRAMES',
        label: 'Allowed Timeframes',
        description: 'Accepted alert timeframes for webhook execution',
    },
];

function formatUsd(value) {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 }).format(value);
}

function formatPct(value) {
    const sign = value > 0 ? '+' : '';
    return `${sign}${value.toFixed(2)}%`;
}

function formatUptime(seconds) {
    const total = Math.max(0, Number(seconds || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return `${h}h ${m}m ${s}s`;
}

function prettyLabel(key) {
    return key.toLowerCase().replace(/_/g, ' ').replace(/\b\w/g, (x) => x.toUpperCase());
}

function maskConfigValue(key, value) {
    if (!value && value !== 0) {
        return 'Not set';
    }

    if (/(PASSWORD|SECRET|TOKEN|KEY)/i.test(key)) {
        const text = String(value);
        if (!text) {
            return 'Not set';
        }
        return text.length > 4 ? `${text.slice(0, 2)}••••${text.slice(-2)}` : '••••';
    }

    return String(value);
}

function capitalizeFirstLetter(value) {
    const text = String(value || '').trim();
    if (!text) {
        return '';
    }
    return `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
}

export default function Home() {
    const [statusMessage, setStatusMessage] = useState('');
    const [lastUpdated, setLastUpdated] = useState(null);
    const [clientNow, setClientNow] = useState(null);
    const [runtime, setRuntime] = useState({
        running: false,
        uptimeSeconds: 0,
        accountBalanceUsd: 0,
        totalPnlUsd: 0,
        pnlTodayUsd: 0,
        pnlTodayPct: 0,
        openPositions: 0,
        exposurePct: 0,
        botName: 'Trading Bot',
        environment: 'Development',
        exchange: 'MT5',
    });
    const [configValues, setConfigValues] = useState({});
    const [viewer, setViewer] = useState({ username: '', role: 'user', mt5Account: '' });
    const [seedStatus, setSeedStatus] = useState({ completed: false, seededAt: '', seededBy: '', source: '', loading: false });

    const statusClass = runtime.running ? 'ok' : 'bad';
    const statusLabel = runtime.running ? 'RUNNING' : 'STOPPED';

    const loadRuntime = async () => {
        const res = await fetch('/api/status');
        const data = await res.json();
        setRuntime((prev) => ({ ...prev, ...data }));
        setLastUpdated(new Date());
    };

    const loadConfig = async () => {
        const res = await fetch('/api/config');
        const data = await res.json();
        setConfigValues(data.values || {});
    };

    const loadViewer = async () => {
        const res = await fetch('/api/session');
        if (!res.ok) {
            return;
        }
        const data = await res.json();
        if (data?.user) {
            setViewer({
                username: String(data.user.username || ''),
                role: data.user.role === 'admin' ? 'admin' : 'user',
                mt5Account: String(data.user.mt5Account || ''),
            });
        }
    };

    const loadSeedStatus = async () => {
        if (!isAdmin) {
            return;
        }

        setSeedStatus((prev) => ({ ...prev, loading: true }));
        try {
            const res = await fetch('/api/seed-status');
            const data = await res.json();
            if (!res.ok) {
                setStatusMessage(data.message || 'Unable to load DB seed status.');
                setSeedStatus((prev) => ({ ...prev, loading: false }));
                return;
            }

            setSeedStatus({
                completed: Boolean(data.completed),
                seededAt: String(data.seededAt || ''),
                seededBy: String(data.seededBy || ''),
                source: String(data.source || ''),
                loading: false,
            });
        } catch {
            setSeedStatus((prev) => ({ ...prev, loading: false }));
            setStatusMessage('Unable to load DB seed status.');
        }
    };

    useEffect(() => {
        loadRuntime();
        loadConfig();
        loadViewer();
        const timer = setInterval(loadRuntime, 15000);
        return () => clearInterval(timer);
    }, []);

    const isAdmin = viewer.role === 'admin';
    const welcomeName = capitalizeFirstLetter(viewer.username || (isAdmin ? 'Admin' : 'Trader'));
    const linkedMt5Account = String(viewer.mt5Account || '').trim();

    const navItems = useMemo(() => {
        return NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin);
    }, [isAdmin]);

    useEffect(() => {
        if (isAdmin) {
            loadSeedStatus();
        }
    }, [isAdmin]);

    useEffect(() => {
        setClientNow(new Date());
        const timer = setInterval(() => setClientNow(new Date()), 1000);
        return () => clearInterval(timer);
    }, []);

    const restartBot = async () => {
        if (!isAdmin) {
            setStatusMessage('Admin access required to restart the bot.');
            return;
        }

        const confirmed = window.confirm('Restart the trading bot now?');
        if (!confirmed) {
            return;
        }
        setStatusMessage('Restarting bot...');
        const res = await fetch('/api/restart', { method: 'POST' });
        const data = await res.json();
        setStatusMessage(data.message || 'Restart command sent.');
        await loadRuntime();
    };

    const reloadConfig = async () => {
        await loadConfig();
        setStatusMessage('Configuration reloaded from deployment env file.');
    };

    const backupSnapshot = async () => {
        const snapshot = {
            capturedAt: new Date().toISOString(),
            runtime,
            config: configValues,
        };

        const blob = new Blob([JSON.stringify(snapshot, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = 'dashboard-backup.json';
        link.click();
        URL.revokeObjectURL(url);
        setStatusMessage('Dashboard backup exported.');
    };

    const summaryRows = useMemo(() => {
        return SUMMARY_FIELDS.map((field) => ({
            ...field,
            value: configValues[field.key] || 'Not set',
        }));
    }, [configValues]);

    const configRows = useMemo(() => {
        return Object.entries(configValues)
            .sort(([leftKey], [rightKey]) => leftKey.localeCompare(rightKey))
            .map(([key, value]) => ({
                key,
                label: prettyLabel(key),
                value: maskConfigValue(key, value),
            }));
    }, [configValues]);

    return (
        <main className="dashboard-shell">
            <aside className="sidebar">
                <div className="brand-block">
                    <div className="brand-mark">
                        <img src="/images/MidasFateLogo.PNG" alt="Midas Fate logo" className="brand-logo" />
                    </div>
                    <div>
                        <h1 className="brand-title">Midas Fate</h1>
                        <p className="brand-subtitle">Trading Bot Control</p>
                    </div>
                </div>

                <nav className="sidebar-nav">
                    {navItems.map((item, index) => (
                        <a key={item.id} href={item.href} className={index === 0 ? 'nav-item active' : 'nav-item'}>
                            <span className="nav-tag">{item.tag}</span>
                            <span>{item.label}</span>
                        </a>
                    ))}
                </nav>

                <div className="status-tile">
                    <p className="status-label">Bot Status</p>
                    <p className={`status-value ${statusClass}`}>{statusLabel}</p>
                    <p className="status-meta">Uptime: {formatUptime(runtime.uptimeSeconds)}</p>
                </div>
            </aside>

            <section className="main-panel">
                <header className="topbar panel-animate">
                    <div>
                        <h2>Welcome back, {welcomeName}</h2>
                        <p>Monitor and manage your Midas Fate trading stack.</p>
                        {linkedMt5Account ? <p className="muted">Linked MT5 account: {linkedMt5Account}</p> : null}
                    </div>
                    <div className="topbar-actions">
                        <span className="muted">Last updated: {lastUpdated ? lastUpdated.toLocaleTimeString() : '--:--:--'}</span>
                        {isAdmin ? <button className="btn-gold" onClick={restartBot}>Restart Bot</button> : null}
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
                </header>

                <section className="kpi-grid">
                    <article className="card panel-animate delay-1">
                        <p className="card-label">Bot Status</p>
                        <p className={`card-value ${statusClass}`}>{statusLabel}</p>
                        <p className="card-meta">API status checks every 15 seconds</p>
                    </article>
                    <article className="card panel-animate delay-2">
                        <p className="card-label">Uptime</p>
                        <p className="card-value">{formatUptime(runtime.uptimeSeconds)}</p>
                        <p className="card-meta">Process id: {runtime.pid || '-'}</p>
                    </article>
                    <article className="card panel-animate delay-3">
                        <p className="card-label">Total PnL</p>
                        <p className={runtime.totalPnlUsd >= 0 ? 'card-value ok' : 'card-value bad'}>{formatUsd(runtime.totalPnlUsd)}</p>
                        <p className="card-meta">Today: {formatPct(runtime.pnlTodayPct)}</p>
                    </article>
                    <article className="card panel-animate delay-4">
                        <p className="card-label">Balance</p>
                        <p className="card-value">{formatUsd(runtime.accountBalanceUsd)}</p>
                        <p className="card-meta">Open positions: {runtime.openPositions}</p>
                    </article>
                </section>

                <section className="content-grid">
                    <article className="panel wide panel-animate delay-2">
                        <div className="panel-head">
                            <h3>Bot Overview</h3>
                            <a className="btn-outline" href="/configuration">View all configuration</a>
                        </div>

                        <div className="overview-grid">
                            <div className="overview-card">
                                <div className="overview-row"><span>Bot Name</span><strong>{runtime.botName}</strong></div>
                                <div className="overview-row"><span>Environment</span><strong>{runtime.environment}</strong></div>
                                <div className="overview-row"><span>Exchange</span><strong>{runtime.exchange}</strong></div>
                                <div className="overview-row"><span>Server Time</span><strong>{clientNow ? clientNow.toLocaleString() : 'Synchronizing...'}</strong></div>
                                <div className="overview-row"><span>Exposure</span><strong>{formatPct(runtime.exposurePct)}</strong></div>
                            </div>
                            <div className="overview-card">
                                <div className="health-row"><span>Market Data Feed</span><em className="ok">OK</em></div>
                                <div className="health-row"><span>Order Execution</span><em className="ok">OK</em></div>
                                <div className="health-row"><span>Risk Engine</span><em className="ok">OK</em></div>
                                <div className="health-row"><span>Strategy Engine</span><em className="ok">OK</em></div>
                                <div className="health-row"><span>Notifications</span><em className="ok">OK</em></div>
                            </div>
                        </div>

                        <div className="config-table">
                            <div className="table-row table-header">
                                <span>Parameter</span>
                                <span>Current Value</span>
                                <span>Description</span>
                            </div>
                            {summaryRows.map((row) => (
                                <div className="table-row" key={row.key}>
                                    <span className="param-name">{row.label}</span>
                                    <span>{row.value}</span>
                                    <span className="param-desc">{row.description}</span>
                                </div>
                            ))}
                        </div>

                        <div className="config-section-spacer" />

                        <div className="panel-head">
                            <h3>Current Configuration</h3>
                            <span className="muted">Live values loaded from /api/config</span>
                        </div>

                        <div className="config-table config-table-scroll">
                            <div className="table-row table-header">
                                <span>Setting</span>
                                <span>Value</span>
                                <span>Source</span>
                            </div>
                            {configRows.length > 0 ? (
                                configRows.map((row) => (
                                    <div className="table-row" key={row.key}>
                                        <span className="param-name">{row.label}</span>
                                        <span>{row.value}</span>
                                        <span className="param-desc">deployment/env/.env.production</span>
                                    </div>
                                ))
                            ) : (
                                <div className="table-row">
                                    <span className="param-name">No configuration loaded</span>
                                    <span>---</span>
                                    <span className="param-desc">Check deployment/env/.env.production</span>
                                </div>
                            )}
                        </div>
                    </article>

                    <article className="panel quick-actions panel-animate delay-3">
                        <h3>Quick Actions</h3>
                        {isAdmin ? (
                            <div className="seed-status-card">
                                <div className="seed-status-head">
                                    <strong>DB Seed Status</strong>
                                    <button className="btn-outline" onClick={loadSeedStatus} disabled={seedStatus.loading}>
                                        {seedStatus.loading ? 'Refreshing...' : 'Refresh'}
                                    </button>
                                </div>
                                <p className={seedStatus.completed ? 'ok' : 'bad'}>
                                    {seedStatus.completed ? 'Completed' : 'Not completed'}
                                </p>
                                {seedStatus.completed ? (
                                    <p className="muted">
                                        {seedStatus.seededAt ? `At ${seedStatus.seededAt}` : ''}
                                        {seedStatus.seededBy ? ` by ${seedStatus.seededBy}` : ''}
                                    </p>
                                ) : (
                                    <p className="muted">Run one-time seed from the DB Seed page.</p>
                                )}
                                <a className="action-btn" href="/seed">Open DB Seed Tool</a>
                            </div>
                        ) : null}
                        {isAdmin ? <button className="action-btn warning" onClick={restartBot}>Restart Bot</button> : null}
                        <button className="action-btn" onClick={reloadConfig}>Reload Configuration</button>
                        <button className="action-btn" onClick={loadRuntime}>Sync Runtime</button>
                        <button className="action-btn" onClick={backupSnapshot}>Create Backup</button>
                        <a className="action-btn" href="/status">Open Status Page</a>
                        <a className="action-btn" href="/configuration">Open Config Center</a>
                        {isAdmin ? <a className="action-btn" href="/users">Open User Management</a> : null}
                    </article>
                </section>

                {statusMessage ? (
                    <section className="toast">
                        <strong>System Message:</strong> {statusMessage}
                    </section>
                ) : null}
            </section>
        </main>
    );
}
