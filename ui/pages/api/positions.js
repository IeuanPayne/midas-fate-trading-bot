import fs from 'fs';
import path from 'path';
import { execFileSync } from 'child_process';

import Database from 'better-sqlite3';
import { readSessionCookie, verifySessionToken } from '../../lib/auth.js';
import { loadUsers } from '../../lib/userStore.js';

import {
    getDeploymentEnvPath,
    getProjectRoot,
    parseEnvFile,
    resolveMainMt5Account,
    resolveMt5Credentials,
    resolvePythonExecutable,
} from '../../lib/serverRuntime.js';

function getQueryString(query, key, fallback = '') {
    const raw = query?.[key];
    if (Array.isArray(raw)) {
        return String(raw[0] || fallback);
    }
    if (raw === undefined || raw === null) {
        return fallback;
    }
    return String(raw);
}

function toPositiveInteger(value, fallback, maxValue) {
    const parsed = Number.parseInt(String(value || ''), 10);
    if (!Number.isFinite(parsed) || parsed <= 0) {
        return fallback;
    }
    return Math.min(parsed, maxValue);
}

function parseTimestamp(value, endOfDay = false) {
    const text = String(value || '').trim();
    if (!text) {
        return null;
    }
    const suffix = endOfDay ? 'T23:59:59.999' : 'T00:00:00';
    const timestamp = Date.parse(`${text}${suffix}`);
    return Number.isFinite(timestamp) ? timestamp : null;
}

function normalizeSideFilter(value) {
    const side = String(value || 'ALL').trim().toUpperCase();
    return ['ALL', 'BUY', 'SELL', 'LONG', 'SHORT'].includes(side) ? side : 'ALL';
}

function normalizeSortDirection(value) {
    const direction = String(value || 'desc').trim().toLowerCase();
    return direction === 'asc' ? 'asc' : 'desc';
}

function normalizeClosedSortBy(value) {
    const sortBy = String(value || 'closeTime').trim();
    return ['closeTime', 'symbol', 'side', 'volume', 'entryPrice', 'exitPrice', 'pnl', 'reason'].includes(sortBy)
        ? sortBy
        : 'closeTime';
}

function normalizeActiveSortBy(value) {
    const sortBy = String(value || 'symbol').trim();
    return ['symbol', 'side', 'qty', 'entryPrice', 'sl', 'tp', 'updatedAt'].includes(sortBy)
        ? sortBy
        : 'symbol';
}

function filterBySymbolAndSide(items, symbolFilter, sideFilter) {
    const normalizedSymbol = String(symbolFilter || '').trim().toUpperCase();
    return items.filter((item) => {
        const symbol = String(item.symbol || '').toUpperCase();
        const side = String(item.side || '').toUpperCase();

        if (normalizedSymbol && !symbol.includes(normalizedSymbol)) {
            return false;
        }

        if (sideFilter !== 'ALL' && side !== sideFilter) {
            return false;
        }

        return true;
    });
}

function filterClosedByDate(items, fromTimestamp, toTimestamp) {
    if (fromTimestamp === null && toTimestamp === null) {
        return items;
    }

    return items.filter((item) => {
        const timestamp = Date.parse(String(item.closeTime || ''));
        if (!Number.isFinite(timestamp)) {
            return false;
        }
        if (fromTimestamp !== null && timestamp < fromTimestamp) {
            return false;
        }
        if (toTimestamp !== null && timestamp > toTimestamp) {
            return false;
        }
        return true;
    });
}

function sortClosedPositions(items, sortBy, sortDirection) {
    const direction = sortDirection === 'asc' ? 1 : -1;
    const rows = items.slice();

    rows.sort((left, right) => {
        if (sortBy === 'closeTime') {
            const leftValue = Date.parse(String(left.closeTime || ''));
            const rightValue = Date.parse(String(right.closeTime || ''));
            return (toNumber(leftValue, 0) - toNumber(rightValue, 0)) * direction;
        }

        if (sortBy === 'volume' || sortBy === 'entryPrice' || sortBy === 'exitPrice' || sortBy === 'pnl') {
            const leftValue = toNumber(left[sortBy], 0);
            const rightValue = toNumber(right[sortBy], 0);
            return (leftValue - rightValue) * direction;
        }

        const leftText = String(left[sortBy] || '').toUpperCase();
        const rightText = String(right[sortBy] || '').toUpperCase();
        return leftText.localeCompare(rightText) * direction;
    });

    return rows;
}

