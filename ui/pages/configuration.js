import { useEffect, useMemo, useState } from 'react';

const SECTIONS = [
    {
        id: 'core',
        label: 'Core',
        fields: ['MT5_ENABLED', 'MT5_LOGIN', 'MT5_PASSWORD', 'MT5_SERVER', 'MT5_SYMBOL', 'TV_POSITION_POLICY'],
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

    const loadConfig = async () => {
        setLoading(true);
        const res = await fetch('/api/config');
        const data = await res.json();
        setValues(data.values || {});
        setLoading(false);
    };

    useEffect(() => {
        loadConfig();
    }, []);

    const activeFields = useMemo(() => {
        const section = SECTIONS.find((s) => s.id === activeSection);
        return section ? section.fields : [];
    }, [activeSection]);

    const configRows = useMemo(() => {
        return Object.entries(values)
            .sort(([leftKey], [rightKey]) => leftKey.localeCompare(rightKey))
            .map(([key, value]) => ({
                key,
                label: prettyLabel(key),
                value: maskConfigValue(key, value),
            }));
    }, [values]);

    const updateValue = (key, nextValue) => {
        setValues((prev) => ({ ...prev, [key]: nextValue }));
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
                        <button className="btn-gold" onClick={saveChanges}>Save All</button>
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

                <div className="panel-head" style={{ marginTop: '2px' }}>
                    <h3>Current Configuration</h3>
                    <span className="muted">Read-only values loaded from /api/config</span>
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

                {loading ? (
                    <p className="muted">Loading configuration...</p>
                ) : (
                    <section className="config-grid">
                        {activeFields.map((field) => (
                            <label className="config-field" key={field}>
                                <span>{prettyLabel(field)}</span>
                                <input
                                    value={values[field] || ''}
                                    onChange={(e) => updateValue(field, e.target.value)}
                                    className="value-input"
                                />
                            </label>
                        ))}
                    </section>
                )}

                {statusMessage ? <p className="toast">{statusMessage}</p> : null}
            </section>
        </main>
    );
}