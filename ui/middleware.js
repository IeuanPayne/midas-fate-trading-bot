import { NextResponse } from 'next/server';

import { readSessionCookie, verifySessionToken } from './lib/auth.js';

const PUBLIC_PATHS = new Set(['/login', '/api/login', '/api/logout']);
const PROTECTED_PAGE_PATHS = new Set(['/', '/status', '/positions', '/configuration', '/seed', '/users']);

async function getSession(request) {
    const token = readSessionCookie(request);
    if (!token) {
        return null;
    }

    return verifySessionToken(token);
}

function apiUnauthenticated() {
    return NextResponse.json({ message: 'Authentication required.' }, { status: 401 });
}

function pageRedirect(request, pathname) {
    const url = new URL('/login', request.url);
    url.searchParams.set('next', pathname);
    return NextResponse.redirect(url);
}

function apiForbidden(message) {
    return NextResponse.json({ message }, { status: 403 });
}

export async function middleware(request) {
    const { pathname } = request.nextUrl;

    if (pathname.startsWith('/_next/') || pathname.startsWith('/images/') || pathname === '/favicon.ico') {
        return NextResponse.next();
    }

    if (PUBLIC_PATHS.has(pathname)) {
        return NextResponse.next();
    }

    const isProtectedApi = pathname.startsWith('/api/');
    const isProtectedPage = PROTECTED_PAGE_PATHS.has(pathname);

    if (!isProtectedApi && !isProtectedPage) {
        return NextResponse.next();
    }

    const session = await getSession(request);
    if (!session) {
        return isProtectedApi ? apiUnauthenticated() : pageRedirect(request, pathname);
    }

    if ((pathname === '/users' || pathname === '/configuration' || pathname === '/seed' || pathname === '/api/users' || pathname === '/api/mt5-accounts' || pathname === '/api/restart' || pathname === '/api/config' || pathname === '/api/config-audit' || pathname === '/api/seed-config-from-env' || pathname === '/api/seed-status') && session.role !== 'admin') {
        return isProtectedApi ? apiForbidden('Admin access required.') : pageRedirect(request, '/login');
    }

    return NextResponse.next();
}

export const config = {
    matcher: ['/', '/status', '/positions', '/configuration', '/seed', '/users', '/login', '/api/:path*'],
};
