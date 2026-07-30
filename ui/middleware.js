import { NextResponse } from 'next/server';

const PROTECTED_PATHS = ['/', '/status', '/users', '/api/users'];

function unauthorized() {
    const response = new NextResponse('Unauthorized: Midas Fate Admin', { status: 401 });
    response.headers.set('WWW-Authenticate', 'Basic realm="Midas Fate Admin"');
    return response;
}

export function middleware(request) {
    const { pathname } = request.nextUrl;
    if (!PROTECTED_PATHS.includes(pathname)) {
        return NextResponse.next();
    }

    const authHeader = request.headers.get('authorization');
    if (!authHeader) {
        return unauthorized();
    }

    const [scheme, encoded] = authHeader.split(' ');
    if (scheme !== 'Basic' || !encoded) {
        return unauthorized();
    }

    const decoded = Buffer.from(encoded, 'base64').toString('utf8');
    const [username, password] = decoded.split(':');
    const expectedUser = process.env.ADMIN_USERNAME || 'admin';
    const expectedPass = process.env.ADMIN_PASSWORD || 'changeme';

    if (username === expectedUser && password === expectedPass) {
        return NextResponse.next();
    }

    return unauthorized();
}
