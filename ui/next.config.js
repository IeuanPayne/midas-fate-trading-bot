/** @type {import('next').NextConfig} */
const nextConfig = {
    reactStrictMode: true,
    webpack: (config) => {
        config.watchOptions = config.watchOptions || {};
        config.watchOptions.ignored = [
            '**/.git/**',
            '**/.next/**',
            '**/node_modules/**',
            /[\\/]DumpStack\.log\.tmp$/,
            /[\\/]System Volume Information([\\/]|$)/,
            /[\\/]pagefile\.sys$/,
            'C:/DumpStack.log.tmp',
            'C:/System Volume Information/**',
            'C:/pagefile.sys',
        ];
        return config;
    },
};

module.exports = nextConfig;
