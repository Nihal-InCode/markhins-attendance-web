"use client";

export default function PencilLoader({ text = "Loading..." }) {
    return (
        <main
            className="min-h-screen bg-slate-50 px-4 py-5 sm:px-6 sm:py-8"
            role="status"
            aria-label={text}
        >
            <div className="mx-auto max-w-7xl animate-pulse space-y-6">
                <header className="flex items-center gap-4 rounded-3xl bg-[#082d38] px-5 py-5 sm:px-7">
                    <div className="h-14 w-14 shrink-0 rounded-2xl bg-white/15" />
                    <div className="min-w-0 flex-1 space-y-2">
                        <div className="h-5 w-44 max-w-[70%] rounded-md bg-white/20" />
                        <div className="h-3 w-60 max-w-[85%] rounded-md bg-white/10" />
                    </div>
                    <div className="hidden h-10 w-28 rounded-xl bg-white/10 sm:block" />
                    <div className="h-10 w-10 rounded-xl bg-white/10" />
                </header>

                <nav className="flex gap-2 overflow-hidden rounded-2xl border border-slate-200 bg-white p-3 shadow-sm">
                    {["w-24", "w-28", "w-20", "w-32", "w-24", "w-28"].map((width, index) => (
                        <div key={index} className={`h-9 shrink-0 rounded-xl bg-slate-100 ${width}`} />
                    ))}
                </nav>

                <section className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    {[0, 1, 2, 3].map((item) => (
                        <div key={item} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
                            <div className="h-3 w-20 rounded bg-slate-100" />
                            <div className="mt-4 h-7 w-16 rounded-md bg-slate-200" />
                            <div className="mt-3 h-2.5 w-28 max-w-full rounded bg-slate-100" />
                        </div>
                    ))}
                </section>

                <section className="grid gap-5 lg:grid-cols-[minmax(0,1.65fr)_minmax(260px,0.85fr)]">
                    <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
                        <div className="flex items-center justify-between gap-4">
                            <div className="h-5 w-40 rounded bg-slate-200" />
                            <div className="h-9 w-28 rounded-xl bg-slate-100" />
                        </div>
                        <div className="grid grid-cols-3 gap-3 sm:grid-cols-5">
                            {[0, 1, 2, 3, 4].map((item) => (
                                <div key={item} className="h-16 rounded-xl bg-slate-100" />
                            ))}
                        </div>
                        <div className="space-y-3 pt-2">
                            {[0, 1, 2, 3, 4].map((item) => (
                                <div key={item} className="flex items-center gap-3 rounded-xl border border-slate-100 p-3">
                                    <div className="h-9 w-9 shrink-0 rounded-full bg-slate-100" />
                                    <div className="min-w-0 flex-1 space-y-2">
                                        <div className="h-3 w-36 max-w-[75%] rounded bg-slate-200" />
                                        <div className="h-2.5 w-24 max-w-[55%] rounded bg-slate-100" />
                                    </div>
                                    <div className="h-7 w-16 rounded-lg bg-slate-100" />
                                </div>
                            ))}
                        </div>
                    </div>

                    <aside className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
                        <div className="h-5 w-36 rounded bg-slate-200" />
                        <div className="h-36 rounded-2xl bg-slate-100" />
                        <div className="space-y-3">
                            {[0, 1, 2].map((item) => (
                                <div key={item} className="flex items-center gap-3">
                                    <div className="h-8 w-8 rounded-lg bg-slate-100" />
                                    <div className="h-3 flex-1 rounded bg-slate-100" />
                                </div>
                            ))}
                        </div>
                    </aside>
                </section>
            </div>
            <span className="sr-only">{text}</span>
        </main>
    );
}
