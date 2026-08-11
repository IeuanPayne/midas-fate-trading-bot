import { isAdminCredentials } from './auth.js';
import { loadUsers } from './userStore.js';

export async function authenticateUserCredentials(username, password) {
    if (isAdminCredentials(username, password)) {
        return { username: String(username || '').trim(), role: 'admin' };
    }

    const normalizedUsername = String(username || '').trim();
    const normalizedPassword = String(password || '');
    if (!normalizedUsername || !normalizedPassword) {
        return null;
    }

    const users = loadUsers();
    const loadedUser = users.find((entry) => entry.username.toLowerCase() === normalizedUsername.toLowerCase());
    if (!loadedUser || loadedUser.password !== normalizedPassword) {
        return null;
    }

    return { username: loadedUser.username, role: 'user' };
}
