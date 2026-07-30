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

export default function UsersPage() {
    const [users, setUsers] = useState([]);
    const [drafts, setDrafts] = useState({});
    const [revealed, setRevealed] = useState({});
    const [newUsername, setNewUsername] = useState('');
    const [newMt5Account, setNewMt5Account] = useState('');
    const [accountOptions, setAccountOptions] = useState([]);
    const [newlyCreated, setNewlyCreated] = useState(null);
    const [statusMessage, setStatusMessage] = useState('');
    const [loading, setLoading] = useState(true);

    const loadUsers = async () => {
        setLoading(true);
        const res = await fetch('/api/users');
        const data = await res.json();
        const nextUsers = data.users || [];
        const nextAccountOptions = Array.isArray(data.accountOptions) ? data.accountOptions : [];
        setUsers(nextUsers);
        setAccountOptions(nextAccountOptions);
        setDrafts(Object.fromEntries(nextUsers.map((user) => [user.username, emptyUserDraft(user)])));
        setLoading(false);
    };

    useEffect(() => {
        loadUsers();
    }, []);

    const sortedUsers = useMemo(() => users.slice().sort((left, right) => left.username.localeCompare(right.username)), [users]);

    const updateDraft = (username, key, value) => {
        setDrafts((prev) => ({
            ...prev,
            [username]: {
                ...(prev[username] || { username, password: '' }),
                [key]: value,
            },
        }));
    };

    const toggleReveal = (username) => {
        setRevealed((prev) => ({ ...prev, [username]: !prev[username] }));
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