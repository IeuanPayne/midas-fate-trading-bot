import fs from 'fs';
import path from 'path';
import { execFileSync } from 'child_process';
import crypto from 'crypto';

export function getProjectRoot() {
    let current = process.cwd();
    while (true) {
        if (
            fs.existsSync(path.join(current, 'ui', 'package.json')) &&
            (fs.existsSync(path.join(current, 'trading_bot')) || fs.existsSync(path.join(current, 'deployment')))
        ) {
            return current;
        }

        const parent = path.dirname(current);
        if (parent === current) {
            return path.join(process.cwd(), '..');
        }
        current = parent;
    }
}

export function getDeploymentEnvPath() {
    return path.join(getProjectRoot(), 'deployment', 'env', '.env.production');
}

export function parseEnvFile(envPath) {
    if (!fs.existsSync(envPath)) {
        return {};
    }

    const text = fs.readFileSync(envPath, 'utf8');
    const result = {};

    for (const rawLine of text.split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line || line.startsWith('#')) {
            continue;
        }

        const sep = line.indexOf('=');
        if (sep <= 0) {
            continue;
        }

        const key = line.slice(0, sep).trim();
        let value = line.slice(sep + 1).trim();
        if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
            value = value.slice(1, -1);
        }
        result[key] = value;
    }

    return result;
}

