import { Head, Html, Main, NextScript } from 'next/document';

export default function Document() {
    return (
        <Html lang="en">
            <Head>
                <meta name="theme-color" content="#07090f" />
                <meta name="description" content="Midas Fate Trading Bot admin dashboard" />
                <link rel="icon" type="image/png" href="/images/MidasFateLogo.PNG" />
                <link rel="apple-touch-icon" href="/images/MidasFateLogo.PNG" />
                <link rel="manifest" href="/site.webmanifest" />
                <meta name="application-name" content="Midas Fate Trading Bot" />
                <meta name="apple-mobile-web-app-capable" content="yes" />
                <meta name="apple-mobile-web-app-title" content="Midas Fate" />
                <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
                <meta name="mobile-web-app-capable" content="yes" />
            </Head>
            <body>
                <Main />
                <NextScript />
            </body>
        </Html>
    );
}