function sortActivePositions(items, sortBy, sortDirection) {
    const direction = sortDirection === 'asc' ? 1 : -1;
    const rows = items.slice();

    rows.sort((left, right) => {
        if (sortBy === 'qty' || sortBy === 'entryPrice' || sortBy === 'sl' || sortBy === 'tp') {
            const leftValue = toNumber(left[sortBy], 0);
            const rightValue = toNumber(right[sortBy], 0);
            return (leftValue - rightValue) * direction;
        }

        if (sortBy === 'updatedAt') {
            const leftValue = Date.parse(String(left.updatedAt || ''));
            const rightValue = Date.parse(String(right.updatedAt || ''));
            return (toNumber(leftValue, 0) - toNumber(rightValue, 0)) * direction;
        }

        const leftText = String(left[sortBy] || '').toUpperCase();
        const rightText = String(right[sortBy] || '').toUpperCase();
        return leftText.localeCompare(rightText) * direction;
    });

    return rows;
}

function resolveStateDbPath(envMap, projectRoot) {
    const raw = String(envMap.MT5_STATE_FILE || 'mt5_trading_state.db').trim();
    if (!raw) {
        return path.join(projectRoot, 'mt5_trading_state.db');
    }
    if (path.isAbsolute(raw)) {
        return raw;
    }
    return path.join(projectRoot, raw);
}

function toNumber(value, fallback = 0) {
    const next = Number(value);
    return Number.isFinite(next) ? next : fallback;
}

function normalizeActivePosition(key, payload) {
    const data = payload && typeof payload === 'object' && !Array.isArray(payload) ? payload : {};
    const rawKey = String(key || '');
    const unscopedKey = rawKey.includes('|') ? rawKey.split('|', 2)[1] : rawKey;
    const symbol = String(data.symbol || unscopedKey.split(':', 1)[0] || '').toUpperCase();

    return {
        key: String(key || symbol || ''),
        symbol,
        side: String(data.side || 'UNKNOWN').toUpperCase(),
        qty: toNumber(data.qty, 0),
        entryPrice: toNumber(data.entry_price, 0),
        sl: toNumber(data.sl, 0),
        tp: toNumber(data.tp, 0),
        updatedAt: String(data.updated_at || ''),
        timeframe: String(data.timeframe || ''),
        stagedExitEnabled: Boolean(data.staged_exit_enabled),
        raw: data,
    };
}

function readAccountScopeFromPositionKey(positionKey) {
    const text = String(positionKey || '').trim();
    if (!text || !text.includes('|')) {
        return '';
    }
    return text.split('|', 1)[0].trim();
}

function readActivePositions(stateDbPath, preferredAccount = '', requirePreferredAccount = false) {
    if (!stateDbPath || !path.isAbsolute(stateDbPath) || !Database) {
        return [];
    }
    if (!fs.existsSync(stateDbPath)) {
        return [];
    }

    const db = new Database(stateDbPath, { readonly: true, fileMustExist: true });
    try {
        const hasPositionsTable = db
            .prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'positions'")
            .get();
        if (!hasPositionsTable) {
            return [];
        }

        const normalizedPreferredAccount = String(preferredAccount || '').trim();
        const rows = db.prepare('SELECT symbol, payload FROM positions').all();
        return rows
            .map((row) => {
                try {
                    const normalized = normalizeActivePosition(row.symbol, JSON.parse(String(row.payload || '{}')));
                    const payloadAccountKey = String(normalized?.raw?.account_key || '').trim();
                    const scopedAccountKey = readAccountScopeFromPositionKey(row.symbol);
                    const accountKey = payloadAccountKey || scopedAccountKey;
                    return {
                        ...normalized,
                        accountKey,
                    };
                } catch {
                    const normalized = normalizeActivePosition(row.symbol, {});
                    const scopedAccountKey = readAccountScopeFromPositionKey(row.symbol);
                    return {
                        ...normalized,
                        accountKey: scopedAccountKey,
                    };
                }
            })
            .filter((position) => {
                if (!normalizedPreferredAccount) {
                    return !requirePreferredAccount;
                }

                return String(position.accountKey || '').trim() === normalizedPreferredAccount;
            })
            .sort((left, right) => left.symbol.localeCompare(right.symbol));
    } finally {
        db.close();
    }
}