export function isBotProcessCommand(command) {
    if (typeof command !== 'string') {
        return false;
    }

    const normalized = command.trim();
    if (!normalized) {
        return false;
    }

    if (/\bgrep\b/i.test(normalized)) {
        return false;
    }

    const tokens = normalized.split(/\s+/).filter(Boolean);
    let cursor = 0;

    // Skip a leading `env` and inline env assignments (for commands like `PYTHONPATH=... python -m ...`).
    if (tokens[cursor] && tokens[cursor].toLowerCase() === 'env') {
        cursor += 1;
    }
    while (tokens[cursor] && /^[A-Za-z_][A-Za-z0-9_]*=.*/.test(tokens[cursor])) {
        cursor += 1;
    }

    const leadingToken = (tokens[cursor] || '').replace(/^['\"]|['\"]$/g, '');
    const looksLikePythonInterpreter = /(?:^|[\\/])(python|python3|py)(?:\d+(?:\.\d+)?)?(?:\.exe)?$/i.test(leadingToken);
    if (!looksLikePythonInterpreter) {
        return false;
    }

    return /(?:^|\s)(?:-m\s+)?trading_bot(?:\.bot)?(?:\/bot\.py)?\b/i.test(normalized) || /(?:^|[\\/])trading_bot[\\/]bot\.py\b/i.test(normalized);
}

export function parsePsEtimeToSeconds(value) {
    if (typeof value !== 'string') {
        return 0;
    }

    const text = value.trim();
    if (!text) {
        return 0;
    }

    let days = 0;
    let clock = text;

    if (text.includes('-')) {
        const [dayPart, timePart] = text.split('-', 2);
        days = Number(dayPart);
        clock = timePart || '';
    }

    const parts = clock.split(':').map((part) => Number(part));
    if (!parts.length || parts.some((part) => Number.isNaN(part))) {
        return 0;
    }

    let hours = 0;
    let minutes = 0;
    let seconds = 0;

    if (parts.length === 3) {
        [hours, minutes, seconds] = parts;
    } else if (parts.length === 2) {
        [minutes, seconds] = parts;
    } else if (parts.length === 1) {
        [seconds] = parts;
    } else {
        return 0;
    }

    if ([days, hours, minutes, seconds].some((part) => Number.isNaN(part) || part < 0)) {
        return 0;
    }

    return (days * 86400) + (hours * 3600) + (minutes * 60) + seconds;
}

function findBotProcessFromPsLines(lines, parseMatch) {
    for (const line of lines) {
        if (line.includes('grep')) {
            continue;
        }

        const parsed = parseMatch(line);
        if (!parsed) {
            continue;
        }

        if (!isBotProcessCommand(parsed.command)) {
            continue;
        }

        return {
            running: true,
            pid: parsed.pid,
            uptimeSeconds: parsed.uptimeSeconds,
            command: parsed.command,
            platform: process.platform,
        };
    }

    return null;
}

function detectProcessLinux() {
    try {
        const gnuOutput = execFileSync('bash', ['-lc', 'ps -eo pid,etimes,command'], { encoding: 'utf8' });
        const gnuLines = gnuOutput.split(/\r?\n/).slice(1).filter(Boolean);
        const gnuResult = findBotProcessFromPsLines(gnuLines, (line) => {
            const match = line.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/);
            if (!match) {
                return null;
            }

            return {
                pid: Number(match[1]),
                uptimeSeconds: Number(match[2]),
                command: match[3],
            };
        });
        if (gnuResult) {
            return gnuResult;
        }
    } catch {
        // Ignore detection failures.
    }

    try {
        const bsdOutput = execFileSync('bash', ['-lc', 'ps -axo pid,etime,command'], { encoding: 'utf8' });
        const bsdLines = bsdOutput.split(/\r?\n/).slice(1).filter(Boolean);
        const bsdResult = findBotProcessFromPsLines(bsdLines, (line) => {
            const match = line.trim().match(/^(\d+)\s+([0-9:-]+)\s+(.*)$/);
            if (!match) {
                return null;
            }

            return {
                pid: Number(match[1]),
                uptimeSeconds: parsePsEtimeToSeconds(match[2]),
                command: match[3],
            };
        });
        if (bsdResult) {
            return bsdResult;
        }
    } catch {
        // Ignore detection failures.
    }

    return {
        running: false,
        pid: null,
        uptimeSeconds: 0,
        command: '',
        platform: process.platform,
    };
}

function detectProcessWindows() {
    try {
        const script = `
$ErrorActionPreference = 'Stop'

$candidates = Get-CimInstance Win32_Process |
    Where-Object {
        $_.CommandLine -and (
            $_.CommandLine -match 'trading_bot\\.bot' -or
            $_.CommandLine -match 'trading_bot[\\\\/]bot\\.py'
        )
    } |
    Select-Object ProcessId, CommandLine

if (-not $candidates) {
    return
}

$results = @()
foreach ($proc in $candidates) {
    $startTime = $null

    try {
        $startTime = (Get-Process -Id $proc.ProcessId -ErrorAction Stop).StartTime
    } catch {
        # Fall back to CIM CreationDate only if StartTime is unavailable.
        try {
            $procById = Get-CimInstance Win32_Process -Filter ("ProcessId = " + $proc.ProcessId) |
                Select-Object -First 1 CreationDate

            if ($procById -and $procById.CreationDate) {
                if ($procById.CreationDate -is [datetime]) {
                    $startTime = $procById.CreationDate
                } else {
                    $startTime = [Management.ManagementDateTimeConverter]::ToDateTime([string]$procById.CreationDate)
                }
            }
        } catch {
            $startTime = $null
        }
    }

    $uptime = 0
    if ($startTime) {
        $uptime = [math]::Max(0, [math]::Floor(((Get-Date) - $startTime).TotalSeconds))
    }

    $results += [PSCustomObject]@{
        ProcessId = $proc.ProcessId
        CommandLine = $proc.CommandLine
        UptimeSeconds = [int]$uptime
    }
}

$results | ConvertTo-Json -Compress
`;
        const output = execFileSync('powershell', ['-NoProfile', '-Command', script], { encoding: 'utf8' }).trim();
        if (!output) {
            throw new Error('No process payload');
        }

        const parsed = JSON.parse(output);
        const processes = Array.isArray(parsed) ? parsed : [parsed];
        const matched = processes.find((proc) => isBotProcessCommand(proc.CommandLine || ''));

        if (!matched) {
            return {
                running: false,
                pid: null,
                uptimeSeconds: 0,
                command: '',
                platform: 'win32',
            };
        }

        const uptimeSeconds = Math.max(0, Number(matched.UptimeSeconds || 0));
        const command = matched.CommandLine || '';

        return {
            running: true,
            pid: Number(matched.ProcessId),
            uptimeSeconds,
            command,
            platform: 'win32',
        };
    } catch {
        return {
            running: false,
            pid: null,
            uptimeSeconds: 0,
            command: '',
            platform: 'win32',
        };
    }
}

export function detectBotProcess() {
    if (process.platform === 'win32') {
        return detectProcessWindows();
    }
    return detectProcessLinux();
}

function readJsonFile(filePath) {
    if (!fs.existsSync(filePath)) {
        return {};
    }
    try {
        return JSON.parse(fs.readFileSync(filePath, 'utf8'));
    } catch {
        return {};
    }
}

function readStateStats(dbPath, preferredAccount = '', requirePreferredAccount = false) {
    if (!dbPath || !fs.existsSync(dbPath)) {
        return { openPositions: 0, totalVolume: 0 };
    }

    try {
        const script = `
import json
import sqlite3
import sys

db_path = sys.argv[1]
preferred_account = str(sys.argv[2] or '').strip()
require_preferred_account = str(sys.argv[3] or '0').strip() == '1'
conn = sqlite3.connect(db_path)
cur = conn.cursor()
rows = cur.execute('SELECT symbol, payload FROM positions').fetchall()
open_positions = 0
total_volume = 0.0
for row in rows:
    symbol = str(row[0] or '')
    try:
        payload = json.loads(row[1])
    except Exception:
        payload = {}

    scoped_account_key = ''
    if '|' in symbol:
        scoped_account_key = symbol.split('|', 1)[0].strip()
    payload_account_key = str(payload.get('account_key', '') or '').strip()
    account_key = payload_account_key or scoped_account_key

    if preferred_account:
        if account_key != preferred_account:
            continue
    elif require_preferred_account:
        continue

    open_positions += 1
    total_volume += abs(float(payload.get('qty', payload.get('volume', 0)) or 0))
conn.close()
print(json.dumps({'openPositions': open_positions, 'totalVolume': total_volume}))
`;
        const output = execFileSync(
            'python',
            ['-c', script, dbPath, String(preferredAccount || ''), requirePreferredAccount ? '1' : '0'],
            { encoding: 'utf8' },
        ).trim();
        const parsed = JSON.parse(output);
        return {
            openPositions: Number(parsed.openPositions || 0),
            totalVolume: Number(parsed.totalVolume || 0),
        };
    } catch {
        return { openPositions: 0, totalVolume: 0 };
    }
}

function readRuntimeState(dbPath, key) {
    if (!dbPath || !fs.existsSync(dbPath)) {
        return {};
    }

    try {
        const script = `
import json
import sqlite3
import sys

db_path = sys.argv[1]
state_key = sys.argv[2]
conn = sqlite3.connect(db_path)
cur = conn.cursor()
row = cur.execute('SELECT payload FROM runtime_state WHERE state_key = ?', (state_key,)).fetchone()
conn.close()
if not row:
    print(json.dumps({}))
else:
    print(row[0])
`;
        const output = execFileSync('python', ['-c', script, dbPath, key], { encoding: 'utf8' }).trim();
        if (!output) {
            return {};
        }
        const parsed = JSON.parse(output);
        return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
    } catch {
        return {};
    }
}

export function readRuntimeConfigSnapshot(dbPath) {
    const runtimeConfigPath = path.join(getProjectRoot(), 'deployment', 'env', 'ui-runtime-config.json');
    const fileSnapshot = readJsonFile(runtimeConfigPath);
    if (fileSnapshot && Object.keys(fileSnapshot).length > 0) {
        return fileSnapshot;
    }
    return readRuntimeState(dbPath, 'ui_config');
}

export function readPythonRuntimeConfig(envPath) {
    const projectRoot = getProjectRoot();
    const envMap = envPath && fs.existsSync(envPath) ? parseEnvFile(envPath) : {};
    const pythonBin = resolvePythonExecutable(projectRoot, envMap);
    const script = `
import json
import os
import sys

from dotenv import load_dotenv

env_path = sys.argv[1]
if env_path and os.path.exists(env_path):
    load_dotenv(env_path, override=True)

try:
    from trading_bot import config as cfg
except Exception as exc:
    print(json.dumps({'ok': False, 'error': str(exc)}))
    sys.exit(0)

keys = [
    'BINANCE_API_KEY', 'BINANCE_API_SECRET', 'BINANCE_TESTNET', 'ALLOW_LIVE_TRADING',
    'INITIAL_CAPITAL', 'MAX_PCT_PER_TRADE', 'MAX_CONCURRENT_TRADES', 'MAX_DAILY_LOSS_USDT',
    'MAX_DRAWDOWN_PCT', 'MAX_CONSECUTIVE_LOSSES', 'MAX_TRADES_PER_DAY',
    'EMA1_LEN', 'EMA2_LEN', 'EMA3_LEN', 'EMA4_LEN', 'EMA5_LEN',
    'SESSION', 'LONDON_START', 'LONDON_END', 'NEWYORK_START', 'NEWYORK_END', 'SESSION_TZ_OFFSET',
    'MAX_SPREAD_PIPS', 'MODELED_SPREAD_PIPS', 'PIP_SIZE', 'MT5_USE_RISK_PCT', 'MT5_RISK_PCT',
    'MT5_SL_PIPS', 'MT5_TP_PIPS', 'MT5_DYNAMIC_SLTP', 'MT5_ATR_PERIOD', 'MT5_SL_ATR_MULT', 'MT5_TP_ATR_MULT',
    'MT5_TRAILING_STOP_ENABLED', 'MT5_TRAIL_ACTIVATE_R', 'MT5_TRAIL_ATR_PERIOD', 'MT5_TRAIL_ATR_MULT',
    'MT5_TRAIL_MIN_STEP_ATR', 'MT5_BREAK_EVEN_ENABLED', 'MT5_BREAK_EVEN_TRIGGER_PIPS', 'MT5_BREAK_EVEN_OFFSET_PIPS',
    'MT5_STAGED_EXIT_ENABLED', 'MT5_STAGED_BE_TRIGGER_PIPS', 'MT5_STAGED_BE_OFFSET_PIPS', 'MT5_STAGED_TRAIL_PIPS',
    'MT5_STAGED_TP4_OPEN', 'MT5_SLIPPAGE', 'MT5_AUTO_MAGIC', 'MT5_BASE_MAGIC', 'MT5_ALLOW_MULTIPLE_POSITIONS',
    'MT5_LOT_PER_1000_BALANCE', 'MT5_FIXED_LOT', 'MT5_SIGNAL_DEBUG', 'MT5_SIGNAL_MODEL', 'MT5_RETEST_EXPIRY_BARS', 'MT5_ENTRY_ON_TOUCH',
    'TV_WEBHOOK_HOST', 'TV_WEBHOOK_PORT', 'TV_WEBHOOK_PATH', 'TV_WEBHOOK_SECRET', 'TV_ALLOWED_SYMBOLS',
    'TV_WEBHOOK_ASYNC_ACK', 'TV_WEBHOOK_ASYNC_WORKERS', 'TV_WEBHOOK_ASYNC_QUEUE_SIZE',
    'TV_ALLOWED_TIMEFRAMES', 'TV_ALLOWED_SOURCE_IPS', 'TV_POSITION_POLICY', 'TV_SYMBOL_OVERRIDES',
    'ALERTS_ENABLED', 'ALERT_SMS_PROVIDER', 'ALERT_PHONE_TO', 'ALERT_PHONE_FROM', 'TWILIO_ACCOUNT_SID',
    'TWILIO_AUTH_TOKEN', 'MT5_ENABLED', 'MT5_LOGIN', 'MT5_PASSWORD', 'MT5_SERVER', 'MT5_TERMINAL_PATH',
    'MT5_ACCOUNT', 'MT5_DEFAULT_ACCOUNT', 'MT5_ACCOUNT_PROFILES', 'MT5_ACCOUNTS', 'MT5_SYMBOL', 'MT5_STATE_FILE',
]

def normalize(value):
    if isinstance(value, bool):
        return 'True' if value else 'False'
    if isinstance(value, (list, tuple, set)):
        return ','.join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    if value is None:
        return ''
    return str(value)

snapshot = {key: normalize(getattr(cfg, key, '')) for key in keys}
print(json.dumps(snapshot))
`;

    try {
        const output = execFileSync(pythonBin, ['-c', script, envPath], {
            encoding: 'utf8',
            cwd: projectRoot,
            env: {
                ...process.env,
                PYTHONPATH: projectRoot,
            },
        }).trim();
        if (!output) {
            return {};
        }
        const parsed = JSON.parse(output);
        if (!parsed || parsed.ok === false) {
            return {};
        }
        return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
    } catch {
        return {};
    }
}

function resolveStateDbPath(envMap, projectRoot) {
    const raw = envMap.MT5_STATE_FILE || 'mt5_trading_state.db';
    if (path.isAbsolute(raw)) {
        return raw;
    }
    return path.join(projectRoot, raw);
}

function toNumber(value, fallback = 0) {
    const num = Number(value);
    return Number.isFinite(num) ? num : fallback;
}

function asBool(value) {
    if (typeof value !== 'string') {
        return false;
    }
    return ['1', 'true', 'yes', 'on'].includes(value.trim().toLowerCase());
}

function decodeBase64Url(text) {
    const normalized = String(text || '').replace(/-/g, '+').replace(/_/g, '/');
    const padded = normalized + '='.repeat((4 - (normalized.length % 4)) % 4);
    return Buffer.from(padded, 'base64');
}

function resolveConfigEncryptionKey() {
    const secret = String(process.env.CONFIG_DB_ENCRYPTION_KEY || '').trim();
    if (!secret) {
        return null;
    }

    try {
        const decoded = decodeBase64Url(secret);
        if (decoded.length === 32) {
            return decoded;
        }
    } catch {
        // Fall through to hash-based key derivation.
    }

    return crypto.createHash('sha256').update(secret, 'utf8').digest();
}

function decryptConfigValue(value) {
    const text = String(value || '');
    if (!text.startsWith('enc:v1:')) {
        return text;
    }

    const key = resolveConfigEncryptionKey();
    if (!key) {
        return '';
    }

    try {
        const payload = decodeBase64Url(text.slice('enc:v1:'.length));
        if (payload.length < 29) {
            return '';
        }
        const nonce = payload.subarray(0, 12);
        const tag = payload.subarray(12, 28);
        const ciphertext = payload.subarray(28);
        const decipher = crypto.createDecipheriv('aes-256-gcm', key, nonce);
        decipher.setAuthTag(tag);
        const plaintext = Buffer.concat([decipher.update(ciphertext), decipher.final()]);
        return plaintext.toString('utf8');
    } catch {
        return '';
    }
}

function parseJsonObject(rawValue) {
    if (!rawValue) {
        return {};
    }

    try {
        const parsed = JSON.parse(String(rawValue));
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            return {};
        }
        return parsed;
    } catch {
        return {};
    }
}

