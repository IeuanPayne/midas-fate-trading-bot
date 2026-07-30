import { useEffect, useMemo, useState } from 'react';

const SECTIONS = [
    {
        id: 'core',
        label: 'Core',
        fields: ['MT5_ENABLED', 'MT5_LOGIN', 'MT5_PASSWORD', 'MT5_SERVER', 'TV_POSITION_POLICY'],
    },
    {
        id: 'risk',
        label: 'Risk',
        fields: [
            'MT5_USE_RISK_PCT',
            'MT5_RISK_PCT',
            'MT5_SL_PIPS',
            'MT5_TP_PIPS',
            'MAX_DAILY_LOSS_USDT',
            'MAX_DRAWDOWN_PCT',
            'MAX_CONSECUTIVE_LOSSES',
            'MAX_TRADES_PER_DAY',
        ],
    },
    {
        id: 'strategy',
        label: 'Strategy',
        fields: [
            'MT5_SIGNAL_MODEL',
            'MT5_ENTRY_ON_TOUCH',
            'MT5_RETEST_EXPIRY_BARS',
            'EMA1_LEN',
            'EMA2_LEN',
            'EMA3_LEN',
            'EMA4_LEN',
            'EMA5_LEN',
        ],
    },
    {
        id: 'alerts',
        label: 'Alerts',
        fields: ['TV_WEBHOOK_SECRET', 'TV_ALLOWED_SYMBOLS', 'TV_ALLOWED_TIMEFRAMES', 'TV_ALLOWED_SOURCE_IPS'],
    },
];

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

export default function ConfigurationPage() {
    const [activeSection, setActiveSection] = useState('core');
    const [values, setValues] = useState({});
    const [statusMessage, setStatusMessage] = useState('');
    const [loading, setLoading] = useState(true);
    const [revealedSecrets, setRevealedSecrets] = useState({});
    const [isAdmin, setIsAdmin] = useState(false);

    const loadConfig = async () => {
        setLoading(true);
        const res = await fetch('/api/config');
        const data = await res.json();
        setValues(data.values || {});
        setLoading(false);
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
        loadConfig();
        loadViewer();
    }, []);

    const activeFields = useMemo(() => {
        const section = SECTIONS.find((s) => s.id === activeSection);
        return section ? section.fields : [];
    }, [activeSection]);

    const updateValue = (key, nextValue) => {
        setValues((prev) => ({ ...prev, [key]: nextValue }));
    };

    const toggleSecretVisibility = (key) => {
        setRevealedSecrets((prev) => ({
            ...prev,
            [key]: !prev[key],
        }));
    };

    const saveChanges = async () => {
        setStatusMessage('Saving configuration...');
        const res = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(values),
        });
        const data = await res.json();
        setStatusMessage(data.message || 'Saved.');
    };

    return (
        <main className="config-page-shell">
            <section className="config-page-card">
                <header className="config-page-header">
                    <div>
                        <div className="config-brand-inline">
                            <img src="/images/MidasFateLogo.PNG" alt="Midas Fate logo" className="config-logo" />
                            <span>Midas Fate</span>
                        </div>
                        <h1>Configuration Center</h1>
                        <p>Edit runtime settings by category and save to deployment env file.</p>
                    </div>
                    <div className="status-actions">
                        <a href="/" className="btn-outline">Back to Dashboard</a>
                        {isAdmin ? <a href="/users" className="btn-outline">Manage Users</a> : null}
                        <button className="btn-gold" onClick={saveChanges}>Save All</button>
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

                <nav className="tabs-row" aria-label="Configuration sections">
                    {SECTIONS.map((section) => (
                        <button
                            key={section.id}
                            type="button"
                            onClick={() => setActiveSection(section.id)}
                            className={section.id === activeSection ? 'tab-btn active' : 'tab-btn'}
                        >
                            {section.label}
                        </button>
                    ))}
                </nav>

                {loading ? (
                    <p className="muted">Loading configuration...</p>
                ) : (
                    <section className="config-grid">
                        {activeFields.map((field) => (
                            <div className="config-field" key={field}>
                                <div className="config-field-header">
                                    <span>{prettyLabel(field)}</span>
                                    {/(PASSWORD|SECRET|TOKEN|KEY)/i.test(field) ? (
                                        <button
                                            type="button"
                                            className="secret-toggle"
                                            onClick={() => toggleSecretVisibility(field)}
                                        >
                                            {revealedSecrets[field] ? 'Hide' : 'Show'}
                                        </button>
                                    ) : null}
                                </div>
                                <input
                                    type={/(PASSWORD|SECRET|TOKEN|KEY)/i.test(field) && !revealedSecrets[field] ? 'password' : 'text'}
                                    value={values[field] || ''}
                                    onChange={(e) => updateValue(field, e.target.value)}
                                    className="value-input"
                                />
                            </div>
                        ))}
                    </section>
                )}

                {statusMessage ? <p className="toast">{statusMessage}</p> : null}
            </section>
        </main>
    );
}