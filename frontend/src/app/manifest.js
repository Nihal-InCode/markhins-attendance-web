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
                src: '/icon-192.png',
                sizes: '192x192',
                type: 'image/png',
                purpose: 'any maskable',
            },
            {
                src: '/icon-512.png',
                sizes: '512x512',
                type: 'image/png',
                purpose: 'any maskable',
            },
        ],
    }
}