function firstCsvValue(rawValue) {
    return String(rawValue || '')
        .split(',')
        .map((item) => item.trim())
        .find(Boolean) || '';
}

export function resolveMainMt5Account(envMap, stateDbPath = '') {
    const dbState = readRuntimeState(stateDbPath, 'mt5_account_profiles');
    const dbDefault = String(dbState?.defaultAccount || '').trim();
    if (dbDefault) {
        return dbDefault;
    }

    const dbSelected = String(dbState?.selectedAccount || '').trim();
    if (dbSelected) {
        return dbSelected;
    }

    const envDefault = String(envMap?.MT5_DEFAULT_ACCOUNT || '').trim();
    if (envDefault) {
        return envDefault;
    }

    const envPrimary = String(envMap?.MT5_ACCOUNT || '').trim();
    if (envPrimary) {
        return envPrimary;
    }

    const firstAccount = firstCsvValue(envMap?.MT5_ACCOUNTS);
    if (firstAccount) {
        return firstAccount;
    }

    const profiles = parseJsonObject(envMap?.MT5_ACCOUNT_PROFILES);
    const profileKeys = Object.keys(profiles);
    const namedMain = profileKeys.find((name) => name.toLowerCase() === 'main');
    if (namedMain) {
        return namedMain;
    }

    return profileKeys[0] || '';
}

