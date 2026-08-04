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
            'MT5_FIXED_LOT',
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
        fields: ['TV_WEBHOOK_SECRET', 'TV_WEBHOOK_ASYNC_ACK', 'TV_WEBHOOK_ASYNC_WORKERS', 'TV_WEBHOOK_ASYNC_QUEUE_SIZE', 'TV_ALLOWED_SYMBOLS', 'TV_ALLOWED_TIMEFRAMES', 'TV_ALLOWED_SOURCE_IPS', 'TV_SYMBOL_OVERRIDES'],
    },
];

const SYMBOL_OVERRIDE_FIELDS = [
    { key: 'broker_symbol', type: 'string' },
    { key: 'pip_size', type: 'number' },
    { key: 'sl_pips', type: 'number' },
    { key: 'tp_pips', type: 'number' },
    { key: 'fixed_lot', type: 'number' },
    { key: 'max_spread_pips', type: 'number' },
    { key: 'risk_pct', type: 'number' },
    { key: 'break_even_enabled', type: 'boolean' },
    { key: 'break_even_trigger_pips', type: 'number' },
    { key: 'break_even_offset_pips', type: 'number' },
    { key: 'trailing_stop', type: 'boolean' },
    { key: 'trail_activate_r', type: 'number' },
    { key: 'trail_atr_period', type: 'number' },
    { key: 'trail_atr_mult', type: 'number' },
    { key: 'trail_min_step_atr', type: 'number' },
    { key: 'staged_exit_enabled', type: 'boolean' },
    { key: 'staged_be_trigger_pips', type: 'number' },
    { key: 'staged_be_offset_pips', type: 'number' },
    { key: 'staged_trail_pips', type: 'number' },
    { key: 'staged_tp4_open', type: 'boolean' },
];

function prettyLabel(key) {
    return key.toLowerCase().replace(/_/g, ' ').replace(/\b\w/g, (x) => x.toUpperCase());
}

function parseSymbolOverrides(rawValue) {
    if (!rawValue) {
        return { data: {}, error: '' };
    }

    if (typeof rawValue === 'object') {
        return { data: rawValue || {}, error: '' };
    }

    const text = String(rawValue).trim();
    if (!text) {
        return { data: {}, error: '' };
    }

    try {
        const parsed = JSON.parse(text);
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            return { data: {}, error: 'TV_SYMBOL_OVERRIDES must be a JSON object keyed by symbol.' };
        }
        return { data: parsed, error: '' };
    } catch {
        return { data: {}, error: 'TV_SYMBOL_OVERRIDES contains invalid JSON.' };
    }
}

function parseAllowedSymbols(rawValue) {
    const text = String(rawValue || '').trim();
    if (!text) {
        return [];
    }
    return text
        .split(',')
        .map((item) => item.trim().toUpperCase())
        .filter(Boolean);
}

function stringifySymbolOverrides(data) {
    try {
        return JSON.stringify(data || {});
    } catch {
        return '{}';
    }
}

