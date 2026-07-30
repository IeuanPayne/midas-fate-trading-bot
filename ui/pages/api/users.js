import { createUser, deleteUser, loadUsers, updateUser } from '../../lib/userStore';

function badRequest(res, message) {
    res.status(400).json({ message });
}

export default function handler(req, res) {
    if (req.method === 'GET') {
        res.status(200).json({ users: loadUsers() });
        return;
    }

    if (req.method === 'POST') {
        try {
            const body = req.body || {};
            const user = createUser(body.username, body.password || '');
            res.status(201).json({ message: 'User created.', user });
        } catch (error) {
            badRequest(res, error.message || 'Unable to create user.');
        }
        return;
    }

    if (req.method === 'PATCH') {
        try {
            const body = req.body || {};
            const username = String(body.username || '').trim();
            if (!username) {
                badRequest(res, 'username is required');
                return;
            }

            const user = updateUser(username, {
                username: body.nextUsername,
                password: body.password,
                regeneratePassword: Boolean(body.regeneratePassword),
            });
            res.status(200).json({ message: 'User updated.', user });
        } catch (error) {
            badRequest(res, error.message || 'Unable to update user.');
        }
        return;
    }

    if (req.method === 'DELETE') {
        try {
            const username = String(req.query.username || req.body?.username || '').trim();
            if (!username) {
                badRequest(res, 'username is required');
                return;
            }
            deleteUser(username);
            res.status(200).json({ message: 'User deleted.' });
        } catch (error) {
            badRequest(res, error.message || 'Unable to delete user.');
        }
        return;
    }

    res.status(405).json({ message: 'Method not allowed' });
}