"use client";
import { createContext, useContext, useEffect, useState, useCallback, useRef } from "react";
import { useRouter, usePathname } from "next/navigation";
import { validateToken as validateTokenApi, startActivityTracker, logoutApi } from "@/lib/api";
import PencilLoader from "@/components/PencilLoader";

const AuthContext = createContext();

export function AuthProvider({ children }) {
    const [user, setUser] = useState(null);
    const [loading, setLoading] = useState(true);
    const loginInProgressRef = useRef(false);
    const authCheckIdRef = useRef(0);
    const router = useRouter();
    const pathname = usePathname();

    /**
     * Logical check for authenticated status and valid token
     */
    const checkAuth = useCallback(async () => {
        const checkId = ++authCheckIdRef.current;
        const token = localStorage.getItem("token");

        if (!token) {
            if (loginInProgressRef.current) return;
            setUser(null);
            setLoading(false);
            if (pathname !== "/login") {
                router.push("/login");
            }
            return;
        }

        try {
            // Validate the stored token with the backend
            const response = await validateTokenApi();
            // Ignore stale checks that finished after a login/logout or a newer check.
            if (checkId !== authCheckIdRef.current) return;
            if (loginInProgressRef.current) return;
            if (response.success) {
                setUser(response.user || { name: 'Teacher' });
            } else {
                localStorage.removeItem("token");
                setUser(null);
                if (pathname !== "/login") router.push("/login");
            }
        } catch (err) {
            if (checkId !== authCheckIdRef.current || loginInProgressRef.current) return;
            console.error("[Auth Check Error]", err);
            // If it's a network error, we might want to keep the session for offline use
            // but if it's a 401 (handled in apiRequest), the token is already removed.
            if (!localStorage.getItem("token") && pathname !== "/login") {
                router.push("/login");
            }
        } finally {
            if (checkId === authCheckIdRef.current && !loginInProgressRef.current) {
                setLoading(false);
            }
        }
    }, [pathname, router]);

    useEffect(() => {
        checkAuth();
    }, [checkAuth]);

    useEffect(() => {
        if (user && localStorage.getItem("token")) {
            startActivityTracker();
        }
    }, [user]);

    /**
     * Enhanced login to handle token storage and state update
     */
    const login = (token, userData) => {
        loginInProgressRef.current = true;
        authCheckIdRef.current += 1;
        localStorage.setItem("token", token);
        setUser(userData || { name: 'Teacher' });
        setLoading(false);
        // Show branded intro before going home
        sessionStorage.setItem("showIntro", "1");
        router.push("/login-transition");
    };

    /**
     * Logout clears storage and redirects
     */
    const logout = () => {
        loginInProgressRef.current = false;
        authCheckIdRef.current += 1;
        logoutApi().catch(() => {});
        localStorage.removeItem("token");
        setUser(null);
        router.push("/login");
    };

    return (
        <AuthContext.Provider value={{ user, login, logout, loading, checkAuth }}>
            {/* Show nothing while loading the initial auth state to prevent flickering */}
            {loading ? (
                <PencilLoader
                    variant={pathname === "/login" ? "login" : pathname === "/settings" ? "settings" : pathname === "/attendance" ? "attendance" : pathname === "/teachers" ? "teachers" : pathname === "/profile" ? "profile" : pathname === "/study-leave" ? "study-leave" : pathname === "/health" ? "health" : pathname === "/extra" ? "extra" : "dashboard"}
                    text="Loading your workspace..."
                />
            ) : (
                children
            )}
        </AuthContext.Provider>
    );
}

export const useAuth = () => useContext(AuthContext);
