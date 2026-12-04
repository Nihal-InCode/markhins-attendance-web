export default function manifest() {
    return {
        name: 'MARKHINS HUB',
        short_name: 'MARKHINS',
        description: 'MARKHINS HUB — Teacher Attendance System',
        start_url: '/',
        scope: '/',
        display: 'standalone',
        background_color: '#f3f8f7',
        theme_color: '#0d615e',
        icons: [
            {
                src: '/markhins-splash-192.png?v=4',
                sizes: '192x192',
                type: 'image/png',
                purpose: 'any maskable',
            },
            {
                src: '/markhins-splash-512.png?v=4',
                sizes: '512x512',
                type: 'image/png',
                purpose: 'any maskable',
            },
        ],
    }
}
