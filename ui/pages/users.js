import { useEffect, useMemo, useState } from 'react';

function prettyLabel(key) {
    return key.toLowerCase().replace(/_/g, ' ').replace(/\b\w/g, (x) => x.toUpperCase());
}

function formatDate(value) {
    if (!value) {
        return '-';
    }
    try {
        return new Date(value).toLocaleString();
    } catch {
        return value;
    }
}

function emptyUserDraft(user) {
    return {
        username: user.username,
        password: user.password,
        mt5Account: user.mt5Account || '',
    };
}

function emptyAccountDraft(account) {
    return {
        name: account.name,
        login: account.login,
        password: '',
        server: account.server,
        terminalPath: account.terminalPath || '',
        hasPassword: Boolean(account.hasPassword),
        role: account.role || 'follower',
        enabled: account.enabled !== false,
        sourceAccount: account.sourceAccount || '',
        riskMode: account.riskMode || 'risk_pct',
        riskPct: account.riskPct ?? 1.0,
        fixedLot: account.fixedLot ?? 0,
        multiplier: account.multiplier ?? 1,
        syncSl: account.syncSl !== false,
        syncTp: account.syncTp !== false,
        syncClose: account.syncClose !== false,
        allowedSymbols: account.allowedSymbols || '',
        magicFilter: account.magicFilter || '',
        commentFilter: account.commentFilter || '',
        copyManualTrades: account.copyManualTrades !== false,
        symbolMapText: account.symbolMapText || '{}',
    };
}