export function resolveMt5Credentials(envMap, stateDbPath, preferredAccount) {
    const preferred = String(preferredAccount || '').trim();
    const dbState = readRuntimeState(stateDbPath, 'mt5_account_profiles');
    const dbProfiles = dbState && typeof dbState.profiles === 'object' && dbState.profiles ? dbState.profiles : {};
    const envProfiles = parseJsonObject(envMap.MT5_ACCOUNT_PROFILES);

    const selectedAccount = preferred
        || String(dbState?.selectedAccount || '').trim()
        || String(envMap.MT5_ACCOUNT || '').trim()
        || String(dbState?.defaultAccount || '').trim()
        || String(envMap.MT5_DEFAULT_ACCOUNT || '').trim();

    const dbProfile = selectedAccount ? dbProfiles[selectedAccount] : null;
    const envProfile = selectedAccount ? envProfiles[selectedAccount] : null;
    const profile = dbProfile && typeof dbProfile === 'object'
        ? dbProfile
        : (envProfile && typeof envProfile === 'object' ? envProfile : null);

    const login = profile ? String(profile.login || '').trim() : String(envMap.MT5_LOGIN || process.env.MT5_LOGIN || '').trim();
    const server = profile ? String(profile.server || '').trim() : String(envMap.MT5_SERVER || process.env.MT5_SERVER || '').trim();
    const encryptedOrRawPassword = profile ? String(profile.password || '') : String(envMap.MT5_PASSWORD || process.env.MT5_PASSWORD || '');
    const password = decryptConfigValue(encryptedOrRawPassword);
    const terminalPath = profile
        ? String(profile.terminal_path || envMap.MT5_TERMINAL_PATH || process.env.MT5_TERMINAL_PATH || '')
        : String(envMap.MT5_TERMINAL_PATH || process.env.MT5_TERMINAL_PATH || '');

    return {
        account: selectedAccount,
        login,
        password,
        server,
        terminalPath,
    };
}

