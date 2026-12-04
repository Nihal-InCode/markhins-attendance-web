"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Image from "next/image";

export default function LoginTransitionPage() {
    const router = useRouter();
    const [phase, setPhase] = useState("enter");

    const TOTAL_DURATION = 3800;

    const goHome = () => {
        setPhase("exit");
        setTimeout(() => {
            sessionStorage.removeItem("showIntro");
            router.replace("/");
        }, 450);
    };

    useEffect(() => {
        if (!sessionStorage.getItem("showIntro")) {
            router.replace("/");
            return;
        }

        window.history.pushState(null, "", window.location.href);
        const onPopState = () => window.history.pushState(null, "", window.location.href);
        window.addEventListener("popstate", onPopState);
        const enterTimer = setTimeout(() => setPhase("show"), 40);
        const fallback = setTimeout(goHome, TOTAL_DURATION);

        return () => {
            clearTimeout(enterTimer);
            clearTimeout(fallback);
            window.removeEventListener("popstate", onPopState);
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    return (
        <main
            className="login-transition"
            style={{ opacity: phase === "show" ? 1 : 0 }}
            aria-label="Preparing your MARKHINS HUB workspace"
        >
            <svg className="transition-art" viewBox="0 0 720 1600" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
                <defs>
                    <linearGradient id="topWave" x1="0" y1="0" x2="1" y2="1">
                        <stop stopColor="#075f5c" />
                        <stop offset="1" stopColor="#24b6a7" />
                    </linearGradient>
                    <linearGradient id="bottomWave" x1="1" y1="0" x2="0" y2="1">
                        <stop stopColor="#0a7770" />
                        <stop offset="1" stopColor="#073e43" />
                    </linearGradient>
                    <pattern id="dotPattern" width="22" height="22" patternUnits="userSpaceOnUse">
                        <circle cx="3" cy="3" r="2" fill="#2b9e95" opacity=".18" />
                    </pattern>
                </defs>
                <path d="M0 0h390C320 116 284 182 176 231 112 260 55 283 0 318Z" fill="#0a7770" />
                <path d="M0 0h302C236 107 209 163 117 209 73 231 35 248 0 270Z" fill="url(#topWave)" />
                <path d="M0 0h220C169 71 137 119 69 155 42 170 20 181 0 192Z" fill="#075f5c" />
                <path d="M720 1600H318c100-117 143-179 260-233 53-25 99-47 142-81Z" fill="#0a7770" />
                <path d="M720 1600H420c69-80 109-139 192-179 39-19 73-35 108-62Z" fill="url(#bottomWave)" />
                <rect x="535" y="74" width="140" height="140" fill="url(#dotPattern)" />
                <rect x="40" y="1378" width="150" height="150" fill="url(#dotPattern)" />
            </svg>

            <section className="transition-content">
                <div className="transition-logo-wrap" role="status" aria-label="Loading your workspace">
                    <div className="logo-reflection" aria-hidden="true" />
                    <div className="transition-logo-card">
                        <Image src="/logo.png" alt="MARKHINS Bengaluru" width={576} height={433} priority />
                    </div>
                </div>

                <h1 className="transition-title">MARKHINS <span>HUB</span></h1>
                <div className="transition-subtitle"><i />ADMINISTRATIVE CONSOLE<i /></div>

                <div className="transition-features" aria-label="Attendance, health, and analytics">
                    <span>ATTENDANCE</span><b />
                    <span>HEALTH</span><b />
                    <span>ANALYTICS</span>
                </div>
            </section>

            <div className="transition-dots" aria-hidden="true"><i /><i /><i /></div>

            <style>{`
                .login-transition {
                    position: fixed; inset: 0; z-index: 9999; overflow: hidden;
                    display: flex; align-items: center; justify-content: center;
                    padding: max(28px, env(safe-area-inset-top)) 24px max(36px, env(safe-area-inset-bottom));
                    color: #12383a; background: #f2f9f7;
                    font-family: Arial, Helvetica, sans-serif;
                    transition: opacity .45s ease;
                }
                .transition-art { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
                .transition-content { position: relative; z-index: 1; width: min(100%, 560px); text-align: center; animation: contentEnter .75s both cubic-bezier(.2,.8,.2,1); }
                .transition-logo-wrap {
                    width: clamp(176px, 43vw, 224px); aspect-ratio: 1; margin: 0 auto 28px;
                    position: relative; isolation: isolate;
                }
                .transition-logo-wrap::after {
                    content:""; position:absolute; z-index:-1; inset:10px; border-radius:32%;
                    box-shadow:0 24px 48px rgba(8,153,141,.24), 0 8px 22px rgba(8,153,141,.16);
                }
                .transition-logo-card {
                    position:absolute; inset:0; z-index:1;
                    display: grid; place-items: center; border-radius: 30%;
                    background: linear-gradient(145deg, #fff 4%, #f7fcfb 58%, #e8f5f2 100%);
                    border: 1px solid rgba(255,255,255,.92);
                    box-shadow: 0 20px 46px rgba(11,93,88,.16), 0 7px 18px rgba(20,67,67,.08), inset 0 1px 0 #fff;
                }
                .transition-logo-card img { display:block; width: 80%; height: 62%; object-fit: contain; }
                .logo-reflection {
                    position:absolute; z-index:0; left:8%; right:8%; bottom:-11%; height:44%;
                    border-radius:50%; pointer-events:none; opacity:.82; filter:blur(13px);
                    background:conic-gradient(from 0deg, transparent 0deg 276deg, rgba(33,204,188,.08) 294deg, rgba(27,190,175,.72) 323deg, rgba(231,255,251,.82) 338deg, rgba(63,219,202,.34) 348deg, transparent 360deg);
                    animation:reflectionClockwise 2.2s linear infinite;
                }
                .transition-title { margin:0; color:#153638; font-size:clamp(2rem, 8vw, 3.4rem); font-weight:900; letter-spacing:.045em; line-height:1.08; white-space:nowrap; }
                .transition-title span { color:#0d9589; }
                .transition-subtitle { display:flex; align-items:center; justify-content:center; gap:13px; margin-top:17px; color:#345b5b; font-size:clamp(9px, 2.7vw, 13px); font-weight:700; letter-spacing:.28em; white-space:nowrap; }
                .transition-subtitle i { width:clamp(20px, 9vw, 58px); height:1px; background:linear-gradient(90deg, transparent, #6aa7a0); }
                .transition-subtitle i:last-child { transform:rotate(180deg); }
                .transition-features { display:flex; align-items:center; justify-content:center; gap:clamp(12px, 4vw, 28px); margin:64px auto 0; color:#1b5453; font-size:clamp(8px, 2.4vw, 11px); font-weight:800; letter-spacing:.13em; }
                .transition-features b { width:1px; height:28px; background:rgba(37,93,91,.28); }
                .transition-dots { position:absolute; z-index:1; bottom:max(30px, env(safe-area-inset-bottom)); display:flex; gap:12px; }
                .transition-dots i { width:9px; height:9px; border-radius:50%; background:#0c8d83; animation:dotPulse 1.2s ease-in-out infinite; }
                .transition-dots i:nth-child(2) { opacity:.48; animation-delay:.18s; }
                .transition-dots i:nth-child(3) { opacity:.25; animation-delay:.36s; }
                @keyframes reflectionClockwise { to { transform:rotate(360deg); } }
                @keyframes contentEnter { from { opacity:0; transform:translateY(18px) scale(.985); } to { opacity:1; transform:translateY(0) scale(1); } }
                @keyframes dotPulse { 0%,100% { transform:scale(.82); } 50% { transform:scale(1.18); } }
                @media (max-height:650px) {
                    .transition-logo-wrap { width:clamp(116px, 26vh, 158px); margin-bottom:18px; }
                    .transition-features { margin-top:38px; }
                }
                @media (prefers-reduced-motion: reduce) {
                    .transition-content, .transition-dots i { animation-duration:3s; }
                    .logo-reflection { animation-duration:3s; }
                }
            `}</style>
        </main>
    );
}