export default function UsersPage() {
    const [users, setUsers] = useState([]);
    const [drafts, setDrafts] = useState({});
    const [revealed, setRevealed] = useState({});
    const [accounts, setAccounts] = useState([]);
    const [accountDrafts, setAccountDrafts] = useState({});
    const [accountRevealed, setAccountRevealed] = useState({});
    const [newUsername, setNewUsername] = useState('');
    const [newMt5Account, setNewMt5Account] = useState('');
    const [newAccount, setNewAccount] = useState({
        name: '',
        login: '',
        password: '',
        server: '',
        terminalPath: '',
        role: 'follower',
        enabled: true,
        sourceAccount: '',
        riskMode: 'risk_pct',
        riskPct: 1.0,
        fixedLot: 0,
        multiplier: 1.0,
        syncSl: true,
        syncTp: true,
        syncClose: true,
        allowedSymbols: '',
        magicFilter: '',
        commentFilter: '',
        copyManualTrades: true,
        symbolMapText: '{}',
    });
    const [accountOptions, setAccountOptions] = useState([]);
    const [newlyCreated, setNewlyCreated] = useState(null);
    const [statusMessage, setStatusMessage] = useState('');
    const [loading, setLoading] = useState(true);

    const loadUsers = async () => {
        setLoading(true);
        try {
            const [usersRes, accountsRes] = await Promise.allSettled([
                fetch('/api/users'),
                fetch('/api/mt5-accounts'),
            ]);

            let usersData = { users: [], accountOptions: [] };
            let accountsData = { accounts: [], accountOptions: [] };
            const errors = [];

            if (usersRes.status === 'fulfilled') {
                try {
                    usersData = await usersRes.value.json();
                    if (!usersRes.value.ok) {
                        errors.push(usersData.message || 'Unable to load users.');
                    }
                } catch {
                    errors.push('Unable to parse users response.');
                }
            } else {
                errors.push('Unable to reach users API.');
            }

            if (accountsRes.status === 'fulfilled') {
                try {
                    accountsData = await accountsRes.value.json();
                    if (!accountsRes.value.ok) {
                        errors.push(accountsData.message || 'Unable to load MT5 account profiles.');
                    }
                } catch {
                    errors.push('Unable to parse MT5 accounts response.');
                }
            } else {
                errors.push('Unable to reach MT5 accounts API.');
            }

            const nextUsers = Array.isArray(usersData.users) ? usersData.users : [];
            const nextAccounts = Array.isArray(accountsData.accounts) ? accountsData.accounts : [];
            const nextAccountOptions = Array.isArray(accountsData.accountOptions)
                ? accountsData.accountOptions
                : (Array.isArray(usersData.accountOptions) ? usersData.accountOptions : []);

            setUsers(nextUsers);
            setAccounts(nextAccounts);
            setAccountOptions(nextAccountOptions);
            setDrafts(Object.fromEntries(nextUsers.map((user) => [user.username, emptyUserDraft(user)])));
            setAccountDrafts(Object.fromEntries(nextAccounts.map((account) => [account.name, emptyAccountDraft(account)])));

            if (errors.length > 0) {
                setStatusMessage(errors.join(' '));
            }
        } catch {
            setStatusMessage('Unable to load users right now.');
            setUsers([]);
            setAccounts([]);
            setAccountOptions([]);
            setDrafts({});
            setAccountDrafts({});
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        loadUsers();
    }, []);

    const sortedUsers = useMemo(() => users.slice().sort((left, right) => left.username.localeCompare(right.username)), [users]);
    const accountNameOptions = useMemo(() => accounts.map((account) => account.name).sort((left, right) => left.localeCompare(right)), [accounts]);

    const updateDraft = (username, key, value) => {
        setDrafts((prev) => ({
            ...prev,
            [username]: {
                ...(prev[username] || { username, password: '' }),
                [key]: value,
            },
        }));
    };

    const updateAccountDraft = (name, key, value) => {
        setAccountDrafts((prev) => ({
            ...prev,
            [name]: {
                ...(prev[name] || { name, login: '', password: '', server: '', terminalPath: '', hasPassword: false }),
                [key]: value,
            },
        }));
    };

    const renderAccountRoleFields = (draft, onChange, accountName) => {
        const isMaster = String(draft.role || 'follower') === 'master';
        const sourceChoices = accountNameOptions.filter((option) => option !== accountName);

        return (
            <>
                <div className="config-field">
                    <span>Role</span>
                    <select value={draft.role || 'follower'} onChange={(e) => onChange('role', e.target.value)} className="value-input">
                        <option value="master">Master</option>
                        <option value="follower">Follower</option>
                    </select>
                </div>
                <div className="config-field">
                    <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                        <input type="checkbox" checked={Boolean(draft.enabled)} onChange={(e) => onChange('enabled', e.target.checked)} />
                        <span>Enabled</span>
                    </label>
                </div>
                {isMaster ? (
                    <>
                        <div className="config-field">
                            <span>Allowed Symbols</span>
                            <input value={draft.allowedSymbols || ''} onChange={(e) => onChange('allowedSymbols', e.target.value)} className="value-input" placeholder="XAUUSD,EURUSD" />
                        </div>
                        <div className="config-field">
                            <span>Magic Filter</span>
                            <input value={draft.magicFilter || ''} onChange={(e) => onChange('magicFilter', e.target.value)} className="value-input" placeholder="20260634,20260635" />
                        </div>
                        <div className="config-field">
                            <span>Comment Filter</span>
                            <input value={draft.commentFilter || ''} onChange={(e) => onChange('commentFilter', e.target.value)} className="value-input" placeholder="Optional comment substring" />
                        </div>
                        <div className="config-field">
                            <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                                <input type="checkbox" checked={Boolean(draft.copyManualTrades)} onChange={(e) => onChange('copyManualTrades', e.target.checked)} />
                                <span>Copy Manual Trades</span>
                            </label>
                        </div>
                    </>
                ) : (
                    <>
                        <div className="config-field">
                            <span>Source Account</span>
                            <select value={draft.sourceAccount || ''} onChange={(e) => onChange('sourceAccount', e.target.value)} className="value-input">
                                <option value="">Select master account</option>
                                {sourceChoices.map((option) => (
                                    <option key={option} value={option}>{option}</option>
                                ))}
                            </select>
                        </div>
                        <div className="config-field">
                            <span>Risk Mode</span>
                            <select value={draft.riskMode || 'risk_pct'} onChange={(e) => onChange('riskMode', e.target.value)} className="value-input">
                                <option value="risk_pct">Risk %</option>
                                <option value="fixed_lot">Fixed Lot</option>
                                <option value="multiplier">Multiplier</option>
                                <option value="ratio_balance">Balance Ratio</option>
                            </select>
                        </div>
                        <div className="config-field">
                            <span>Risk %</span>
                            <input type="number" step="0.01" value={draft.riskPct ?? 1} onChange={(e) => onChange('riskPct', e.target.value)} className="value-input" />
                        </div>
                        <div className="config-field">
                            <span>Fixed Lot</span>
                            <input type="number" step="0.01" value={draft.fixedLot ?? 0} onChange={(e) => onChange('fixedLot', e.target.value)} className="value-input" />
                        </div>
                        <div className="config-field">
                            <span>Multiplier</span>
                            <input type="number" step="0.01" value={draft.multiplier ?? 1} onChange={(e) => onChange('multiplier', e.target.value)} className="value-input" />
                        </div>
                        <div className="config-field">
                            <span>Symbol Map JSON</span>
                            <textarea value={draft.symbolMapText || '{}'} onChange={(e) => onChange('symbolMapText', e.target.value)} className="value-input" rows={3} placeholder='{"XAUUSD":"XAUUSD.a"}' />
                        </div>
                        <div className="config-field">
                            <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                                <input type="checkbox" checked={Boolean(draft.syncSl)} onChange={(e) => onChange('syncSl', e.target.checked)} />
                                <span>Sync SL</span>
                            </label>
                        </div>
                        <div className="config-field">
                            <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                                <input type="checkbox" checked={Boolean(draft.syncTp)} onChange={(e) => onChange('syncTp', e.target.checked)} />
                                <span>Sync TP</span>
                            </label>
                        </div>
                        <div className="config-field">
                            <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                                <input type="checkbox" checked={Boolean(draft.syncClose)} onChange={(e) => onChange('syncClose', e.target.checked)} />
                                <span>Sync Close</span>
                            </label>
                        </div>
                    </>
                )}
            </>
        );
    };

    const toggleReveal = (username) => {
        setRevealed((prev) => ({ ...prev, [username]: !prev[username] }));
    };

    const toggleAccountReveal = (name) => {
        setAccountRevealed((prev) => ({ ...prev, [name]: !prev[name] }));
    };

    const createUser = async () => {
        const username = newUsername.trim();
        if (!username) {
            setStatusMessage('Username is required.');
            return;
        }

        setStatusMessage('Creating user...');
        const res = await fetch('/api/users', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, mt5Account: newMt5Account }),
        });
        const data = await res.json();
        if (!res.ok) {
            setStatusMessage(data.message || 'Unable to create user.');
            return;
        }

        setNewlyCreated(data.user || null);
        setNewUsername('');
        setNewMt5Account('');
        setStatusMessage(`Created ${data.user?.username || username}. Password generated automatically.`);
        await loadUsers();
    };

    const saveUser = async (originalUsername) => {
        const draft = drafts[originalUsername] || { username: originalUsername, password: '' };
        setStatusMessage('Saving user...');
        const res = await fetch('/api/users', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                username: originalUsername,
                nextUsername: draft.username,
                password: draft.password,
                mt5Account: draft.mt5Account,
            }),
        });
        const data = await res.json();
        if (!res.ok) {
            setStatusMessage(data.message || 'Unable to update user.');
            return;
        }

        setStatusMessage(data.message || 'User updated.');
        setNewlyCreated(null);
        await loadUsers();
    };

    const regeneratePassword = async (username) => {
        setStatusMessage('Generating password...');
        const res = await fetch('/api/users', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, regeneratePassword: true }),
        });
        const data = await res.json();
        if (!res.ok) {
            setStatusMessage(data.message || 'Unable to regenerate password.');
            return;
        }

        setStatusMessage(`Password regenerated for ${data.user?.username || username}.`);
        setNewlyCreated(data.user || null);
        await loadUsers();
    };

    const deleteExistingUser = async (username) => {
        const confirmed = window.confirm(`Delete user ${username}?`);
        if (!confirmed) {
            return;
        }

        setStatusMessage('Deleting user...');
        const res = await fetch(`/api/users?username=${encodeURIComponent(username)}`, { method: 'DELETE' });
        const data = await res.json();
        if (!res.ok) {
            setStatusMessage(data.message || 'Unable to delete user.');
            return;
        }

        setStatusMessage(data.message || 'User deleted.');
        setNewlyCreated(null);
        await loadUsers();
    };

    const createAccountProfile = async () => {
        const name = String(newAccount.name || '').trim();
        const login = String(newAccount.login || '').trim();
        const password = String(newAccount.password || '');
        const server = String(newAccount.server || '').trim();

        if (!name || !login || !password || !server) {
            setStatusMessage('Account name, login, password, and server are required.');
            return;
        }

        setStatusMessage('Creating MT5 account profile...');
        const res = await fetch('/api/mt5-accounts', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(newAccount),
        });
        const data = await res.json();
        if (!res.ok) {
            setStatusMessage(data.message || 'Unable to create MT5 account profile.');
            return;
        }

        setStatusMessage(data.message || 'MT5 account profile created.');
        setNewAccount({
            name: '',
            login: '',
            password: '',
            server: '',
            terminalPath: '',
            role: 'follower',
            enabled: true,
            sourceAccount: '',
            riskMode: 'risk_pct',
            riskPct: 1.0,
            fixedLot: 0,
            multiplier: 1.0,
            syncSl: true,
            syncTp: true,
            syncClose: true,
            allowedSymbols: '',
            magicFilter: '',
            commentFilter: '',
            copyManualTrades: true,
            symbolMapText: '{}',
        });
        await loadUsers();
    };

    const saveAccountProfile = async (originalName) => {
        const draft = accountDrafts[originalName];
        if (!draft) {
            return;
        }

        setStatusMessage('Saving MT5 account profile...');
        const res = await fetch('/api/mt5-accounts', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: originalName,
                nextName: draft.name,
                login: draft.login,
                password: draft.password,
                server: draft.server,
                terminalPath: draft.terminalPath,
                role: draft.role,
                enabled: draft.enabled,
                sourceAccount: draft.sourceAccount,
                riskMode: draft.riskMode,
                riskPct: draft.riskPct,
                fixedLot: draft.fixedLot,
                multiplier: draft.multiplier,
                syncSl: draft.syncSl,
                syncTp: draft.syncTp,
                syncClose: draft.syncClose,
                allowedSymbols: draft.allowedSymbols,
                magicFilter: draft.magicFilter,
                commentFilter: draft.commentFilter,
                copyManualTrades: draft.copyManualTrades,
                symbolMapText: draft.symbolMapText,
            }),
        });
        const data = await res.json();
        if (!res.ok) {
            setStatusMessage(data.message || 'Unable to update MT5 account profile.');
            return;
        }

        setStatusMessage(data.message || 'MT5 account profile updated.');
        await loadUsers();
    };

    const deleteAccountProfile = async (name) => {
        const confirmed = window.confirm(`Delete MT5 account profile ${name}?`);
        if (!confirmed) {
            return;
        }

        setStatusMessage('Deleting MT5 account profile...');
        const res = await fetch(`/api/mt5-accounts?name=${encodeURIComponent(name)}`, { method: 'DELETE' });
        const data = await res.json();
        if (!res.ok) {
            setStatusMessage(data.message || 'Unable to delete MT5 account profile.');
            return;
        }

        setStatusMessage(data.message || 'MT5 account profile deleted.');
        await loadUsers();
    };

    return (
        <main className="config-page-shell">
            <section className="config-page-card users-page-card">
                <header className="config-page-header">
                    <div>
                        <div className="config-brand-inline">
                            <img src="/images/MidasFateLogo.PNG" alt="Midas Fate logo" className="config-logo" />
                            <span>Midas Fate</span>
                        </div>
                        <h1>User Management</h1>
                        <p>Create users with generated passwords and manage their credentials.</p>
                    </div>
                    <div className="status-actions">
                        <a href="/" className="btn-outline">Back to Dashboard</a>
                        <a href="/configuration" className="btn-outline">Open Configuration</a>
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

                <section className="users-toolbar">
                    <div className="config-field">
                        <span>{prettyLabel('new_username')}</span>
                        <input
                            value={newUsername}
                            onChange={(e) => setNewUsername(e.target.value)}
                            className="value-input"
                            placeholder="Enter a new username"
                        />
                    </div>
                    <div className="config-field">
                        <span>MT5 Account</span>
                        <select
                            value={newMt5Account}
                            onChange={(e) => setNewMt5Account(e.target.value)}
                            className="value-input"
                        >
                            <option value="">Use default account</option>
                            {accountOptions.map((account) => (
                                <option key={account} value={account}>{account}</option>
                            ))}
                        </select>
                    </div>
                    <button className="btn-gold users-create-btn" onClick={createUser}>Create User</button>
                </section>

                <section className="accounts-panel">
                    <div className="panel-head">
                        <h3>MT5 Account Profiles</h3>
                        <span className="muted">Create full MT5 credentials and sync them to bot config.</span>
                    </div>

                    <section className="accounts-toolbar">
                        <div className="config-field">
                            <span>Account Name</span>
                            <input
                                value={newAccount.name}
                                onChange={(e) => setNewAccount((prev) => ({ ...prev, name: e.target.value }))}
                                className="value-input"
                                placeholder="e.g. live-main"
                            />
                        </div>
                        <div className="config-field">
                            <span>Login</span>
                            <input
                                value={newAccount.login}
                                onChange={(e) => setNewAccount((prev) => ({ ...prev, login: e.target.value }))}
                                className="value-input"
                                placeholder="MT5 login"
                            />
                        </div>
                        <div className="config-field">
                            <span>Password</span>
                            <input
                                type="password"
                                value={newAccount.password}
                                onChange={(e) => setNewAccount((prev) => ({ ...prev, password: e.target.value }))}
                                className="value-input"
                                placeholder="MT5 password"
                            />
                        </div>
                        <div className="config-field">
                            <span>Server</span>
                            <input
                                value={newAccount.server}
                                onChange={(e) => setNewAccount((prev) => ({ ...prev, server: e.target.value }))}
                                className="value-input"
                                placeholder="Broker server"
                            />
                        </div>
                        <div className="config-field">
                            <span>Terminal Path (optional)</span>
                            <input
                                value={newAccount.terminalPath}
                                onChange={(e) => setNewAccount((prev) => ({ ...prev, terminalPath: e.target.value }))}
                                className="value-input"
                                placeholder="Path to terminal"
                            />
                        </div>
                        {renderAccountRoleFields(newAccount, (key, value) => setNewAccount((prev) => ({ ...prev, [key]: value })), newAccount.name)}
                        <button className="btn-gold users-create-btn" onClick={createAccountProfile}>Create MT5 Account</button>
                    </section>

                    <section className="users-table accounts-table">
                        {accounts.length > 0 ? (
                            accounts.map((account) => {
                                const draft = accountDrafts[account.name] || emptyAccountDraft(account);
                                const isRevealed = Boolean(accountRevealed[account.name]);
                                return (
                                    <div className="config-page-card" key={account.name} style={{ marginBottom: '1rem', padding: '1rem' }}>
                                        <div className="panel-head" style={{ marginBottom: '1rem' }}>
                                            <div>
                                                <h3 style={{ marginBottom: '0.25rem' }}>{account.name}</h3>
                                                <span className="muted">Role: {draft.role || 'follower'}</span>
                                            </div>
                                            <div className="users-actions">
                                                <button className="btn-outline" onClick={() => saveAccountProfile(account.name)}>Save</button>
                                                <button className="action-btn warning" onClick={() => deleteAccountProfile(account.name)}>Delete</button>
                                            </div>
                                        </div>
                                        <section className="accounts-toolbar" style={{ alignItems: 'start' }}>
                                            <div className="config-field">
                                                <span>Account Name</span>
                                                <input
                                                    value={draft.name}
                                                    onChange={(e) => updateAccountDraft(account.name, 'name', e.target.value)}
                                                    className="value-input"
                                                />
                                            </div>
                                            <div className="config-field">
                                                <span>Login</span>
                                                <input
                                                    value={draft.login}
                                                    onChange={(e) => updateAccountDraft(account.name, 'login', e.target.value)}
                                                    className="value-input"
                                                />
                                            </div>
                                            <div className="config-field">
                                                <span>Password</span>
                                                <div className="users-password-cell">
                                                    <input
                                                        type={isRevealed ? 'text' : 'password'}
                                                        value={draft.password}
                                                        onChange={(e) => updateAccountDraft(account.name, 'password', e.target.value)}
                                                        className="value-input"
                                                        placeholder={draft.hasPassword ? '•••••••• (leave blank to keep)' : 'Set password'}
                                                    />
                                                    <button type="button" className="secret-toggle" onClick={() => toggleAccountReveal(account.name)}>
                                                        {isRevealed ? 'Hide' : 'Show'}
                                                    </button>
                                                </div>
                                            </div>
                                            <div className="config-field">
                                                <span>Server</span>
                                                <input
                                                    value={draft.server}
                                                    onChange={(e) => updateAccountDraft(account.name, 'server', e.target.value)}
                                                    className="value-input"
                                                />
                                            </div>
                                            <div className="config-field">
                                                <span>Terminal Path</span>
                                                <input
                                                    value={draft.terminalPath}
                                                    onChange={(e) => updateAccountDraft(account.name, 'terminalPath', e.target.value)}
                                                    className="value-input"
                                                />
                                            </div>
                                            {renderAccountRoleFields(draft, (key, value) => updateAccountDraft(account.name, key, value), account.name)}
                                        </section>
                                        <div className="muted" style={{ marginTop: '0.5rem' }}>
                                            {draft.role === 'master'
                                                ? 'Master profile fields control which trades are eligible for copying.'
                                                : 'Follower profile fields control sizing and sync behavior for copied trades.'}
                                        </div>
                                    </div>
                                );
                            })
                        ) : (
                            <div className="table-row users-empty-row">
                                <span className="param-name">No MT5 profiles configured</span>
                                <span className="param-desc">Create your first account profile above.</span>
                            </div>
                        )}
                    </section>
                </section>

                {newlyCreated ? (
                    <section className="toast users-toast">
                        <strong>{newlyCreated.username}</strong> was created with generated password <strong>{newlyCreated.password}</strong>
                    </section>
                ) : null}

                {loading ? (
                    <p className="muted">Loading users...</p>
                ) : (
                    <section className="users-table">
                        <div className="table-row table-header users-table-header">
                            <span>Username</span>
                            <span>Password</span>
                            <span>MT5 Account</span>
                            <span>Created</span>
                            <span>Updated</span>
                            <span>Actions</span>
                        </div>
                        {sortedUsers.length > 0 ? (
                            sortedUsers.map((user) => {
                                const draft = drafts[user.username] || emptyUserDraft(user);
                                const isRevealed = Boolean(revealed[user.username]);
                                return (
                                    <div className="table-row users-row" key={user.username}>
                                        <input
                                            value={draft.username}
                                            onChange={(e) => updateDraft(user.username, 'username', e.target.value)}
                                            className="value-input"
                                        />
                                        <div className="users-password-cell">
                                            <input
                                                type={isRevealed ? 'text' : 'password'}
                                                value={draft.password}
                                                onChange={(e) => updateDraft(user.username, 'password', e.target.value)}
                                                className="value-input"
                                            />
                                            <button type="button" className="secret-toggle" onClick={() => toggleReveal(user.username)}>
                                                {isRevealed ? 'Hide' : 'Show'}
                                            </button>
                                        </div>
                                        <select
                                            value={draft.mt5Account || ''}
                                            onChange={(e) => updateDraft(user.username, 'mt5Account', e.target.value)}
                                            className="value-input"
                                        >
                                            <option value="">Use default account</option>
                                            {accountOptions.map((account) => (
                                                <option key={account} value={account}>{account}</option>
                                            ))}
                                        </select>
                                        <span className="param-desc">{formatDate(user.createdAt)}</span>
                                        <span className="param-desc">{formatDate(user.updatedAt)}</span>
                                        <div className="users-actions">
                                            <button className="btn-outline" onClick={() => saveUser(user.username)}>Save</button>
                                            <button className="btn-outline" onClick={() => regeneratePassword(user.username)}>Regenerate</button>
                                            <button className="action-btn warning" onClick={() => deleteExistingUser(user.username)}>Delete</button>
                                        </div>
                                    </div>
                                );
                            })
                        ) : (
                            <div className="table-row users-empty-row">
                                <span className="param-name">No users yet</span>
                                <span className="param-desc">Create the first user above.</span>
                                <span />
                                <span />
                                <span />
                                <span />
                            </div>
                        )}
                    </section>
                )}

                {statusMessage ? <p className="toast">{statusMessage}</p> : null}
            </section>
        </main>
    );
}