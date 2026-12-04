"use client";

const shapes = {
    dashboard: { title: "w-48", subtitle: "w-72", stats: 4, rows: 5, side: true },
    settings: { title: "w-36", subtitle: "w-80", stats: 4, rows: 5, side: false },
    attendance: { title: "w-52", subtitle: "w-64", stats: 4, rows: 7, side: false },
    teachers: { title: "w-44", subtitle: "w-64", stats: 0, rows: 7, side: false },
    profile: { title: "w-40", subtitle: "w-56", stats: 0, rows: 4, side: true },
    "study-leave": { title: "w-48", subtitle: "w-72", stats: 3, rows: 5, side: false },
    health: { title: "w-40", subtitle: "w-64", stats: 0, rows: 6, side: false },
    extra: { title: "w-44", subtitle: "w-60", stats: 3, rows: 5, side: false },
};

export default function PencilLoader({ text = "Loading...", variant = "dashboard" }) {
    const layout = shapes[variant] || shapes.dashboard;

    if (variant === "login") {
        return (
            <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4" role="status" aria-label={text}>
                <section className="w-full max-w-sm animate-pulse rounded-[2rem] border border-slate-200 bg-white p-8 shadow-xl shadow-slate-200/60">
                    <div className="mx-auto h-16 w-16 rounded-2xl bg-slate-200" />
                    <div className="mx-auto mt-5 h-6 w-48 rounded bg-slate-200" />
                    <div className="mx-auto mt-2 h-3 w-40 rounded bg-slate-100" />
                    <div className="mt-8 space-y-4"><div className="h-12 rounded-xl bg-slate-100" /><div className="h-12 rounded-xl bg-slate-100" /><div className="h-12 rounded-xl bg-slate-200" /></div>
                    <span className="sr-only">{text}</span>
                </section>
            </main>
        );
    }

    if (variant === "attendance") {
        return (
            <main className="min-h-screen bg-slate-50 px-4 pb-10" role="status" aria-label={text}>
                <div className="mx-auto max-w-md animate-pulse">
                    <header className="sticky top-0 z-10 -mx-4 border-b border-slate-200 bg-white px-5 py-5 shadow-sm">
                        <div className="flex items-center justify-between">
                            <div className="h-9 w-9 rounded-xl bg-slate-100" />
                            <div className="space-y-2 text-center"><div className="mx-auto h-5 w-36 rounded bg-slate-200" /><div className="mx-auto h-2.5 w-28 rounded bg-slate-100" /></div>
                            <div className="h-9 w-9 rounded-xl bg-slate-100" />
                        </div>
                    </header>
                    <section className="mt-5 rounded-3xl border border-slate-200 bg-white p-5 shadow-sm">
                        <div className="flex items-center justify-between gap-3"><div className="h-4 w-32 rounded bg-slate-200" /><div className="h-8 w-24 rounded-xl bg-slate-100" /></div>
                        <div className="mt-4 grid grid-cols-3 gap-2">{[0, 1, 2].map(i => <div key={i} className="h-11 rounded-xl bg-slate-100" />)}</div>
                    </section>
                    <section className="mt-4 grid grid-cols-3 gap-2">
                        {[0, 1, 2].map(i => <div key={i} className="rounded-2xl border border-slate-200 bg-white p-3 text-center"><div className="mx-auto h-6 w-10 rounded bg-slate-200" /><div className="mx-auto mt-2 h-2 w-14 rounded bg-slate-100" /></div>)}
                    </section>
                    <section className="mt-5 overflow-hidden rounded-3xl border border-slate-200 bg-white shadow-sm">
                        <div className="flex items-center justify-between border-b border-slate-100 px-4 py-4"><div className="h-4 w-32 rounded bg-slate-200" /><div className="h-8 w-20 rounded-xl bg-slate-100" /></div>
                        <div className="divide-y divide-slate-100">
                            {Array.from({ length: 7 }, (_, i) => <div key={i} className="flex items-center gap-3 px-4 py-4"><div className="h-10 w-10 shrink-0 rounded-xl bg-slate-100" /><div className="min-w-0 flex-1 space-y-2"><div className={`h-3 rounded bg-slate-200 ${i % 2 ? "w-2/3" : "w-1/2"}`} /><div className="h-2.5 w-1/3 rounded bg-slate-100" /></div><div className="flex gap-1.5"><div className="h-8 w-9 rounded-lg bg-emerald-100" /><div className="h-8 w-9 rounded-lg bg-slate-100" /></div></div>)}
                        </div>
                    </section>
                </div>
                <span className="sr-only">{text}</span>
            </main>
        );
    }

    return (
        <main className="min-h-screen bg-slate-50 px-4 py-5 sm:px-6 sm:py-8" role="status" aria-label={text}>
            <div className="mx-auto max-w-7xl animate-pulse space-y-6">
                <header className="flex items-center gap-4 rounded-3xl bg-[#082d38] px-5 py-5 sm:px-7">
                    <div className="h-14 w-14 shrink-0 rounded-2xl bg-white/15" />
                    <div className="min-w-0 flex-1 space-y-2">
                        <div className={`h-5 max-w-[80%] rounded-md bg-white/20 ${layout.title}`} />
                        <div className={`h-3 max-w-[90%] rounded-md bg-white/10 ${layout.subtitle}`} />
                    </div>
                    <div className="hidden h-10 w-28 rounded-xl bg-white/10 sm:block" />
                    <div className="h-10 w-10 rounded-xl bg-white/10" />
                </header>

                {variant === "settings" && (
                    <nav className="flex gap-2 overflow-hidden rounded-2xl border border-slate-200 bg-white p-3">
                        {["w-24", "w-28", "w-24", "w-32", "w-28", "w-24"].map((width, i) => <div key={i} className={`h-9 shrink-0 rounded-xl bg-slate-100 ${width}`} />)}
                    </nav>
                )}

                {variant === "attendance" && (
                    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                        <div className="mb-5 h-5 w-40 rounded bg-slate-200" />
                        <div className="grid gap-3 sm:grid-cols-3">
                            {[0, 1, 2].map(i => <div key={i} className="h-12 rounded-xl bg-slate-100" />)}
                        </div>
                    </section>
                )}

                {variant === "profile" && (
                    <section className="flex flex-col items-center gap-4 rounded-2xl border border-slate-200 bg-white p-8 sm:flex-row">
                        <div className="h-24 w-24 shrink-0 rounded-full bg-slate-200" />
                        <div className="w-full space-y-3"><div className="h-5 w-48 max-w-full rounded bg-slate-200" /><div className="h-3 w-64 max-w-full rounded bg-slate-100" /><div className="h-9 w-32 rounded-xl bg-slate-100" /></div>
                    </section>
                )}

                {layout.stats > 0 && (
                    <section className={`grid grid-cols-2 gap-3 ${layout.stats === 3 ? "sm:grid-cols-3" : "sm:grid-cols-4"}`}>
                        {Array.from({ length: layout.stats }, (_, i) => (
                            <div key={i} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
                                <div className="h-3 w-20 rounded bg-slate-100" /><div className="mt-4 h-7 w-16 rounded-md bg-slate-200" /><div className="mt-3 h-2.5 w-28 max-w-full rounded bg-slate-100" />
                            </div>
                        ))}
                    </section>
                )}

                <section className={`grid gap-5 ${layout.side ? "lg:grid-cols-[minmax(0,1.65fr)_minmax(260px,0.85fr)]" : "grid-cols-1"}`}>
                    <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
                        <div className="flex items-center justify-between gap-4"><div className="h-5 w-40 rounded bg-slate-200" /><div className="h-9 w-28 rounded-xl bg-slate-100" /></div>
                        {variant === "attendance" && <div className="grid grid-cols-3 gap-3 sm:grid-cols-5">{[0, 1, 2, 3, 4].map(i => <div key={i} className="h-14 rounded-xl bg-slate-100" />)}</div>}
                        <div className="space-y-3 pt-2">
                            {Array.from({ length: layout.rows }, (_, i) => (
                                <div key={i} className="flex items-center gap-3 rounded-xl border border-slate-100 p-3">
                                    <div className={`h-9 w-9 shrink-0 ${variant === "attendance" ? "rounded-lg" : "rounded-full"} bg-slate-100`} />
                                    <div className="min-w-0 flex-1 space-y-2"><div className={`h-3 rounded bg-slate-200 ${i % 2 ? "w-2/3" : "w-1/2"}`} /><div className="h-2.5 w-1/3 rounded bg-slate-100" /></div>
                                    <div className="h-7 w-16 rounded-lg bg-slate-100" />
                                </div>
                            ))}
                        </div>
                    </div>
                    {layout.side && <aside className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"><div className="h-5 w-36 rounded bg-slate-200" /><div className="h-36 rounded-2xl bg-slate-100" />{[0, 1, 2].map(i => <div key={i} className="h-9 rounded-lg bg-slate-100" />)}</aside>}
                </section>
            </div>
            <span className="sr-only">{text}</span>
        </main>
    );
}
