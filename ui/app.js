const currencyFormatter = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 2,
});

const percentFormatter = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 2,
});

function formatCurrency(value) {
    const amount = Number(value || 0);
    return currencyFormatter.format(amount);
}

function formatSignedCurrency(value) {
    const amount = Number(value || 0);
    const sign = amount >= 0 ? '+' : '-';
    return `${sign}${currencyFormatter.format(Math.abs(amount))}`;
}

function formatDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString();
}

async function loadDashboard() {
    try {
        const response = await fetch('/api/dashboard');
        if (!response.ok) {
            throw new Error(`Request failed with ${response.status}`);
        }
        const data = await response.json();
        renderDashboard(data);
    } catch (error) {
        document.getElementById('botStatus').textContent = 'Connection Error';
        document.getElementById('connectionBadge').textContent = 'Unable to reach bot';
        document.getElementById('statusDot').className = 'status-dot offline';
        document.getElementById('activePositionsTable').innerHTML = '<tr><td colspan="6" class="empty-state">Bot API unavailable.</td></tr>';
        document.getElementById('historicalPositionsTable').innerHTML = '<tr><td colspan="7" class="empty-state">Bot API unavailable.</td></tr>';
        console.error(error);
    }
}

function renderDashboard(data) {
    const bot = data.bot || {};
    const account = data.account || {};
    const activePositions = Array.isArray(data.active_positions) ? data.active_positions : [];
    const historicalPositions = Array.isArray(data.historical_positions) ? data.historical_positions : [];

    const statusText = bot.status || 'unknown';
    const statusMap = {
        running: { label: 'Running', className: 'status-dot online' },
        warning: { label: 'Warning', className: 'status-dot warning' },
        disabled: { label: 'Disabled', className: 'status-dot offline' },
    };
    const chosen = statusMap[statusText] || { label: 'Unknown', className: 'status-dot warning' };

    document.getElementById('botStatus').textContent = chosen.label;
    document.getElementById('statusDot').className = chosen.className;
    document.getElementById('connectionBadge').textContent = bot.connected ? 'MT5 connected' : 'MT5 disconnected';
    document.getElementById('botMode').textContent = bot.mode || 'n/a';
    document.getElementById('botConnected').textContent = bot.connected ? 'Yes' : 'No';
    document.getElementById('botUpdated').textContent = formatDate(bot.last_updated);

    document.getElementById('accountBalance').textContent = formatCurrency(account.balance || 0);
    document.getElementById('accountId').textContent = account.account_id || 'default';
    document.getElementById('accountEquity').textContent = formatCurrency(account.equity || 0);
    document.getElementById('accountCurrency').textContent = account.currency || 'USD';

    renderRows('activePositionsTable', activePositions, [
        (row) => row.symbol || '—',
        (row) => `<span class="badge ${row.side === 'BUY' ? 'buy' : 'sell'}">${row.side || '—'}</span>`,
        (row) => Number(row.volume || 0).toFixed(2),
        (row) => formatCurrency(row.open_price || 0),
        (row) => formatCurrency(row.current_price || 0),
        (row) => formatSignedCurrency(row.profit || 0),
    ]);

    renderRows('historicalPositionsTable', historicalPositions, [
        (row) => row.symbol || '—',
        (row) => `<span class="badge ${row.side === 'BUY' ? 'buy' : 'sell'}">${row.side || '—'}</span>`,
        (row) => Number(row.volume || 0).toFixed(2),
        (row) => formatCurrency(row.entry_price || 0),
        (row) => formatCurrency(row.exit_price || 0),
        (row) => formatSignedCurrency(row.pnl || 0),
        (row) => formatDate(row.close_time),
    ]);

    document.getElementById('activeCount').textContent = String(activePositions.length);
    document.getElementById('historyCount').textContent = String(historicalPositions.length);
}

function renderRows(tableId, rows, fields) {
    const tableBody = document.getElementById(tableId);
    if (!rows.length) {
        const colspan = tableId === 'activePositionsTable' ? 6 : 7;
        tableBody.innerHTML = `<tr><td colspan="${colspan}" class="empty-state">No positions available.</td></tr>`;
        return;
    }

    tableBody.innerHTML = rows.map((row) => {
        const cells = fields.map((field) => `<td>${field(row)}</td>`).join('');
        return `<tr>${cells}</tr>`;
    }).join('');
}

window.addEventListener('DOMContentLoaded', () => {
    loadDashboard();
    setInterval(loadDashboard, 15000);
});
