import { useEffect, useMemo, useState } from 'react';

function formatDate(value) {
    if (!value) {
        return '-';
    }
    try {
        return new Date(value).toLocaleString();
    } catch {
        return String(value);
    }
}

function formatNumber(value, digits = 2) {
    const num = Number(value || 0);
    return Number.isFinite(num) ? num.toFixed(digits) : '0.00';
}

export default function PositionsPage() {
    const [activePositions, setActivePositions] = useState([]);
    const [closedPositions, setClosedPositions] = useState([]);
    const [closedSource, setClosedSource] = useState('none');
    const [closedError, setClosedError] = useState(null);
    const [loading, setLoading] = useState(true);
    const [statusMessage, setStatusMessage] = useState('');
    const [isAdmin, setIsAdmin] = useState(false);
    const [linkedMt5Account, setLinkedMt5Account] = useState('');
    const [activeMt5Account, setActiveMt5Account] = useState('');
    const [symbolFilter, setSymbolFilter] = useState('');
    const [sideFilter, setSideFilter] = useState('ALL');
    const [fromDate, setFromDate] = useState('');
    const [toDate, setToDate] = useState('');
    const [activeSortBy, setActiveSortBy] = useState('symbol');
    const [activeSortDirection, setActiveSortDirection] = useState('asc');
    const [sortBy, setSortBy] = useState('closeTime');
    const [sortDirection, setSortDirection] = useState('desc');
    const [closedPage, setClosedPage] = useState(1);
    const [closedTotalPages, setClosedTotalPages] = useState(1);
    const [closedTotalItems, setClosedTotalItems] = useState(0);
    const [closedTotalPnl, setClosedTotalPnl] = useState(0);

    const closedPageSize = 20;

    const loadViewer = async () => {
        const res = await fetch('/api/session');
        if (!res.ok) {
            return;
        }
        const data = await res.json();
        setIsAdmin(data?.user?.role === 'admin');
        setLinkedMt5Account(String(data?.user?.mt5Account || ''));
    };

    const loadPositions = async () => {
        setLoading(true);
        try {
            const query = new URLSearchParams({
                symbol: symbolFilter,
                side: sideFilter,
                from: fromDate,
                to: toDate,
                activeSortBy,
                activeSortDirection,
                sortBy,
                sortDirection,
                page: String(closedPage),
                pageSize: String(closedPageSize),
                lookbackDays: '60',
            });
            const res = await fetch(`/api/positions?${query.toString()}`);
            const data = await res.json();
            if (!res.ok) {
                setStatusMessage(data.message || 'Unable to load positions.');
                setActivePositions([]);
                setClosedPositions([]);
                setClosedTotalPages(1);
                setClosedTotalItems(0);
                setClosedTotalPnl(0);
                return;
            }

            setActivePositions(Array.isArray(data.activePositions) ? data.activePositions : []);
            setClosedPositions(Array.isArray(data.closedPositions) ? data.closedPositions : []);
            setClosedSource(String(data.closedSource || 'none'));
            setClosedError(data.closedError ? String(data.closedError) : null);
            setActiveMt5Account(String(data.activeMt5Account || ''));
            setClosedPage(Math.max(1, Number(data?.pagination?.page || 1)));
            setClosedTotalPages(Math.max(1, Number(data?.pagination?.totalPages || 1)));
            setClosedTotalItems(Math.max(0, Number(data?.pagination?.totalItems || 0)));
            setClosedTotalPnl(Number(data?.summary?.closedTotalPnl || 0));

            if (data.closedError) {
                setStatusMessage(`Closed positions feed unavailable: ${String(data.closedError)}`);
            } else {
                setStatusMessage('');
            }
        } catch {
            setStatusMessage('Unable to load positions right now.');
            setActivePositions([]);
            setClosedPositions([]);
            setClosedTotalPages(1);
            setClosedTotalItems(0);
            setClosedTotalPnl(0);
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        loadViewer();
    }, []);

    useEffect(() => {
        loadPositions();
    }, [symbolFilter, sideFilter, fromDate, toDate, activeSortBy, activeSortDirection, sortBy, sortDirection, closedPage]);

    const safeClosedPage = Math.min(Math.max(1, closedPage), closedTotalPages);

    const closedSummary = useMemo(() => {
        return {
            count: closedTotalItems,
            totalPnl: closedTotalPnl,
        };
    }, [closedTotalItems, closedTotalPnl]);

    return (
        <main className="config-page-shell">
            <section className="config-page-card users-page-card positions-page-card">
                <header className="config-page-header">
                    <div>
                        <div className="config-brand-inline">
                            <img src="/images/MidasFateLogo.PNG" alt="Midas Fate logo" className="config-logo" />
                            <span>Midas Fate</span>
                        </div>
                        <h1>Positions</h1>
                        <p>Track active trades from local state and closed trades from MT5 history.</p>
                        {linkedMt5Account ? <p className="muted">Linked MT5 account: {linkedMt5Account}</p> : null}
                        {activeMt5Account ? (
                            <p className={linkedMt5Account && linkedMt5Account !== activeMt5Account ? 'bad' : 'muted'}>
                                Live MT5 account used for history: {activeMt5Account}
                            </p>
                        ) : null}
                    </div>
                    <div className="status-actions">
                        <button className="btn-gold" onClick={loadPositions}>Refresh</button>
                        <a href="/" className="btn-outline">Back to Dashboard</a>
                        <a href="/status" className="btn-outline">Open Status</a>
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
                </header>

                <section className="positions-summary-grid">
                    <article className="overview-card">
                        <div className="overview-row"><span>Active Positions</span><strong>{activePositions.length}</strong></div>
                        <div className="overview-row"><span>Closed Positions</span><strong>{closedSummary.count}</strong></div>
                        <div className="overview-row"><span>Closed Data Source</span><strong>{closedSource.toUpperCase()}</strong></div>
                    </article>
                    <article className="overview-card">
                        <div className="overview-row"><span>Closed PnL Sum</span><strong className={closedSummary.totalPnl >= 0 ? 'ok' : 'bad'}>${formatNumber(closedSummary.totalPnl)}</strong></div>
                        <div className="overview-row"><span>Closed Feed</span><strong>{closedError ? 'DEGRADED' : 'OK'}</strong></div>
                        <div className="overview-row"><span>Last Refresh</span><strong>{loading ? 'Loading...' : new Date().toLocaleTimeString()}</strong></div>
                    </article>
                </section>

                <section className="panel positions-filters-panel">
                    <div className="panel-head">
                        <h3>Filters</h3>
                        <span className="muted">Symbol and side apply to both tables. Date range applies to closed trades.</span>
                    </div>
                    <div className="positions-filters-grid">
                        <label className="config-field">
                            <span>Symbol</span>
                            <input
                                className="value-input"
                                value={symbolFilter}
                                onChange={(e) => {
                                    setClosedPage(1);
                                    setSymbolFilter(e.target.value);
                                }}
                                placeholder="e.g. XAUUSD"
                            />
                        </label>
                        <label className="config-field">
                            <span>Side</span>
                            <select className="value-input" value={sideFilter} onChange={(e) => {
                                setClosedPage(1);
                                setSideFilter(e.target.value);
                            }}>
                                <option value="ALL">All</option>
                                <option value="BUY">BUY</option>
                                <option value="SELL">SELL</option>
                                <option value="LONG">LONG</option>
                                <option value="SHORT">SHORT</option>
                            </select>
                        </label>
                        <label className="config-field">
                            <span>Closed From</span>
                            <input
                                type="date"
                                className="value-input"
                                value={fromDate}
                                onChange={(e) => {
                                    setClosedPage(1);
                                    setFromDate(e.target.value);
                                }}
                            />
                        </label>
                        <label className="config-field">
                            <span>Closed To</span>
                            <input
                                type="date"
                                className="value-input"
                                value={toDate}
                                onChange={(e) => {
                                    setClosedPage(1);
                                    setToDate(e.target.value);
                                }}
                            />
                        </label>
                        <label className="config-field">
                            <span>Closed Sort By</span>
                            <select className="value-input" value={sortBy} onChange={(e) => {
                                setClosedPage(1);
                                setSortBy(e.target.value);
                            }}>
                                <option value="closeTime">Closed Time</option>
                                <option value="pnl">PnL</option>
                                <option value="symbol">Symbol</option>
                                <option value="side">Side</option>
                                <option value="volume">Volume</option>
                                <option value="entryPrice">Entry Price</option>
                                <option value="exitPrice">Exit Price</option>
                                <option value="reason">Reason</option>
                            </select>
                        </label>
                        <label className="config-field">
                            <span>Sort Direction</span>
                            <select className="value-input" value={sortDirection} onChange={(e) => {
                                setClosedPage(1);
                                setSortDirection(e.target.value);
                            }}>
                                <option value="desc">Descending</option>
                                <option value="asc">Ascending</option>
                            </select>
                        </label>
                        <button
                            className="btn-outline positions-reset-btn"
                            onClick={() => {
                                setClosedPage(1);
                                setSymbolFilter('');
                                setSideFilter('ALL');
                                setFromDate('');
                                setToDate('');
                                setSortBy('closeTime');
                                setSortDirection('desc');
                            }}
                        >
                            Reset Filters
                        </button>
                    </div>
                </section>

                <section className="panel positions-panel">
                    <div className="panel-head">
                        <h3>Active Positions</h3>
                        <div className="positions-sort-controls">
                            <label className="config-field inline-field">
                                <span>Sort</span>
                                <select className="value-input" value={activeSortBy} onChange={(e) => setActiveSortBy(e.target.value)}>
                                    <option value="symbol">Symbol</option>
                                    <option value="side">Side</option>
                                    <option value="qty">Qty</option>
                                    <option value="entryPrice">Entry Price</option>
                                    <option value="sl">SL</option>
                                    <option value="tp">TP</option>
                                    <option value="updatedAt">Updated</option>
                                </select>
                            </label>
                            <label className="config-field inline-field">
                                <span>Direction</span>
                                <select className="value-input" value={activeSortDirection} onChange={(e) => setActiveSortDirection(e.target.value)}>
                                    <option value="asc">Ascending</option>
                                    <option value="desc">Descending</option>
                                </select>
                            </label>
                            <span className="muted">From state DB positions table ({activePositions.length} shown)</span>
                        </div>
                    </div>
                    <section className="users-table positions-table">
                        <div className="table-row table-header positions-table-header">
                            <span>Symbol</span>
                            <span>Side</span>
                            <span>Qty</span>
                            <span>Entry</span>
                            <span>SL</span>
                            <span>TP</span>
                            <span>Updated</span>
                        </div>
                        {activePositions.length > 0 ? (
                            activePositions.map((row) => (
                                <div key={row.key} className="table-row positions-row">
                                    <span className="param-name">{row.symbol || '-'}</span>
                                    <span>{row.side || '-'}</span>
                                    <span>{formatNumber(row.qty, 4)}</span>
                                    <span>{formatNumber(row.entryPrice, 5)}</span>
                                    <span>{formatNumber(row.sl, 5)}</span>
                                    <span>{formatNumber(row.tp, 5)}</span>
                                    <span className="param-desc">{formatDate(row.updatedAt)}</span>
                                </div>
                            ))
                        ) : (
                            <div className="table-row users-empty-row">
                                <span className="param-name">No active positions</span>
                                <span className="param-desc">Open positions will appear here.</span>
                                <span />
                                <span />
                                <span />
                                <span />
                                <span />
                            </div>
                        )}
                    </section>
                </section>

                <section className="panel positions-panel">
                    <div className="panel-head">
                        <h3>Closed Positions</h3>
                        <span className="muted">From MT5 deal history ({closedTotalItems} matched)</span>
                    </div>
                    <section className="users-table positions-table">
                        <div className="table-row table-header closed-positions-table-header">
                            <span>Closed At</span>
                            <span>Symbol</span>
                            <span>Side</span>
                            <span>Volume</span>
                            <span>Entry</span>
                            <span>Exit</span>
                            <span>PnL</span>
                            <span>Reason</span>
                        </div>
                        {closedPositions.length > 0 ? (
                            closedPositions.map((row, index) => (
                                <div key={`${row.positionId}-${row.closeTime}-${index}`} className="table-row closed-positions-row">
                                    <span className="param-desc">{formatDate(row.closeTime)}</span>
                                    <span className="param-name">{row.symbol || '-'}</span>
                                    <span>{row.side || '-'}</span>
                                    <span>{formatNumber(row.volume, 4)}</span>
                                    <span>{formatNumber(row.entryPrice, 5)}</span>
                                    <span>{formatNumber(row.exitPrice, 5)}</span>
                                    <span className={Number(row.pnl || 0) >= 0 ? 'ok' : 'bad'}>${formatNumber(row.pnl)}</span>
                                    <span className="param-desc">{row.reason || 'closed'}</span>
                                </div>
                            ))
                        ) : (
                            <div className="table-row users-empty-row">
                                <span className="param-name">No closed positions available</span>
                                <span className="param-desc">Closed MT5 trades will appear here when history is accessible.</span>
                                <span />
                                <span />
                                <span />
                                <span />
                                <span />
                                <span />
                            </div>
                        )}
                    </section>
                    <div className="positions-pagination">
                        <button
                            className="btn-outline"
                            onClick={() => setClosedPage((page) => Math.max(1, page - 1))}
                            disabled={safeClosedPage <= 1}
                        >
                            Previous
                        </button>
                        <span className="muted">Page {safeClosedPage} of {closedTotalPages}</span>
                        <button
                            className="btn-outline"
                            onClick={() => setClosedPage((page) => Math.min(closedTotalPages, page + 1))}
                            disabled={safeClosedPage >= closedTotalPages}
                        >
                            Next
                        </button>
                    </div>
                </section>

                {loading ? <p className="muted">Loading positions...</p> : null}
                {statusMessage ? <p className="toast">{statusMessage}</p> : null}
            </section>
        </main>
    );
}
