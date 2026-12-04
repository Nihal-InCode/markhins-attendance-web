export default function manifest() {
    return {
        name: 'MARKHINS HUB',
        short_name: 'MARKHINS',
        description: 'MARKHINS HUB — Teacher Attendance System',
        start_url: '/',
        scope: '/',
        display: 'standalone',
        background_color: '#edf6f4',
        theme_color: '#0a7770',
        icons: [
            {
                src: '/markhins-splash-192-v6.png',
                sizes: '192x192',
                type: 'image/png',
                purpose: 'any',
            },
            {
                src: '/markhins-splash-512-v6.png',
                sizes: '512x512',
                type: 'image/png',
                purpose: 'any',
            },
        ],
    }
}
