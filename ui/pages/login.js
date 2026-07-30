import { useState } from 'react';

export default function LoginPage() {
    const [username, setUsername] = useState('');
    const [password, setPassword] = useState('');
    const [message, setMessage] = useState('');
    const [loading, setLoading] = useState(false);

    const handleSubmit = async (event) => {
        event.preventDefault();
        setLoading(true);
        setMessage('Signing in...');

        const params = new URLSearchParams(window.location.search);
        const nextPath = params.get('next') || '/';

        try {
            const res = await fetch('/api/login', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password }),
            });
            const data = await res.json();
            if (!res.ok) {
                setMessage(data.message || 'Login failed.');
                setLoading(false);
                return;
            }

            window.location.href = nextPath;
        } catch {
            setMessage('Unable to reach the login service.');
            setLoading(false);
        }
    };

    return (
        <main className="login-shell">
            <section className="login-card">
                <div className="login-brand">
                    <img src="/images/MidasFateLogo.PNG" alt="Midas Fate logo" className="login-logo" />
                    <div>
                        <p className="login-kicker">Midas Fate</p>
                        <h1>UI Login</h1>
                    </div>
                </div>

                <p className="muted">Use an admin account or a created user account to access the control panel.</p>

                <form className="login-form" onSubmit={handleSubmit}>
                    <label>
                        <span>Username</span>
                        <input value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" />
                    </label>
                    <label>
                        <span>Password</span>
                        <input
                            type="password"
                            value={password}
                            onChange={(event) => setPassword(event.target.value)}
                            autoComplete="current-password"
                        />
                    </label>
                    <button className="btn-gold" type="submit" disabled={loading}>
                        {loading ? 'Signing in...' : 'Sign In'}
                    </button>
                </form>

                {message ? <p className="toast login-toast">{message}</p> : null}
            </section>
        </main>
    );
}