export function resolvePythonExecutable(projectRoot, envMap) {
    const windowsUserPythonExe = process.platform === 'win32'
        ? path.join('C:\\Users\\Administrator\\AppData\\Local\\Programs\\Python\\Python314', 'python.exe')
        : null;

    const candidates = [
        envMap.MT5_PYTHON_PATH,
        envMap.PYTHON_PATH,
        windowsUserPythonExe,
        path.join(projectRoot, '.venv', 'Scripts', 'python.exe'),
        path.join(projectRoot, '.venv', 'bin', 'python3'),
        path.join(projectRoot, '.venv', 'bin', 'python'),
        'python',
    ].filter(Boolean);

    for (const candidate of candidates) {
        const normalized = String(candidate).trim();
        if (!normalized) {
            continue;
        }

        const looksLikePath = normalized.includes(path.sep) || /[\\/]/.test(normalized) || normalized.endsWith('.exe');
        if (!looksLikePath) {
            return normalized;
        }

        const absolute = path.isAbsolute(normalized) ? normalized : path.join(projectRoot, normalized);
        if (fs.existsSync(absolute)) {
            return absolute;
        }
    }

    return 'python';
}

function readLiveMt5AccountStats(envMap, projectRoot, options = {}) {
    const mt5Enabled = asBool(envMap.MT5_ENABLED || process.env.MT5_ENABLED || 'false');
    const credentials = resolveMt5Credentials(envMap, options.stateDbPath, options.mt5Account);
    const login = credentials.login;
    const password = credentials.password;
    const server = credentials.server;

    if (!mt5Enabled || !login || !password || !server) {
        return null;
    }

    const pythonBin = resolvePythonExecutable(projectRoot, envMap);
    const script = `
import json
import os
import sys

try:
    import MetaTrader5 as mt5
except Exception:
    print(json.dumps({'ok': False, 'error': 'mt5_import_failed'}))
    sys.exit(0)

from datetime import datetime

login_raw = os.getenv('MT5_LOGIN', '').strip()
password = os.getenv('MT5_PASSWORD', '')
server = os.getenv('MT5_SERVER', '').strip()
terminal_path = os.getenv('MT5_TERMINAL_PATH', '').strip()

if not login_raw or not password or not server:
    print(json.dumps({'ok': False, 'error': 'mt5_missing_credentials'}))
    sys.exit(0)

try:
    login = int(login_raw)
except ValueError:
    print(json.dumps({'ok': False, 'error': 'mt5_invalid_login'}))
    sys.exit(0)

initialize_ok = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
if not initialize_ok:
    print(json.dumps({'ok': False, 'error': 'mt5_initialize_failed'}))
    sys.exit(0)

try:
    login_ok = mt5.login(login, password=password, server=server)
    if not login_ok:
        print(json.dumps({'ok': False, 'error': 'mt5_login_failed'}))
        sys.exit(0)

    info = mt5.account_info()
    positions = mt5.positions_get() or []
    now = datetime.now()
    day_start = datetime(now.year, now.month, now.day)
    deals_today = mt5.history_deals_get(day_start, now) or []
    history_start = datetime(2000, 1, 1)
    deals_all = mt5.history_deals_get(history_start, now) or []

    balance = float(getattr(info, 'balance', 0.0) or 0.0) if info is not None else 0.0
    floating_pnl = float(getattr(info, 'profit', 0.0) or 0.0) if info is not None else 0.0
    open_positions = len(positions)
    total_volume = 0.0
    for pos in positions:
        total_volume += abs(float(getattr(pos, 'volume', 0.0) or 0.0))

    deal_entry_out = int(getattr(mt5, 'DEAL_ENTRY_OUT', 1))
    deal_entry_out_by = int(getattr(mt5, 'DEAL_ENTRY_OUT_BY', 3))

    def realized_from_deals(items):
        total = 0.0
        for deal in items:
            entry = int(getattr(deal, 'entry', -1) or -1)
            if entry not in (deal_entry_out, deal_entry_out_by):
                continue
            profit = float(getattr(deal, 'profit', 0.0) or 0.0)
            commission = float(getattr(deal, 'commission', 0.0) or 0.0)
            swap = float(getattr(deal, 'swap', 0.0) or 0.0)
            total += (profit + commission + swap)
        return total

    pnl_today_realized = realized_from_deals(deals_today)
    pnl_total_realized = realized_from_deals(deals_all)
    pnl_total = pnl_total_realized + floating_pnl

    start_balance = balance - pnl_today_realized
    pnl_today_pct = 0.0
    if start_balance > 0:
        pnl_today_pct = (pnl_today_realized / start_balance) * 100.0

    print(json.dumps({
        'ok': True,
        'accountBalanceUsd': balance,
        'openPositions': open_positions,
        'totalVolume': total_volume,
        'pnlTodayUsd': pnl_today_realized,
        'pnlTodayPct': pnl_today_pct,
        'totalPnlUsd': pnl_total,
        'floatingPnlUsd': floating_pnl,
    }))
finally:
    mt5.shutdown()
`;

    try {
        const output = execFileSync(pythonBin, ['-c', script], {
            encoding: 'utf8',
            env: {
                ...process.env,
                MT5_LOGIN: String(login),
                MT5_PASSWORD: String(password),
                MT5_SERVER: String(server),
                MT5_TERMINAL_PATH: String(credentials.terminalPath || ''),
            },
        }).trim();

        if (!output) {
            return null;
        }

        const parsed = JSON.parse(output);
        if (!parsed || parsed.ok !== true) {
            return null;
        }

        return {
            account: credentials.account,
            accountBalanceUsd: toNumber(parsed.accountBalanceUsd, 0),
            openPositions: toNumber(parsed.openPositions, 0),
            totalVolume: toNumber(parsed.totalVolume, 0),
            pnlTodayUsd: toNumber(parsed.pnlTodayUsd, 0),
            pnlTodayPct: toNumber(parsed.pnlTodayPct, 0),
            totalPnlUsd: toNumber(parsed.totalPnlUsd, 0),
            floatingPnlUsd: toNumber(parsed.floatingPnlUsd, 0),
        };
    } catch {
        return null;
    }
}

