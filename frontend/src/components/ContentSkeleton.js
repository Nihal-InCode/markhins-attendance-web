"use client";

export default function ContentSkeleton({ rows = 4, variant = "row", className = "" }) {
    if (variant === "cards") {
        return (
            <div className={`grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 ${className}`} role="status" aria-label="Loading content">
                {Array.from({ length: rows }, (_, index) => (
                    <div key={index} className="animate-pulse rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                        <div className="flex items-center gap-3">
                            <div className="h-10 w-10 rounded-xl bg-slate-100" />
                            <div className="flex-1 space-y-2"><div className="h-3 w-2/3 rounded bg-slate-200" /><div className="h-2.5 w-1/3 rounded bg-slate-100" /></div>
                        </div>
                        <div className="mt-4 h-12 rounded-xl bg-slate-100" />
                    </div>
                ))}
                <span className="sr-only">Loading content</span>
            </div>
        );
    }

    return (
        <div className={`animate-pulse space-y-3 ${className}`} role="status" aria-label="Loading content">
            {Array.from({ length: rows }, (_, index) => (
                <div key={index} className="flex items-center gap-3 rounded-xl border border-slate-100 bg-white p-3">
                    <div className="h-9 w-9 shrink-0 rounded-full bg-slate-100" />
                    <div className="min-w-0 flex-1 space-y-2">
                        <div className={`h-3 rounded bg-slate-200 ${index % 2 ? "w-2/3" : "w-1/2"}`} />
                        <div className="h-2.5 w-1/3 rounded bg-slate-100" />
                    </div>
                    <div className="h-7 w-16 rounded-lg bg-slate-100" />
                </div>
            ))}
            <span className="sr-only">Loading content</span>
        </div>
    );
}