function readClosedPositionsViaMt5({ envMap, projectRoot, lookbackDays, maxItems, credentials }) {
    const pythonBin = resolvePythonExecutable(projectRoot, envMap);
    const script = `
import json
import os
import sys
from datetime import datetime, timedelta, timezone

try:
    import MetaTrader5 as mt5
except Exception:
    print(json.dumps({'ok': False, 'error': 'mt5_import_failed', 'closed': []}))
    raise SystemExit(0)

login_raw = str(sys.argv[1]).strip()
password = str(sys.argv[2])
server = str(sys.argv[3]).strip()
terminal_path = str(sys.argv[4]).strip()
lookback_days = int(sys.argv[5])
max_items = int(sys.argv[6])

if not login_raw or not password or not server:
    print(json.dumps({'ok': False, 'error': 'mt5_missing_credentials', 'closed': []}))
    raise SystemExit(0)

try:
    login = int(login_raw)
except Exception:
    print(json.dumps({'ok': False, 'error': 'mt5_invalid_login', 'closed': []}))
    raise SystemExit(0)

initialize_ok = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
if not initialize_ok:
    print(json.dumps({'ok': False, 'error': 'mt5_initialize_failed', 'closed': []}))
    raise SystemExit(0)

try:
    if not mt5.login(login, password=password, server=server):
        print(json.dumps({'ok': False, 'error': 'mt5_login_failed', 'closed': []}))
        raise SystemExit(0)

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=max(1, lookback_days))
    deals = mt5.history_deals_get(start, end) or []

    entry_in = int(getattr(mt5, 'DEAL_ENTRY_IN', 0))
    entry_out = int(getattr(mt5, 'DEAL_ENTRY_OUT', 1))
    entry_out_by = int(getattr(mt5, 'DEAL_ENTRY_OUT_BY', 3))
    buy_type = int(getattr(mt5, 'DEAL_TYPE_BUY', 0))

    by_position = {}
    for d in deals:
        position_id = int(getattr(d, 'position_id', 0) or 0)
        if position_id <= 0:
            continue
        bucket = by_position.setdefault(position_id, {'in': None, 'outs': []})
        entry_code = int(getattr(d, 'entry', -1))
        if entry_code == entry_in:
            current_in = bucket.get('in')
            if current_in is None or int(getattr(d, 'time_msc', 0) or 0) < int(getattr(current_in, 'time_msc', 0) or 0):
                bucket['in'] = d
        elif entry_code in (entry_out, entry_out_by):
            bucket['outs'].append(d)

    closed = []
    for position_id, data in by_position.items():
        in_deal = data.get('in')
        outs = data.get('outs') or []
        if in_deal is None or not outs:
            continue

        outs.sort(key=lambda item: int(getattr(item, 'time_msc', 0) or 0), reverse=True)
        out_deal = outs[0]

        symbol = str(getattr(out_deal, 'symbol', '') or '').upper()
        side = 'BUY' if int(getattr(in_deal, 'type', -1)) == buy_type else 'SELL'
        volume = float(getattr(out_deal, 'volume', 0.0) or 0.0)
        entry_price = float(getattr(in_deal, 'price', 0.0) or 0.0)
        exit_price = float(getattr(out_deal, 'price', 0.0) or 0.0)
        profit = float(getattr(out_deal, 'profit', 0.0) or 0.0)
        commission = float(getattr(out_deal, 'commission', 0.0) or 0.0)
        swap = float(getattr(out_deal, 'swap', 0.0) or 0.0)
        pnl = profit + commission + swap
        close_ts = datetime.fromtimestamp(int(getattr(out_deal, 'time', 0) or 0), tz=timezone.utc).isoformat()
        reason = str(getattr(out_deal, 'comment', '') or 'closed')
        magic = int(getattr(out_deal, 'magic', 0) or 0)

        closed.append({
            'positionId': position_id,
            'symbol': symbol,
            'side': side,
            'volume': volume,
            'entryPrice': entry_price,
            'exitPrice': exit_price,
            'pnl': pnl,
            'closeTime': close_ts,
            'reason': reason,
            'magic': magic,
        })

    closed.sort(key=lambda item: item.get('closeTime', ''), reverse=True)
    print(json.dumps({'ok': True, 'closed': closed[:max_items]}))
finally:
    mt5.shutdown()
`;

    const output = execFileSync(
        pythonBin,
        [
            '-c',
            script,
            String(credentials?.login || ''),
            String(credentials?.password || ''),
            String(credentials?.server || ''),
            String(credentials?.terminalPath || ''),
            String(lookbackDays),
            String(maxItems),
        ],
        {
            encoding: 'utf8',
            cwd: projectRoot,
            env: {
                ...process.env,
                PYTHONPATH: projectRoot,
            },
        },
    ).trim();

    if (!output) {
        return { closedPositions: [], closedSource: 'mt5', closedError: 'empty_response' };
    }

    const parsed = JSON.parse(output);
    if (!parsed || parsed.ok !== true || !Array.isArray(parsed.closed)) {
        return {
            closedPositions: [],
            closedSource: 'mt5',
            closedError: String(parsed?.error || 'unavailable'),
        };
    }

    return {
        closedPositions: parsed.closed.map((item) => ({
            positionId: Number(item.positionId || 0),
            symbol: String(item.symbol || ''),
            side: String(item.side || 'UNKNOWN').toUpperCase(),
            volume: toNumber(item.volume, 0),
            entryPrice: toNumber(item.entryPrice, 0),
            exitPrice: toNumber(item.exitPrice, 0),
            pnl: toNumber(item.pnl, 0),
            closeTime: String(item.closeTime || ''),
            reason: String(item.reason || 'closed'),
            magic: Number(item.magic || 0),
        })),
        closedSource: 'mt5',
        closedError: null,
    };
}

