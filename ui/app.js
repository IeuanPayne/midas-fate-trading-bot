const currencyFormatter = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 2,
});

const AUTH_USERNAME = 'admin';
const AUTH_PASSWORD = 'MidasFate2026!';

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

function isAuthenticated() {
    return sessionStorage.getItem('midasfate-auth') === 'true';
}

function setAuthenticated(value) {
    sessionStorage.setItem('midasfate-auth', value ? 'true' : 'false');
}

function showLogin() {
    document.getElementById('loginScreen').classList.remove('hidden');
    document.getElementById('dashboardShell').classList.add('hidden');
}

function showDashboard() {
    document.getElementById('loginScreen').classList.add('hidden');
    document.getElementById('dashboardShell').classList.remove('hidden');
}

function renderActivity(activity) {
    const list = document.getElementById('activityFeed');
    if (!Array.isArray(activity) || !activity.length) {
        list.innerHTML = '<li><span class="empty-state">No recent activity.</span></li>';
        document.getElementById('activityCount').textContent = '0';
        return;
    }

    list.innerHTML = activity.map((item) => {
        const type = item.type || 'event';
        const symbol = item.symbol || '—';
        const pnl = formatSignedCurrency(item.pnl || 0);
        const ts = formatDate(item.timestamp);
        return `<li><div><span class="type">${type}</span><div>${symbol} · ${item.side || '—'}</div></div><div><strong>${pnl}</strong><div>${ts}</div></div></li>`;
    }).join('');
    document.getElementById('activityCount').textContent = String(activity.length);
}

async function loadDashboard() {
    if (!isAuthenticated()) {
        showLogin();
        return;
    }
    showDashboard();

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
        renderActivity([]);
        console.error(error);
    }
}

function renderDashboard(data) {
    const bot = data.bot || {};
    const account = data.account || {};
    const summary = data.summary || {};
    const activePositions = Array.isArray(data.active_positions) ? data.active_positions : [];
    const historicalPositions = Array.isArray(data.historical_positions) ? data.historical_positions : [];
    const activity = Array.isArray(data.activity) ? data.activity : [];
    const healthChecks = bot.health_checks || {};

    const statusText = bot.status || 'unknown';
    const statusMap = {
        running: { label: 'Running', className: 'status-dot online' },
        warning: { label: 'Warning', className: 'status-dot warning' },
        disabled: { label: 'Disabled', className: 'status-dot offline' },
    };
    const chosen = statusMap[statusText] || { label: 'Unknown', className: 'status-dot warning' };
    const healthLabel = bot.health === 'healthy' ? 'Healthy' : 'Warning';
    const healthClass = bot.health === 'healthy' ? 'status-positive' : 'status-warning';

    document.getElementById('botStatus').textContent = chosen.label;
    document.getElementById('statusDot').className = chosen.className;
    document.getElementById('connectionBadge').textContent = bot.connected ? 'MT5 connected' : 'MT5 disconnected';
    document.getElementById('botMode').textContent = bot.mode || 'n/a';
    document.getElementById('botConnected').textContent = bot.connected ? 'Yes' : 'No';
    document.getElementById('botUpdated').textContent = formatDate(bot.last_updated);
    document.getElementById('systemHealthStatus').textContent = healthLabel;
    document.getElementById('systemHealthStatus').className = `table-count ${healthClass}`;
    document.getElementById('uptimeValue').textContent = `${Math.max(0, Number(bot.uptime_seconds || 0))}s`;
    document.getElementById('strategyValue').textContent = bot.strategy || 'n/a';
    document.getElementById('sessionValue').textContent = bot.session || 'n/a';
    document.getElementById('lastErrorValue').textContent = bot.last_error || 'No issues';
    document.getElementById('riskModeValue').textContent = bot.risk_mode || 'n/a';
    document.getElementById('mt5WatchValue').textContent = healthChecks.mt5_connection ? 'Online' : 'Offline';

    document.getElementById('accountBalance').textContent = formatCurrency(account.balance || 0);
    document.getElementById('accountId').textContent = account.account_id || 'default';
    document.getElementById('accountEquity').textContent = formatCurrency(account.equity || 0);
    document.getElementById('accountCurrency').textContent = account.currency || 'USD';

    document.getElementById('openPnl').textContent = formatCurrency(summary.open_pnl || 0);
    document.getElementById('netPnl').textContent = formatCurrency(summary.net_pnl || 0);
    document.getElementById('openPositions').textContent = String(summary.open_positions || activePositions.length || 0);
    document.getElementById('totalTrades').textContent = String(summary.total_trades || historicalPositions.length || 0);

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

    renderActivity(activity);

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

function handleLogin(event) {
    event.preventDefault();
    const username = document.getElementById('usernameInput').value.trim();
    const password = document.getElementById('passwordInput').value;
    const error = document.getElementById('loginError');

    if (username === AUTH_USERNAME && password === AUTH_PASSWORD) {
        setAuthenticated(true);
        error.textContent = '';
        loadDashboard();
        return;
    }

    error.textContent = 'Invalid username or password';
}

function handleLogout() {
    setAuthenticated(false);
    document.getElementById('passwordInput').value = '';
    showLogin();
}

window.addEventListener('DOMContentLoaded', () => {
    document.getElementById('loginForm').addEventListener('submit', handleLogin);
    document.getElementById('logoutButton').addEventListener('click', handleLogout);
    if (isAuthenticated()) {
        showDashboard();
    }
    loadDashboard();
    setInterval(loadDashboard, 15000);
});