export function buildRuntimeSnapshot(options = {}) {
    const projectRoot = getProjectRoot();
    const envPath = getDeploymentEnvPath();
    const envMap = parseEnvFile(envPath);
    const processState = detectBotProcess();

    const metricsPath = path.join(projectRoot, 'deployment', 'env', 'dashboard-metrics.json');
    const metrics = readJsonFile(metricsPath);
    const stateDbPath = resolveStateDbPath(envMap, projectRoot);
    const stateStats = readStateStats(stateDbPath, options.mt5Account, true);
    const runtimeConfig = readRuntimeConfigSnapshot(stateDbPath);
    const liveMt5 = readLiveMt5AccountStats(envMap, projectRoot, {
        stateDbPath,
        mt5Account: options.mt5Account,
    });

    const accountBalanceUsd = liveMt5
        ? toNumber(liveMt5.accountBalanceUsd, toNumber(metrics.accountBalanceUsd, toNumber(envMap.DASHBOARD_BALANCE_USD, 0)))
        : toNumber(metrics.accountBalanceUsd, toNumber(envMap.DASHBOARD_BALANCE_USD, 0));
    const pnlTodayUsd = toNumber(metrics.pnlTodayUsd, toNumber(envMap.DASHBOARD_PNL_TODAY_USD, 0));
    const pnlTodayPct = toNumber(metrics.pnlTodayPct, toNumber(envMap.DASHBOARD_PNL_TODAY_PCT, 0));
    const totalPnlUsd = toNumber(metrics.totalPnlUsd, toNumber(envMap.DASHBOARD_TOTAL_PNL_USD, pnlTodayUsd));
    const exposurePct = toNumber(metrics.exposurePct, toNumber(envMap.DASHBOARD_EXPOSURE_PCT, 0));
    const openPositions = liveMt5 ? toNumber(liveMt5.openPositions, stateStats.openPositions) : stateStats.openPositions;
    const totalVolume = liveMt5 ? toNumber(liveMt5.totalVolume, stateStats.totalVolume) : stateStats.totalVolume;
    const runtimePnlTodayUsd = liveMt5 ? toNumber(liveMt5.pnlTodayUsd, pnlTodayUsd) : pnlTodayUsd;
    const runtimePnlTodayPct = liveMt5 ? toNumber(liveMt5.pnlTodayPct, pnlTodayPct) : pnlTodayPct;
    const runtimeTotalPnlUsd = liveMt5 ? toNumber(liveMt5.totalPnlUsd, totalPnlUsd) : totalPnlUsd;

    return {
        ...processState,
        stateDbPath,
        activeMt5Account: liveMt5?.account || String(options.mt5Account || ''),
        accountBalanceUsd,
        runtimeConfig,
        totalPnlUsd: runtimeTotalPnlUsd,
        pnlTodayUsd: runtimePnlTodayUsd,
        pnlTodayPct: runtimePnlTodayPct,
        exposurePct,
        openPositions,
        totalVolume,
        botName: envMap.DASHBOARD_BOT_NAME || 'Trading Bot',
        environment: envMap.DASHBOARD_ENVIRONMENT || 'Live',
        exchange: envMap.DASHBOARD_EXCHANGE || 'MT5',
    };
}