function castOverrideValue(fieldType, rawValue) {
    if (fieldType === 'boolean') {
        return Boolean(rawValue);
    }

    if (fieldType === 'number') {
        const num = Number(rawValue);
        return Number.isFinite(num) ? num : 0;
    }

    return String(rawValue || '').trim().toUpperCase();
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

    const parsedSymbolOverrides = useMemo(
        () => parseSymbolOverrides(values.TV_SYMBOL_OVERRIDES),
        [values.TV_SYMBOL_OVERRIDES],
    );

    const symbolOverrideEntries = useMemo(
        () => Object.entries(parsedSymbolOverrides.data || {}).sort(([left], [right]) => left.localeCompare(right)),
        [parsedSymbolOverrides.data],
    );

    const symbolList = useMemo(() => {
        const allowedSymbols = parseAllowedSymbols(values.TV_ALLOWED_SYMBOLS);
        const overrideSymbols = Object.keys(parsedSymbolOverrides.data || {}).map((symbol) => String(symbol).toUpperCase());
        return Array.from(new Set([...allowedSymbols, ...overrideSymbols])).sort((left, right) => left.localeCompare(right));
    }, [values.TV_ALLOWED_SYMBOLS, parsedSymbolOverrides.data]);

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

    const updateSymbolOverrideField = (symbol, fieldKey, fieldType, rawValue) => {
        setValues((prev) => {
            const parsed = parseSymbolOverrides(prev.TV_SYMBOL_OVERRIDES);
            const next = { ...(parsed.data || {}) };
            const upperSymbol = String(symbol || '').trim().toUpperCase();
            if (!upperSymbol) {
                return prev;
            }

            const existing = next[upperSymbol] && typeof next[upperSymbol] === 'object' ? { ...next[upperSymbol] } : {};
            existing[fieldKey] = castOverrideValue(fieldType, rawValue);
            next[upperSymbol] = existing;

            return {
                ...prev,
                TV_SYMBOL_OVERRIDES: stringifySymbolOverrides(next),
            };
        });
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
                                {field === 'TV_SYMBOL_OVERRIDES' ? (
                                    <textarea
                                        value={values[field] || ''}
                                        onChange={(e) => updateValue(field, e.target.value)}
                                        className="value-input value-input-mono"
                                        rows={6}
                                    />
                                ) : (
                                    <input
                                        type={/(PASSWORD|SECRET|TOKEN|KEY)/i.test(field) && !revealedSecrets[field] ? 'password' : 'text'}
                                        value={values[field] || ''}
                                        onChange={(e) => updateValue(field, e.target.value)}
                                        className="value-input"
                                    />
                                )}
                            </div>
                        ))}
                    </section>
                )}

                {!loading && activeSection === 'alerts' ? (
                    <section className="symbol-overrides-panel">
                        <h3>Per-Symbol Configuration</h3>
                        {parsedSymbolOverrides.error ? <p className="bad">{parsedSymbolOverrides.error}</p> : null}
                        {!parsedSymbolOverrides.error && symbolList.length === 0 ? (
                            <p className="muted">No symbols found. Add symbols to TV_ALLOWED_SYMBOLS first.</p>
                        ) : null}
                        {!parsedSymbolOverrides.error && symbolList.length > 0 ? (
                            <div className="symbol-overrides-grid">
                                {symbolList.map((symbol) => {
                                    const settings = parsedSymbolOverrides.data?.[symbol] || {};
                                    return (
                                        <article className="symbol-card" key={symbol}>
                                            <header className="symbol-card-header">
                                                <h4>{symbol}</h4>
                                                <span>{settings?.broker_symbol || symbol}</span>
                                            </header>
                                            <div className="symbol-settings-form">
                                                {SYMBOL_OVERRIDE_FIELDS.map((field) => (
                                                    <label className="symbol-setting-field" key={`${symbol}-${field.key}`}>
                                                        <span>{prettyLabel(field.key)}</span>
                                                        {field.type === 'boolean' ? (
                                                            <select
                                                                value={String(Boolean(settings?.[field.key]))}
                                                                onChange={(e) => updateSymbolOverrideField(symbol, field.key, field.type, e.target.value === 'true')}
                                                                className="value-input"
                                                            >
                                                                <option value="false">False</option>
                                                                <option value="true">True</option>
                                                            </select>
                                                        ) : (
                                                            <input
                                                                type={field.type === 'number' ? 'number' : 'text'}
                                                                step={field.type === 'number' ? 'any' : undefined}
                                                                value={settings?.[field.key] ?? ''}
                                                                onChange={(e) => updateSymbolOverrideField(symbol, field.key, field.type, e.target.value)}
                                                                className="value-input"
                                                            />
                                                        )}
                                                    </label>
                                                ))}
                                            </div>
                                        </article>
                                    );
                                })}
                            </div>
                        ) : null}
                    </section>
                ) : null}

                {statusMessage ? <p className="toast">{statusMessage}</p> : null}
            </section>
        </main>
    );
}