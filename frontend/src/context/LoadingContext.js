"use client";
import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { playSound } from '@/lib/sound';

const LoadingContext = createContext();

export function LoadingProvider({ children }) {
    const [loading, setLoading] = useState(false);
    const [fading, setFading] = useState(false); // New state for fading
    const [loadingText, setLoadingText] = useState("Loading...");
    const [options, setOptions] = useState({});
    const [startTime, setStartTime] = useState(null);

    const showLoader = useCallback((text = "Loading...", opts = {}) => {
        setFading(false); // Ensure fading is false when showing
        setLoadingText(text);
        setOptions(opts);
        setLoading(true);
        setStartTime(Date.now());
    }, []);

    const hideLoader = useCallback(() => {
        const MIN_TIME = 500; // Requirement: Minimum Display Time
        const FADE_OUT_DELAY = 300; // Delay for fade-out animation
        const elapsed = Date.now() - (startTime || Date.now());
        const remaining = Math.max(0, MIN_TIME - elapsed);

        setTimeout(() => {
            setFading(true); // Start fading out
            setTimeout(() => {
                setLoading(false);
                setFading(false); // Reset fading state after animation

                // Play success sound/vibration if requested in options
                if (options.playSuccessSound) {
                    playSound('attendanceSuccess'); // Default success sound
                }
                if (options.vibrate && typeof navigator !== 'undefined' && navigator.vibrate) {
                    navigator.vibrate(100);
                }
            }, FADE_OUT_DELAY); // Wait for fade-out animation to complete
        }, remaining);
    }, [startTime, options]);

    return (
        <LoadingContext.Provider value={{ showLoader, hideLoader }}>
            {children}
            {loading && (
                <div className={`fixed inset-0 z-[10000] flex items-center justify-center bg-slate-950/20 px-4 backdrop-blur-[2px] transition-opacity duration-300 ${fading ? 'opacity-0' : 'opacity-100'}`} role="status" aria-live="polite">
                    <div className="w-full max-w-xs rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl shadow-slate-950/10">
                        <p className="text-sm font-semibold text-slate-800">{loadingText}</p>
                        <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-slate-100">
                            <div className="h-full w-2/5 rounded-full bg-teal-600 animate-[loadingProgress_1.2s_ease-in-out_infinite]" />
                        </div>
                    </div>
                    <style>{`@keyframes loadingProgress { 0% { transform: translateX(-110%); } 100% { transform: translateX(260%); } }`}</style>
                </div>
            )}
        </LoadingContext.Provider>
    );
}

export const useLoading = () => useContext(LoadingContext);
