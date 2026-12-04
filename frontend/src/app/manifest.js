export default function manifest() {
    return {
        name: 'MARKHINS HUB',
        short_name: 'MARKHINS',
        description: 'MARKHINS HUB — Teacher Attendance System',
        start_url: '/',
        scope: '/',
        display: 'standalone',
        background_color: '#082231',
        theme_color: '#082231',
        icons: [
            {
                src: '/markhins-splash-192-v7.png',
                sizes: '192x192',
                type: 'image/png',
                purpose: 'any',
            },
            {
                src: '/markhins-splash-512-v7.png',
                sizes: '512x512',
                type: 'image/png',
                purpose: 'any',
            },
        ],
    }
}