export default async function handler(req, res) {
    if (req.method !== 'GET') {
        res.status(405).json({ message: 'Method not allowed' });
        return;
    }

    try {
        const token = readSessionCookie({
            cookies: {
                get: (name) => ({ value: req.cookies?.[name] || '' }),
            },
        });
        const session = await verifySessionToken(token);
        if (!session) {
            res.status(401).json({ message: 'Not authenticated.' });
            return;
        }

        const matchedUser = loadUsers().find((user) => user.username.toLowerCase() === session.username.toLowerCase());
        let assignedAccount = String(matchedUser?.mt5Account || '').trim();

        const symbolFilter = getQueryString(req.query, 'symbol', '').trim();
        const sideFilter = normalizeSideFilter(getQueryString(req.query, 'side', 'ALL'));
        const fromDate = getQueryString(req.query, 'from', '').trim();
        const toDate = getQueryString(req.query, 'to', '').trim();
        const activeSortBy = normalizeActiveSortBy(getQueryString(req.query, 'activeSortBy', 'symbol'));
        const activeSortDirection = normalizeSortDirection(getQueryString(req.query, 'activeSortDirection', 'asc'));
        const sortBy = normalizeClosedSortBy(getQueryString(req.query, 'sortBy', 'closeTime'));
        const sortDirection = normalizeSortDirection(getQueryString(req.query, 'sortDirection', 'desc'));
        const page = toPositiveInteger(getQueryString(req.query, 'page', '1'), 1, 100000);
        const pageSize = toPositiveInteger(getQueryString(req.query, 'pageSize', '20'), 20, 200);
        const lookbackDays = toPositiveInteger(getQueryString(req.query, 'lookbackDays', '60'), 60, 365);

        const fromTimestamp = parseTimestamp(fromDate, false);
        const toTimestamp = parseTimestamp(toDate, true);

        const projectRoot = getProjectRoot();
        const envMap = parseEnvFile(getDeploymentEnvPath());
        const stateDbPath = resolveStateDbPath(envMap, projectRoot);
        const defaultAdminUsername = String(process.env.ADMIN_USERNAME || 'admin').trim().toLowerCase();
        if (!assignedAccount && session.role === 'admin' && session.username.toLowerCase() === defaultAdminUsername) {
            assignedAccount = resolveMainMt5Account(envMap, stateDbPath);
        }
        const hasAssignedAccount = Boolean(assignedAccount);
        const mt5Credentials = hasAssignedAccount
            ? resolveMt5Credentials(envMap, stateDbPath, assignedAccount)
            : { account: '', login: '', password: '', server: '', terminalPath: '' };
        const accountResolutionMismatch = hasAssignedAccount
            && String(mt5Credentials.account || '').trim() !== assignedAccount;

        const rawActivePositions = readActivePositions(stateDbPath, assignedAccount, true);
        const filteredActive = filterBySymbolAndSide(rawActivePositions, symbolFilter, sideFilter);
        const activePositions = sortActivePositions(filteredActive, activeSortBy, activeSortDirection);

        const fetchWindow = Math.min(5000, Math.max(500, page * pageSize * 3));
        let closedPositions = [];
        let closedSource = 'none';
        let closedError = null;

        if (!hasAssignedAccount) {
            closedError = 'mt5_account_unassigned';
        } else if (accountResolutionMismatch) {
            closedError = 'mt5_account_profile_unresolved';
        } else {
            closedSource = 'mt5';
            try {
                const closed = readClosedPositionsViaMt5({
                    envMap,
                    projectRoot,
                    lookbackDays,
                    maxItems: fetchWindow,
                    credentials: mt5Credentials,
                });
                closedPositions = closed.closedPositions;
                closedSource = closed.closedSource;
                closedError = closed.closedError;
            } catch {
                closedPositions = [];
                closedSource = 'mt5';
                closedError = 'history_unavailable';
            }
        }

        const symbolAndSideFiltered = filterBySymbolAndSide(closedPositions, symbolFilter, sideFilter);
        const filteredClosed = filterClosedByDate(symbolAndSideFiltered, fromTimestamp, toTimestamp);
        const sortedClosed = sortClosedPositions(filteredClosed, sortBy, sortDirection);

        const totalItems = sortedClosed.length;
        const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
        const safePage = Math.min(Math.max(1, page), totalPages);
        const offset = (safePage - 1) * pageSize;
        const pagedClosed = sortedClosed.slice(offset, offset + pageSize);
        const closedTotalPnl = sortedClosed.reduce((sum, row) => sum + toNumber(row.pnl, 0), 0);

        res.status(200).json({
            activePositions,
            closedPositions: pagedClosed,
            closedSource,
            closedError,
            stateDbPath,
            activeMt5Account: assignedAccount,
            pagination: {
                page: safePage,
                pageSize,
                totalItems,
                totalPages,
            },
            filters: {
                symbol: symbolFilter,
                side: sideFilter,
                from: fromDate,
                to: toDate,
                activeSortBy,
                activeSortDirection,
                sortBy,
                sortDirection,
                lookbackDays,
            },
            summary: {
                activeCount: activePositions.length,
                closedCount: totalItems,
                closedTotalPnl,
            },
        });
    } catch (error) {
        res.status(500).json({
            message: error.message || 'Unable to load positions.',
            activePositions: [],
            closedPositions: [],
            closedSource: 'none',
            closedError: 'load_failed',
        });
    }
}
