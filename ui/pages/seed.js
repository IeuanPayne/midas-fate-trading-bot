import { useEffect, useState } from 'react';

export default function SeedConfigPage() {
    const [isAdmin, setIsAdmin] = useState(false);
    const [loading, setLoading] = useState(true);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [forceReseed, setForceReseed] = useState(false);
    const [statusMessage, setStatusMessage] = useState('');

    useEffect(() => {
        const loadViewer = async () => {
            try {
                const res = await fetch('/api/session');
                if (!res.ok) {
                    setLoading(false);
                    return;
                }
                const data = await res.json();
                setIsAdmin(data?.user?.role === 'admin');
            } catch {
                setIsAdmin(false);
            } finally {
                setLoading(false);
            }
        };

        loadViewer();
    }, []);

    const runSeed = async () => {
        setIsSubmitting(true);
        setStatusMessage('Seeding database from env...');

        try {
            const query = forceReseed ? '?force=true' : '';
            const res = await fetch(`/api/seed-config-from-env${query}`, {
                method: 'POST',
            });
            const data = await res.json();

            if (!res.ok) {
                setStatusMessage(data.message || 'Seed request failed.');
                return;
            }

            const seeded = data.seeded || {};
            setStatusMessage(
                `Seed completed. ui_config keys: ${seeded.uiConfigKeys || 0}, MT5 profiles: ${seeded.mt5Profiles || 0}, MT5 accounts: ${seeded.mt5Accounts || 0}.`,
            );
        } catch {
            setStatusMessage('Seed request failed.');
        } finally {
            setIsSubmitting(false);
        }
    };

    if (loading) {
        return (
            <main className="config-page-shell">
                <section className="config-page-card">
                    <p className="muted">Loading...</p>
                </section>
            </main>
        );
    }

    if (!isAdmin) {
        return (
            <main className="config-page-shell">
                <section className="config-page-card">
                    <h1>Database Seed Tool</h1>
                    <p className="bad">Admin access required.</p>
                    <div className="status-actions">
                        <a href="/" className="btn-outline">Back to Dashboard</a>
                    </div>
                </section>
            </main>
        );
    }

    return (
        <main className="config-page-shell">
            <section className="config-page-card seed-page-card">
                <header className="config-page-header">
                    <div>
                        <h1>Database Seed Tool</h1>
                        <p>
                            One-time bootstrap: copy runtime settings from env into SQLite keys
                            runtime_state.ui_config and runtime_state.mt5_account_profiles.
                        </p>
                    </div>
                    <div className="status-actions">
                        <a href="/configuration" className="btn-outline">Back to Configuration</a>
                        <a href="/" className="btn-outline">Dashboard</a>
                    </div>
                </header>

                <section className="audit-panel">
                    <h3>Seed Controls</h3>
                    <label className="seed-toggle-row" htmlFor="forceReseed">
                        <input
                            id="forceReseed"
                            type="checkbox"
                            checked={forceReseed}
                            onChange={(event) => setForceReseed(event.target.checked)}
                        />
                        <span>Force reseed (overwrites DB values from current env)</span>
                    </label>

                    <div className="status-actions">
                        <button className="btn-gold" type="button" onClick={runSeed} disabled={isSubmitting}>
                            {isSubmitting ? 'Seeding...' : 'Seed DB From Env'}
                        </button>
                    </div>
                </section>

                {statusMessage ? <p className="toast">{statusMessage}</p> : null}
            </section>
        </main>
    );
}
