// MARKHINS HUB Settings Console
"use client";
import { useState, useEffect, useMemo, useCallback, useRef } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/context/AuthContext";
import {
    apiRequest,
    createAdminAnnouncement,
    createAdminTeacher,
    deleteAdminAnnouncement,
    deleteTeacherPhoto,
    deleteAdminTeacher,
    getAdminAnnouncements,
    revokeAllAnnouncements,
    getAdminActivityLog,
    getNamazApiMonitor,
    getAnnouncementViewers,
    getAdminTeachers,
    getAdminTimetable,
    getTeacherSubjectOptions,
    uploadTeacherPhoto,
    updateAdminAnnouncement,
    updateAdminTeacher,
    updateTimetablePeriod,
    getSubstituteCoordinators,
    saveSubstituteCoordinators,
    getTimetableEditors,
    saveTimetableEditors,
    getSingleSessionSetting,
    updateSingleSessionSetting,
    getStaffCutoffSetting,
    updateStaffCutoffSetting,
    getGeofenceSetting,
    updateGeofenceSetting,
    getGuestSessions,
    revokeGuestSession,
    clearGuestSessions,
    logoutAllGuestSessions,
    getGuestPortalSetting,
    updateGuestPortalSetting,
    getStudyLeaveSetting,
    updateStudyLeaveSetting,
    getStudyLeavePlatforms,
    saveStudyLeavePlatforms,
    getStudyLeaveHistory,
    getClasses,
    getPushSetting,
    updatePushSetting,
    sendTestPushNotification,
} from "@/lib/api";
import { useLoading } from "@/context/LoadingContext";
import { playSound } from '@/lib/sound';
import PencilLoader from "@/components/PencilLoader";
import ContentSkeleton from "@/components/ContentSkeleton";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const PERIODS = ["P1", "P2", "P3", "P4", "P5", "P6", "P7"];
const STUDY_SESSION_FIELDS = [
    { key: "pre_breakfast", label: "Before Breakfast" },
    { key: "after_breakfast", label: "After Breakfast" },
    { key: "afternoon", label: "Afternoon" },
    { key: "first_dars", label: "First Dars" },
];
const ACTIVITY_POLL_MS = 30000;
const HISTORY_STATUS = {
    present: { label: "Present", cls: "bg-green-50 text-green-600 border-green-100" },
    absent: { label: "Absent", cls: "bg-red-50 text-red-500 border-red-100" },
    special_leave: { label: "Special Leave", cls: "bg-blue-50 text-blue-600 border-blue-100" },
};

function formatHistoryDate(dateStr) {
    try {
        const [y, m, d] = String(dateStr).split('-').map(Number);
        return new Date(y, m - 1, d).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
    } catch (_) {
        return dateStr;
    }
}

function getIstDateString() {
    const formatter = new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Kolkata',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
    });
    const parts = formatter.formatToParts(new Date());
    const year = parts.find((part) => part.type === 'year')?.value;
    const month = parts.find((part) => part.type === 'month')?.value;
    const day = parts.find((part) => part.type === 'day')?.value;
    return `${year}-${month}-${day}`;
}

const TABS = [
    { id: "overview", label: "Overview", icon: "📊" },
    { id: "teachers", label: "Teachers", icon: "👥" },
    { id: "timetable", label: "Timetable", icon: "📅" },
    { id: "broadcasts", label: "Broadcasts", icon: "📢" },
    { id: "notifications", label: "Notifications", icon: "🔔" },
    { id: "system", label: "System", icon: "⚙️" },
];

export default function SettingsPage() {
    const { user } = useAuth();
    const router = useRouter();
    const [activeTab, setActiveTab] = useState("overview");
    const [sessions, setSessions] = useState([]);
    const [systemInfo, setSystemInfo] = useState(null);
    const [loading, setLoading] = useState(true);
    const [resetConfig, setResetConfig] = useState({ category: "all", className: "all", dateMode: "all", date: "all" });
    const [resettingData, setResettingData] = useState(false);
    const [uploading, setUploading] = useState(false);
    const [msg, setMsg] = useState("");
    const [error, setError] = useState("");
    const [newPassword, setNewPassword] = useState("");
    const [confirmPassword, setConfirmPassword] = useState("");
    const [updatingPassword, setUpdatingPassword] = useState(false);
    const [teachers, setTeachers] = useState([]);
    const [teachersBusy, setTeachersBusy] = useState(false);
    const [teacherSearch, setTeacherSearch] = useState("");
    const [teacherModalOpen, setTeacherModalOpen] = useState(false);
    const [teacherForm, setTeacherForm] = useState({ id: null, name: "", username: "", password: "", is_teacher: 1 });
    const [photoBusyTeacherId, setPhotoBusyTeacherId] = useState(null);

    function openCreateTeacherModal() { setTeacherForm({ id: null, name: "", username: "", password: "", is_teacher: 1 }); setTeacherModalOpen(true); }
    function openEditTeacherModal(teacher) { setTeacherForm({ id: teacher.id, name: teacher.name || "", username: teacher.username || "", password: "", is_teacher: teacher.is_teacher !== undefined ? teacher.is_teacher : 1 }); setTeacherModalOpen(true); }

    async function handleToggleTeacherStatus(teacher, checked) {
        setTeachersBusy(true);
        try {
            const newIsTeacher = checked ? 1 : 0;
            await updateAdminTeacher(teacher.id, {
                id: teacher.id,
                name: teacher.name,
                username: teacher.username,
                is_teacher: newIsTeacher
            });
            setMsg(`Updated teacher status for ${teacher.name}`);
            await refreshTeachers();
        } catch (err) {
            setError(err.message);
        } finally {
            setTeachersBusy(false);
        }
    }

    async function submitTeacherForm(e) {
        e.preventDefault();
        setTeachersBusy(true);
        setError("");
        try {
            if (teacherForm.id) { await updateAdminTeacher(teacherForm.id, teacherForm); setMsg("Teacher updated."); }
            else { await createAdminTeacher(teacherForm); setMsg("Teacher created."); }
            playSound('success');
            setTeacherModalOpen(false);
            await Promise.all([refreshTeachers(), refreshSessions()]);
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setTeachersBusy(false); }
    }
    const [namazApiMonitor, setNamazApiMonitor] = useState(null);
    const [selectedWeekday, setSelectedWeekday] = useState(new Date().getDay() === 0 ? 0 : new Date().getDay() - 1);
    const [timetableRows, setTimetableRows] = useState([]);
    const [editingCell, setEditingCell] = useState(null);
    const [timetableBusy, setTimetableBusy] = useState(false);
    const [subjectOptions, setSubjectOptions] = useState([]);
    const [timetableEditor, setTimetableEditor] = useState({ classId: "", period: "", teacherId: "", subject: "" });
    const [manualSubjectEntry, setManualSubjectEntry] = useState(false);
    const [announcements, setAnnouncements] = useState([]);
    const [announcementBusy, setAnnouncementBusy] = useState(false);
    const [subCoordinators, setSubCoordinators] = useState([]);
    const [timetableEditors, setTimetableEditors] = useState([]);
    const [singleSessionEnabled, setSingleSessionEnabled] = useState(true);
    const [singleSessionBusy, setSingleSessionBusy] = useState(false);
    const [staffCutoffTime, setStaffCutoffTime] = useState("13:00");
    const [staffCutoffBusy, setStaffCutoffBusy] = useState(false);
    const [geofenceEnabled, setGeofenceEnabled] = useState(false);
    const [geofenceLat, setGeofenceLat] = useState("0.0");
    const [geofenceLng, setGeofenceLng] = useState("0.0");
    const [geofenceRadius, setGeofenceRadius] = useState("100");
    const [geofenceBusy, setGeofenceBusy] = useState(false);
    const [gettingLocation, setGettingLocation] = useState(false);
    const [guestSessions, setGuestSessions] = useState([]);
    const [guestSessionStats, setGuestSessionStats] = useState({ active_online_count: 0, total_sessions: 0 });
    const [loadingGuestSessions, setLoadingGuestSessions] = useState(false);
    const [guestSearch, setGuestSearch] = useState("");
    const [guestPortalEnabled, setGuestPortalEnabled] = useState(true);
    const [guestPortalBusy, setGuestPortalBusy] = useState(false);
    const [studyLeaveEnabled, setStudyLeaveEnabled] = useState(false);
    const [studyLeavePowers, setStudyLeavePowers] = useState({ pre_breakfast: 3, after_breakfast: 4, afternoon: 2, first_dars: 2 });
    const [studyLeaveBusy, setStudyLeaveBusy] = useState(false);
    const [platforms, setPlatforms] = useState([]);
    const [platformNameInput, setPlatformNameInput] = useState("");
    const [platformModalId, setPlatformModalId] = useState(null);
    const [allClasses, setAllClasses] = useState([]);
    const [platformBusy, setPlatformBusy] = useState(false);
    const [studyHistory, setStudyHistory] = useState([]);
    const [historyMeta, setHistoryMeta] = useState({ total: 0, truncated: false });
    const [historyLoading, setHistoryLoading] = useState(false);
    const [historyFilters, setHistoryFilters] = useState({ date: "", session: "", class: "" });
    const [historyOpenKey, setHistoryOpenKey] = useState("");
    const [pushEnabled, setPushEnabled] = useState(true);
    const [pushReminderTime, setPushReminderTime] = useState("08:00");
    const [bellSchedule, setBellSchedule] = useState([]);
    const [bellDeliveryLog, setBellDeliveryLog] = useState([]);
    const [newBellTime, setNewBellTime] = useState("09:00");
    const [pushSubCount, setPushSubCount] = useState(0);
    const [pushBusy, setPushBusy] = useState(false);
    const [pushTestTitle, setPushTestTitle] = useState("MARKHINS HUB Test Notification");
    const [pushTestMessage, setPushTestMessage] = useState("This is a test notification from MARKHINS HUB Admin Console.");
    const [pushTestBusy, setPushTestBusy] = useState(false);
    const [announcementForm, setAnnouncementForm] = useState({
        id: null,
        heading: "A fresh semester begins",
        content: "Respected {teacherName}, welcome to the new semester. Kindly review your class list, timetable and assigned periods once before taking attendance.",
        footer: "If anything goes wrong or does not work correctly, please inform the developer.",
        active: true,
        targetTeacherIds: [],
        type: "announcement",
    });
    const [viewersModal, setViewersModal] = useState({ open: false, key: null, heading: "", list: [], loading: false });
    const { showLoader, hideLoader } = useLoading();
    const showLoaderRef = useRef(showLoader);
    const hideLoaderRef = useRef(hideLoader);

    useEffect(() => {
        showLoaderRef.current = showLoader;
        hideLoaderRef.current = hideLoader;
    }, [showLoader, hideLoader]);

    const refreshGuestSessions = useCallback(async () => {
        setLoadingGuestSessions(true);
        try {
            const res = await getGuestSessions();
            if (res) {
                let list = [];
                if (Array.isArray(res)) {
                    list = res;
                } else if (typeof res === 'object') {
                    list = Array.isArray(res.data) ? res.data : [];
                }
                setGuestSessions(list);
                setGuestSessionStats({
                    active_online_count: Array.isArray(res) ? list.filter(s => s.is_online).length : (res.active_online_count !== undefined ? res.active_online_count : list.filter(s => s.is_online).length),
                    total_sessions: Array.isArray(res) ? list.length : (res.total_sessions !== undefined ? res.total_sessions : list.length)
                });
            }
        } catch (err) {
            console.error("Failed to load guest sessions:", err);
        } finally {
            setLoadingGuestSessions(false);
        }
    }, []);

    const fetchData = useCallback(async () => {
        setLoading(true);
        setMsg("");
        setError("");
        showLoaderRef.current("Loading settings...");
        try {
            const [sessRes, infoRes, teacherRes, timetableRes, announcementRes, namazMonitorRes, coordRes, editorRes, singleSessRes, cutoffRes, geofenceRes, guestSessRes, pushRes, guestPortalRes, studyLeaveRes, platformsRes, classesRes] = await Promise.all([
                apiRequest("/admin/sessions"),
                apiRequest("/admin/system-info"),
                getAdminTeachers(),
                getAdminTimetable(selectedWeekday),
                getAdminAnnouncements(),
                getNamazApiMonitor(),
                getSubstituteCoordinators(),
                getTimetableEditors(),
                getSingleSessionSetting().catch(() => ({ enabled: true })),
                getStaffCutoffSetting().catch(() => ({ cutoff_time: "13:00" })),
                getGeofenceSetting().catch(() => ({ enabled: true, latitude: 12.9727, longitude: 77.6306, radius_meters: 150 })),
                getGuestSessions().catch(() => ({ success: false, data: [], active_online_count: 0, total_sessions: 0 })),
                getPushSetting().catch(() => ({ enabled: true, reminder_time: "08:00", subscription_count: 0 })),
                getGuestPortalSetting().catch(() => ({ enabled: true })),
                getStudyLeaveSetting().catch(() => ({ enabled: false })),
                getStudyLeavePlatforms().catch(() => ({ platforms: [] })),
                getClasses().catch(() => []),
            ]);
            setSessions(sessRes.sessions || []);
            setSystemInfo(infoRes || null);
            setTeachers(Array.isArray(teacherRes) ? teacherRes : []);
            setTimetableRows(Array.isArray(timetableRes) ? timetableRes : []);
            setAnnouncements(Array.isArray(announcementRes) ? announcementRes : []);
            setNamazApiMonitor(namazMonitorRes || null);
            setSubCoordinators(coordRes?.coordinators?.map(String) || []);
            setTimetableEditors(editorRes?.editors?.map(String) || []);
            setSingleSessionEnabled(singleSessRes?.enabled !== false);
            setStaffCutoffTime(cutoffRes?.cutoff_time || "13:00");
            if (guestPortalRes) {
                setGuestPortalEnabled(guestPortalRes.enabled !== false);
            }
            if (studyLeaveRes) {
                setStudyLeaveEnabled(studyLeaveRes.enabled === true);
                if (studyLeaveRes.powers) {
                    setStudyLeavePowers(prev => ({ ...prev, ...studyLeaveRes.powers }));
                }
            }
            setPlatforms(Array.isArray(platformsRes?.platforms) ? platformsRes.platforms : []);
            setAllClasses((Array.isArray(classesRes) ? classesRes : [])
                .map(c => String(c?.name || c?.class || c?.id || c || "").trim())
                .filter(Boolean));
            if (pushRes) {
                setPushEnabled(pushRes.enabled !== false);
                setPushReminderTime(pushRes.reminder_time || "08:00");
                setBellSchedule(Array.isArray(pushRes.bell_schedule) ? pushRes.bell_schedule : []);
                setBellDeliveryLog(Array.isArray(pushRes.bell_delivery_log) ? pushRes.bell_delivery_log : []);
                setPushSubCount(pushRes.subscription_count || 0);
            }
            if (geofenceRes) {
                setGeofenceEnabled(geofenceRes.enabled !== false);
                const latNum = parseFloat(geofenceRes.latitude);
                const lngNum = parseFloat(geofenceRes.longitude);
                setGeofenceLat(latNum && !isNaN(latNum) && latNum !== 0 ? String(geofenceRes.latitude) : "12.9727");
                setGeofenceLng(lngNum && !isNaN(lngNum) && lngNum !== 0 ? String(geofenceRes.longitude) : "77.6306");
                setGeofenceRadius(String(geofenceRes.radius_meters || "150"));
            }
            if (guestSessRes) {
                let list = [];
                if (Array.isArray(guestSessRes)) {
                    list = guestSessRes;
                } else if (typeof guestSessRes === 'object') {
                    list = Array.isArray(guestSessRes.data) ? guestSessRes.data : [];
                }
                setGuestSessions(list);
                setGuestSessionStats({
                    active_online_count: Array.isArray(guestSessRes) ? list.filter(s => s.is_online).length : (guestSessRes.active_online_count !== undefined ? guestSessRes.active_online_count : list.filter(s => s.is_online).length),
                    total_sessions: Array.isArray(guestSessRes) ? list.length : (guestSessRes.total_sessions !== undefined ? guestSessRes.total_sessions : list.length)
                });
            }
        } catch (err) {
            setError("Failed to load: " + err.message);
        } finally {
            setLoading(false);
            hideLoaderRef.current();
        }
    }, [selectedWeekday]);

    async function handleRevokeGuestSession(id) {
        try {
            await revokeGuestSession(id);
            setMsg("Guest session record removed.");
            playSound('success');
            await refreshGuestSessions();
        } catch (err) {
            playSound('error');
            setError(err.message);
        }
    }

    async function handleLogoutAllGuestUsers() {
        if (!confirm("⚠️ Are you sure you want to LOG OUT ALL active guest portal students?\n\nThis will immediately disconnect all logged-in students and force them back to the login screen.")) return;
        try {
            await logoutAllGuestSessions();
            setMsg("Logged out all active guest portal students successfully.");
            playSound('success');
            await refreshGuestSessions();
        } catch (err) {
            playSound('error');
            setError(err.message);
        }
    }

    async function handleClearAllGuestSessions() {
        if (!confirm("Are you sure you want to clear all guest student session history logs?")) return;
        try {
            await clearGuestSessions();
            setMsg("All guest session logs cleared.");
            playSound('success');
            await refreshGuestSessions();
        } catch (err) {
            playSound('error');
            setError(err.message);
        }
    }

    async function handleToggleGuestPortal(enabled) {
        if (!enabled) {
            const ok = confirm(
                "⚠️ SHUT DOWN THE GUEST PORTAL?\n\n" +
                "• Every student currently signed in as guest will be logged out immediately.\n" +
                "• Anyone trying the guest login will see a 'Guest Portal Closed' screen.\n" +
                "• You can switch it back on anytime from here."
            );
            if (!ok) return;
        }

        setGuestPortalBusy(true);
        try {
            const res = await updateGuestPortalSetting(enabled);
            setGuestPortalEnabled(enabled);
            setMsg(res?.message || (enabled ? "Guest Portal reopened." : "Guest Portal shut down."));
            playSound('success');
            await refreshGuestSessions();
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setGuestPortalBusy(false);
        }
    }

    const filteredGuestSessions = useMemo(() => {
        if (!guestSearch) return guestSessions;
        const q = guestSearch.toLowerCase();
        return guestSessions.filter(gs =>
            (gs.guest_name || "").toLowerCase().includes(q) ||
            (gs.ip_address || "").toLowerCase().includes(q) ||
            (gs.created_at || "").toLowerCase().includes(q)
        );
    }, [guestSearch, guestSessions]);

    async function handleToggleStudyLeave(enabled) {
        if (!enabled) {
            const ok = confirm(
                "⚠️ HIDE STUDY LEAVE FROM EVERYONE?\n\n" +
                "• The STUDY LEAVE card disappears from every dashboard immediately.\n" +
                "• No one can mark study leave attendance while it is off.\n" +
                "• You can switch it back on anytime from here."
            );
            if (!ok) return;
        }

        setStudyLeaveBusy(true);
        setMsg("");
        setError("");
        try {
            const res = await updateStudyLeaveSetting(enabled, studyLeavePowers);
            setStudyLeaveEnabled(res?.enabled === true);
            if (res?.powers) setStudyLeavePowers(prev => ({ ...prev, ...res.powers }));
            setMsg(res?.message || (enabled ? "Study leave enabled for all teachers." : "Study leave hidden from all teachers."));
            playSound('success');
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setStudyLeaveBusy(false);
        }
    }

    async function handleSaveStudyLeavePowers() {
        setStudyLeaveBusy(true);
        setMsg("");
        setError("");
        try {
            const res = await updateStudyLeaveSetting(studyLeaveEnabled, studyLeavePowers);
            if (res?.success === false) {
                throw new Error(res.message || "Failed to save session powers.");
            }
            setStudyLeaveEnabled(res?.enabled === true);
            if (res?.powers) setStudyLeavePowers(prev => ({ ...prev, ...res.powers }));
            setMsg("Study leave session powers updated.");
            playSound('success');
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setStudyLeaveBusy(false);
        }
    }

    async function persistPlatforms(nextPlatforms, successMsg) {
        setPlatformBusy(true);
        setMsg("");
        setError("");
        try {
            const res = await saveStudyLeavePlatforms(nextPlatforms);
            if (res?.success === false) throw new Error(res.message || "Failed to save platforms.");
            setPlatforms(Array.isArray(res?.platforms) ? res.platforms : nextPlatforms);
            if (successMsg) {
                setMsg(successMsg);
                playSound('success');
            }
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setPlatformBusy(false);
        }
    }

    function handleAddPlatform() {
        const name = platformNameInput.trim();
        if (!name) return;
        if (platforms.some(p => p.name.toLowerCase() === name.toLowerCase())) {
            setError("A platform with that name already exists.");
            return;
        }
        setPlatformNameInput("");
        persistPlatforms([...platforms, { id: `p${Date.now()}`, name, classes: [] }], `Platform "${name}" added.`);
    }

    function handleRemovePlatform(platform) {
        const ok = confirm(
            `REMOVE PLATFORM "${platform.name}"?\n\n` +
            "• Its classes go back to the ungrouped list.\n" +
            "• No attendance data is changed."
        );
        if (!ok) return;
        setPlatformModalId(null);
        persistPlatforms(platforms.filter(p => p.id !== platform.id), `Platform "${platform.name}" removed.`);
    }

    function handleTogglePlatformClass(platformId, className) {
        const target = platforms.find(p => p.id === platformId);
        if (!target) return;
        const hasClass = target.classes.includes(className);
        // A class lives on exactly one platform, so picking it here clears it elsewhere.
        const next = platforms.map(p => {
            if (p.id === platformId) {
                return { ...p, classes: hasClass ? p.classes.filter(c => c !== className) : [...p.classes, className] };
            }
            return p.classes.includes(className) ? { ...p, classes: p.classes.filter(c => c !== className) } : p;
        });
        setPlatforms(next);
        persistPlatforms(next);
    }

    function updateHistoryFilter(patch) {
        setHistoryFilters(prev => ({ ...prev, ...patch }));
    }

    // Reloads the study leave history on mount and whenever a filter changes
    useEffect(() => {
        let cancelled = false;
        (async () => {
            setHistoryLoading(true);
            try {
                const res = await getStudyLeaveHistory({
                    date: historyFilters.date || "",
                    session: historyFilters.session || "",
                    class: historyFilters.class || "",
                });
                if (cancelled) return;
                if (res?.success === false) throw new Error(res.message || "Failed to load study leave history.");
                setStudyHistory(Array.isArray(res?.groups) ? res.groups : []);
                setHistoryMeta({ total: res?.total || 0, truncated: res?.truncated === true });
            } catch (err) {
                if (cancelled) return;
                setStudyHistory([]);
                setHistoryMeta({ total: 0, truncated: false });
                setError(err.message);
            } finally {
                if (!cancelled) setHistoryLoading(false);
            }
        })();
        return () => { cancelled = true; };
    }, [historyFilters]);

    useEffect(() => {
        if (activeTab === "system") {
            refreshGuestSessions();
            const interval = setInterval(() => {
                refreshGuestSessions();
            }, 5000);
            return () => clearInterval(interval);
        }
    }, [activeTab, refreshGuestSessions]);

    async function handleToggleSingleSession(checked) {
        setSingleSessionBusy(true);
        setMsg("");
        setError("");
        try {
            const res = await updateSingleSessionSetting(checked);
            setSingleSessionEnabled(res.enabled);
            setMsg(res.enabled ? "Auto-logout of previous session enabled." : "Multi-device logins allowed (auto-logout disabled).");
            playSound('success');
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setSingleSessionBusy(false);
        }
    }

    async function handleSaveStaffCutoff(timeVal) {
        setStaffCutoffBusy(true);
        setMsg("");
        setError("");
        try {
            const res = await updateStaffCutoffSetting(timeVal);
            setStaffCutoffTime(res.cutoff_time || timeVal);
            setMsg(`Staff attendance afternoon cutoff time updated to ${res.cutoff_time || timeVal}.`);
            playSound('success');
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setStaffCutoffBusy(false);
        }
    }

    async function handleSaveGeofence(updatedEnabledVal = null) {
        setGeofenceBusy(true);
        setMsg("");
        setError("");
        try {
            const isEnabled = updatedEnabledVal !== null ? updatedEnabledVal : geofenceEnabled;
            const res = await updateGeofenceSetting({
                enabled: isEnabled,
                latitude: geofenceLat,
                longitude: geofenceLng,
                radius_meters: geofenceRadius
            });
            if (res && res.success) {
                setMsg(res.message || "Campus geofence settings updated.");
                playSound('success');
            } else {
                setError(res?.message || "Failed to update geofence settings.");
                playSound('error');
            }
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setGeofenceBusy(false);
        }
    }

    async function handleFetchAdminLocation() {
        if (typeof navigator === 'undefined' || !navigator.geolocation) {
            setError("Geolocation is not supported by your browser.");
            return;
        }
        setGettingLocation(true);
        setMsg("");
        setError("");
        navigator.geolocation.getCurrentPosition(
            (pos) => {
                const latStr = pos.coords.latitude.toFixed(6);
                const lngStr = pos.coords.longitude.toFixed(6);
                setGeofenceLat(latStr);
                setGeofenceLng(lngStr);
                setMsg(`Campus location captured: Lat ${latStr}, Lng ${lngStr}. Tap 'Save Geofence Settings' to apply.`);
                playSound('success');
                setGettingLocation(false);
            },
            (err) => {
                setError("Location access failed: " + err.message);
                playSound('error');
                setGettingLocation(false);
            },
            { enableHighAccuracy: true, timeout: 10000 }
        );
    }

    async function handleSavePushSetting(enabledVal, timeVal) {
        setPushBusy(true);
        setMsg("");
        setError("");
        try {
            const res = await updatePushSetting({ enabled: enabledVal, reminder_time: timeVal, bell_schedule });
            setPushEnabled(enabledVal);
            setPushReminderTime(timeVal);
            setMsg("Web push notification settings updated successfully.");
            playSound('success');
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setPushBusy(false);
        }
    }

    async function handleSaveBellSchedule(nextSchedule = bellSchedule) {
        setPushBusy(true);
        setMsg("");
        setError("");
        try {
            await updatePushSetting({ enabled: pushEnabled, reminder_time: pushReminderTime, bell_schedule: nextSchedule });
            setBellSchedule(nextSchedule);
            setMsg("Bell schedule saved. Bells play on signed-in devices while the app is open.");
            playSound('success');
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setPushBusy(false);
        }
    }

    function previewBell() {
        if (typeof window === "undefined") return;
        const audio = new Audio("/sounds/bell.mp3");
        audio.play().catch((err) => setError(`Could not play /sounds/bell.mp3: ${err.message}`));
    }

    async function handleSendTestPush() {
        setPushTestBusy(true);
        setMsg("");
        setError("");
        try {
            const res = await sendTestPushNotification(pushTestTitle, pushTestMessage);
            setMsg(res.message || `Test notification sent! Delivered: ${res.delivered || 0}, Failed: ${res.failed || 0}`);
            playSound('success');
        } catch (err) {
            playSound('error');
            setError(err.message);
        } finally {
            setPushTestBusy(false);
        }
    }

    useEffect(() => {
        if (!user || user.role !== 'admin') { router.push("/"); return; }
        fetchData();
    }, [fetchData, router, user]);

    useEffect(() => {
        if (activeTab !== "notifications") return;
        const refreshBellDeliveryLog = async () => {
            try {
                const pushRes = await getPushSetting();
                setBellDeliveryLog(Array.isArray(pushRes?.bell_delivery_log) ? pushRes.bell_delivery_log : []);
                setPushSubCount(pushRes?.subscription_count || 0);
            } catch (_) {}
        };
        refreshBellDeliveryLog();
        const interval = window.setInterval(refreshBellDeliveryLog, 15000);
        return () => window.clearInterval(interval);
    }, [activeTab]);

    async function refreshTeachers() {
        const res = await getAdminTeachers();
        setTeachers(Array.isArray(res) ? res : []);
    }

    async function refreshTimetable() {
        const res = await getAdminTimetable(selectedWeekday);
        setTimetableRows(Array.isArray(res) ? res : []);
    }

    async function refreshSessions() {
        const res = await apiRequest("/admin/sessions");
        setSessions(res.sessions || []);
    }

    function getAuthToken() {
        return typeof window !== "undefined" ? localStorage.getItem("token") : null;
    }

    async function handleRevoke(teacherId) {
        if (!confirm("Log out this teacher?")) return;
        showLoader("Revoking session...");
        try {
            await apiRequest("/admin/revoke-session", { method: "POST", body: JSON.stringify({ teacherId }) });
            await refreshSessions();
            setMsg("Session revoked.");
        } catch (err) { setError(err.message); }
        finally { hideLoader(); }
    }

    async function handleUpload(e) {
        const file = e.target.files[0];
        if (!file || !confirm("REPLACE the database?")) return;
        setUploading(true);
        setError("");
        showLoader("Uploading...");
        const formData = new FormData();
        formData.append("file", file);
        const authToken = getAuthToken();
        try {
            const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || ""}/admin/upload-db`, {
                method: "POST",
                headers: authToken ? { "Authorization": `Bearer ${authToken}` } : {},
                body: formData
            });
            const data = await res.json();
            if (data.success) { playSound('uploadSuccess'); setMsg("Database uploaded!"); await fetchData(); }
            else { playSound('error'); throw new Error(data.message || "Upload failed"); }
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setUploading(false); hideLoader(); }
    }

    function handleDownload() {
        const url = `${process.env.NEXT_PUBLIC_API_URL || ""}/admin/download-db`;
        const authToken = getAuthToken();
        fetch(url, { headers: authToken ? { 'Authorization': `Bearer ${authToken}` } : {} })
            .then(res => res.blob())
            .then(blob => {
                const bUrl = window.URL.createObjectURL(blob);
                const link = document.createElement('a');
                link.href = bUrl;
                link.setAttribute('download', 'attendance_export.db');
                document.body.appendChild(link);
                link.click();
                link.parentNode.removeChild(link);
                playSound('downloadSuccess');
            });
    }

    async function handlePasswordChange(e) {
        e.preventDefault();
        if (newPassword !== confirmPassword) { setError("Passwords don't match."); return; }
        if (newPassword.length < 6) { setError("Min 6 characters."); return; }
        setUpdatingPassword(true);
        setError("");
        showLoader("Updating password...");
        try {
            const res = await apiRequest("/admin/update-password", { method: "POST", body: JSON.stringify({ password: newPassword }) });
            if (res.success) { playSound('success'); setMsg("Password updated!"); setNewPassword(""); setConfirmPassword(""); }
            else throw new Error(res.message || "Failed");
        } catch (err) { setError(err.message); }
        finally { setUpdatingPassword(false); hideLoader(); }
    }

    async function handleResetData() {
        if (!confirm(`Reset ${resetConfig.category.toUpperCase()} data for ${resetConfig.className.toUpperCase()}? This cannot be undone.`)) return;
        setResettingData(true);
        setError("");
        showLoader("Resetting...");
        try {
            const res = await apiRequest("/admin/reset-namaz-data", {
                method: "POST",
                body: JSON.stringify({ category: resetConfig.category, className: resetConfig.className, date: resetConfig.date })
            });
            if (res.success) { playSound('success'); setMsg(res.message || "Reset done."); await fetchData(); }
            else throw new Error(res.message || "Failed");
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setResettingData(false); hideLoader(); }
    }

    async function handleTeacherPhotoUpload(teacher, file) {
        if (!file) return;
        setPhotoBusyTeacherId(teacher.id);
        showLoader(`Uploading photo...`);
        try {
            await uploadTeacherPhoto(teacher.id, file, getAuthToken());
            playSound('uploadSuccess');
            setMsg(`Photo updated for ${teacher.name}.`);
            await refreshTeachers();
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setPhotoBusyTeacherId(null); hideLoader(); }
    }

    async function handleTeacherPhotoRemove(teacher) {
        if (!confirm(`Remove photo for "${teacher.name}"?`)) return;
        setPhotoBusyTeacherId(teacher.id);
        showLoader(`Removing photo...`);
        try {
            await deleteTeacherPhoto(teacher.id);
            playSound('success');
            setMsg(`Photo removed.`);
            await refreshTeachers();
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setPhotoBusyTeacherId(null); hideLoader(); }
    }

    async function handleTeacherDelete(teacher) {
        if (!confirm(`Delete "${teacher.name}"?`)) return;
        setTeachersBusy(true);
        try {
            await deleteAdminTeacher(teacher.id);
            playSound('success');
            setMsg("Teacher deleted.");
            await Promise.all([refreshTeachers(), refreshSessions(), refreshTimetable()]);
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setTeachersBusy(false); }
    }

    async function refreshAnnouncements() {
        const res = await getAdminAnnouncements();
        setAnnouncements(Array.isArray(res) ? res : []);
    }

    function resetAnnouncementForm() {
        setAnnouncementForm({ id: null, heading: "A fresh semester begins", content: "Respected {teacherName}, welcome to the new semester. Kindly review your class list, timetable and assigned periods once before taking attendance.", footer: "If anything goes wrong or does not work correctly, please inform the developer.", active: true, targetTeacherIds: [], type: "announcement" });
    }

    async function handleSaveAnnouncement(e) {
        if (e) e.preventDefault();
        setAnnouncementBusy(true);
        try {
            if (announcementForm.id) { await updateAdminAnnouncement(announcementForm.id, announcementForm); setMsg("Broadcast updated."); }
            else { await createAdminAnnouncement(announcementForm); setMsg("Broadcast created."); }
            playSound('success');
            resetAnnouncementForm();
            await refreshAnnouncements();
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setAnnouncementBusy(false); }
    }

    function handleEditAnnouncement(ann) {
        setAnnouncementForm({ id: ann.id, heading: ann.heading || "", content: ann.content || "", footer: ann.footer || "", active: ann.active ?? true, targetTeacherIds: ann.targetTeacherIds || [], type: ann.type === "blast" ? "blast" : "announcement" });
    }

    async function handleRevokeAllAnnouncements() {
        const activeCount = announcements.filter(a => a.active).length;
        if (!activeCount) { setMsg("No active broadcasts to revoke."); return; }
        if (!confirm(`Revoke all ${activeCount} active broadcast(s)? Teachers will stop seeing them immediately.`)) return;
        setAnnouncementBusy(true);
        try {
            const res = await revokeAllAnnouncements();
            playSound('success');
            setMsg(res?.message || "All broadcasts revoked.");
            await refreshAnnouncements();
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setAnnouncementBusy(false); }
    }

    async function handleDeleteAnnouncement(ann) {
        if (!confirm(`Delete "${ann.heading}"?`)) return;
        setAnnouncementBusy(true);
        try {
            await deleteAdminAnnouncement(ann.id);
            playSound('success');
            setMsg("Deleted.");
            if (announcementForm.id === ann.id) resetAnnouncementForm();
            await refreshAnnouncements();
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setAnnouncementBusy(false); }
    }

    async function handleToggleAnnouncementActive(ann) {
        setAnnouncementBusy(true);
        try {
            const updated = !ann.active;
            await updateAdminAnnouncement(ann.id, { heading: ann.heading, content: ann.content, footer: ann.footer, active: updated });
            playSound('success');
            setMsg(`"${ann.heading}" is now ${updated ? 'active' : 'inactive'}.`);
            await refreshAnnouncements();
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setAnnouncementBusy(false); }
    }

    async function handleOpenViewers(ann) {
        setViewersModal({ open: true, key: ann.announcementKey, heading: ann.heading, list: [], loading: true });
        try {
            const list = await getAnnouncementViewers(ann.announcementKey);
            setViewersModal(prev => ({ ...prev, list: Array.isArray(list) ? list : [], loading: false }));
        } catch (err) { setError(err.message); setViewersModal(prev => ({ ...prev, open: false, loading: false })); }
    }

    async function openTimetableEditor(classId, period, cell) {
        if (editingCell?.classId === classId && editingCell?.period === period) { setEditingCell(null); setSubjectOptions([]); setManualSubjectEntry(false); setTimetableEditor({ classId: "", period: "", teacherId: "", subject: "" }); return; }
        setEditingCell({ classId, period });
        setTimetableEditor({ classId, period, teacherId: cell?.teacherId ? String(cell.teacherId) : "", subject: cell?.subject || "" });
        setManualSubjectEntry(false);
        const teacherId = cell?.teacherId ? String(cell.teacherId) : "";
        if (!teacherId) { setSubjectOptions([]); return; }
        try {
            const options = await getTeacherSubjectOptions(teacherId);
            const normalized = Array.isArray(options) ? options : [];
            setSubjectOptions(normalized);
            if (cell?.subject && !normalized.includes(cell.subject)) setManualSubjectEntry(true);
        } catch (err) { setSubjectOptions([]); setError(err.message); }
    }

    async function handleTeacherChangeForCell(teacherId) {
        setTimetableEditor((prev) => ({ ...prev, teacherId, subject: "" }));
        setManualSubjectEntry(false);
        if (!teacherId) { setSubjectOptions([]); return; }
        try { const opts = await getTeacherSubjectOptions(teacherId); setSubjectOptions(Array.isArray(opts) ? opts : []); }
        catch (err) { setSubjectOptions([]); setError(err.message); }
    }

    async function saveTimetableCell() {
        if (!editingCell) return;
        setTimetableBusy(true);
        try {
            await updateTimetablePeriod({ classId: timetableEditor.classId, weekday: selectedWeekday, period: timetableEditor.period, teacherId: timetableEditor.teacherId || null, subject: timetableEditor.subject });
            playSound('success');
            setMsg("Timetable updated.");
            setEditingCell(null); setTimetableEditor({ classId: "", period: "", teacherId: "", subject: "" }); setSubjectOptions([]); setManualSubjectEntry(false);
            await refreshTimetable();
        } catch (err) { playSound('error'); setError(err.message); }
        finally { setTimetableBusy(false); }
    }
    async function handleToggleCoordinator(teacherId) {
        const tIdStr = String(teacherId);
        const updated = subCoordinators.includes(tIdStr)
            ? subCoordinators.filter(x => x !== tIdStr)
            : [...subCoordinators, tIdStr];
            
        showLoader("Updating coordinators...");
        try {
            await saveSubstituteCoordinators(updated);
            setSubCoordinators(updated);
            setMsg("Substitute coordinators updated.");
            playSound('success');
        } catch (err) {
            setError(err.message);
            playSound('error');
        } finally {
            hideLoader();
        }
    }

    async function handleToggleTimetableEditor(teacherId) {
        const tIdStr = String(teacherId);
        const updated = timetableEditors.includes(tIdStr)
            ? timetableEditors.filter(x => x !== tIdStr)
            : [...timetableEditors, tIdStr];

        showLoader("Updating timetable editors...");
        try {
            await saveTimetableEditors(updated);
            setTimetableEditors(updated);
            setMsg("Timetable editors updated.");
            playSound('success');
        } catch (err) {
            setError(err.message);
            playSound('error');
        } finally {
            hideLoader();
        }
    }

    const filteredTeachers = useMemo(() => {
        const q = teacherSearch.trim().toLowerCase();
        if (!q) return teachers;
        return teachers.filter(t => [t.name, t.username, t.password, t.classTeacherOf].filter(Boolean).some(v => String(v).toLowerCase().includes(q)));
    }, [teacherSearch, teachers]);

    if (loading) return <PencilLoader />;

    return (
        <div className="min-h-screen bg-slate-50 px-4 py-6 font-sans sm:px-6 sm:py-8">
            <div className="mx-auto max-w-7xl space-y-7">

                {/* Header */}
                <div className="overflow-hidden rounded-[2rem] border border-slate-200 bg-white shadow-sm">
                    <div className="flex flex-col gap-6 bg-gradient-to-r from-slate-950 via-slate-900 to-teal-950 px-6 py-7 sm:flex-row sm:items-center sm:justify-between sm:px-9 sm:py-8">
                        <div>
                            <p className="text-[11px] font-bold uppercase tracking-[0.22em] text-teal-300">Administration · Control centre</p>
                            <h1 className="mt-2 text-3xl font-extrabold tracking-tight text-white sm:text-4xl">Settings</h1>
                            <p className="mt-2 max-w-xl text-sm leading-6 text-slate-300">Manage access, attendance, communications and system behaviour from one place.</p>
                        </div>
                        <button onClick={() => router.push("/")} className="inline-flex items-center justify-center gap-2 self-start rounded-xl border border-white/20 bg-white/10 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-white/15 sm:self-auto">
                            <span aria-hidden="true">←</span>
                            Dashboard
                        </button>
                    </div>

                {/* Tabs */}
                    <nav aria-label="Settings categories" className="flex gap-1.5 overflow-x-auto border-t border-slate-200 bg-white p-2 sm:p-3">
                        {TABS.map((tab, index) => (
                            <button key={tab.id} onClick={() => setActiveTab(tab.id)} aria-current={activeTab === tab.id ? "page" : undefined}
                                className={`flex min-h-11 shrink-0 items-center gap-2 rounded-xl px-3.5 py-2.5 text-sm font-semibold transition sm:px-4 ${activeTab === tab.id ? 'bg-teal-700 text-white shadow-sm' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-950'}`}>
                                <span className="text-[11px] font-bold opacity-75">0{index + 1}</span><span>{tab.label}</span>
                            </button>
                        ))}
                    </nav>
                </div>

                {/* Messages */}
                {msg && <div className="rounded-2xl border border-emerald-200 bg-emerald-50 px-5 py-3 text-sm font-bold text-emerald-700">{msg}</div>}
                {error && <div className="rounded-2xl border border-red-200 bg-red-50 px-5 py-3 text-sm font-bold text-red-700">{error}</div>}

                {/* Overview Tab */}
                {activeTab === "overview" && (
                    <div className="space-y-6">
                        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                            {[
                                { label: "Students", value: systemInfo?.totalStudents, tile: "border-teal-100 bg-teal-50/60", valueStyle: "text-teal-900" },
                                { label: "Teachers", value: systemInfo?.totalTeachers, tile: "border-slate-200 bg-white", valueStyle: "text-slate-900" },
                                { label: "Periods", value: systemInfo?.totalClasses, tile: "border-cyan-100 bg-cyan-50/60", valueStyle: "text-cyan-900" },
                                { label: "Uptime", value: systemInfo?.serverUptime, tile: "border-emerald-100 bg-emerald-50/60", valueStyle: "text-emerald-900" },
                            ].map(s => (
                                <div key={s.label} className={`rounded-2xl border p-5 shadow-sm ${s.tile}`}>
                                    <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-slate-500">{s.label}</p>
                                    <p className={`mt-2 text-2xl font-extrabold tracking-tight ${s.valueStyle}`}>{s.value || "—"}</p>
                                </div>
                            ))}
                        </div>

                        {/* Sessions */}
                        <div className="rounded-3xl border border-gray-100 bg-white overflow-hidden">
                            <div className="px-6 py-5 border-b border-gray-50 flex items-center justify-between">
                                <h2 className="text-lg font-black text-gray-900">Active Sessions</h2>
                                <span className="text-xs font-bold text-gray-400">{sessions.length} teachers</span>
                            </div>
                            <div className="overflow-x-auto">
                                <table className="w-full text-left">
                                    <thead className="bg-gray-50/80">
                                        <tr>
                                            {["Teacher", "Username", "Class", "Last Login", "Status", ""].map(h => (
                                                <th key={h} className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">{h}</th>
                                            ))}
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-gray-50">
                                        {sessions.map(s => (
                                            <tr key={s.id} className="hover:bg-gray-50/50 transition-colors">
                                                <td className="px-6 py-4 font-bold text-gray-800">{s.name}</td>
                                                <td className="px-6 py-4 font-mono text-xs font-bold text-[#0d9488]">{s.username}</td>
                                                <td className="px-6 py-4 text-sm text-gray-500">{s.class || "—"}</td>
                                                <td className="px-6 py-4 text-xs text-gray-400">{s.last_login || "Never"}</td>
                                                <td className="px-6 py-4">
                                                    {s.session_active ? (
                                                        <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-[10px] font-black text-emerald-700 uppercase">
                                                            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" /> Active
                                                        </span>
                                                    ) : (
                                                        <span className="rounded-full bg-gray-100 px-3 py-1 text-[10px] font-black text-gray-400 uppercase">Offline</span>
                                                    )}
                                                </td>
                                                <td className="px-6 py-4 text-right">
                                                    {s.session_active && (
                                                        <button onClick={() => handleRevoke(s.id)} className="text-xs font-bold text-red-500 hover:text-red-700 transition-colors">Revoke</button>
                                                    )}
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>

                        {/* Student Guest Sessions Tracker Card */}
                        <div className="rounded-3xl border border-indigo-100 bg-white overflow-hidden shadow-sm space-y-0">
                            <div className="px-6 py-5 border-b border-gray-100 bg-gradient-to-r from-indigo-50/60 to-white flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
                                <div>
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl">🎓</span>
                                        <h2 className="text-lg font-black text-indigo-950">Student Guest Portal Logins</h2>
                                        <span className="px-2.5 py-0.5 rounded-full text-[10px] font-black uppercase tracking-wider bg-indigo-100 text-indigo-800">
                                            Universal Guest Account
                                        </span>
                                    </div>
                                    <p className="text-xs text-gray-500 font-medium mt-0.5">
                                        Shows all students who logged in using the universal guest account along with their entered names.
                                    </p>
                                </div>
                                <div className="flex items-center gap-2 flex-wrap sm:flex-nowrap">
                                    <button
                                        onClick={handleLogoutAllGuestUsers}
                                        className="px-3.5 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-black uppercase tracking-wider transition-all shadow-md shadow-rose-200 active:scale-95 flex items-center gap-1.5"
                                        title="Log out all active guest students immediately"
                                    >
                                        <span>🚨</span>
                                        <span>Logout All Guest Users</span>
                                    </button>
                                    <button
                                        onClick={refreshGuestSessions}
                                        disabled={loadingGuestSessions}
                                        className="px-3.5 py-2 rounded-xl bg-indigo-50 hover:bg-indigo-100 text-indigo-700 text-xs font-bold transition-all flex items-center gap-1.5 border border-indigo-100 active:scale-95 disabled:opacity-50"
                                        title="Refresh sessions list"
                                    >
                                        <span>🔄</span>
                                        <span>{loadingGuestSessions ? "Refreshing..." : "Refresh"}</span>
                                    </button>
                                    {guestSessions.length > 0 && (
                                        <button
                                            onClick={handleClearAllGuestSessions}
                                            className="px-3.5 py-2 rounded-xl bg-gray-100 hover:bg-gray-200 text-gray-700 text-xs font-bold transition-all border border-gray-200 active:scale-95"
                                            title="Clear guest login history log"
                                        >
                                            Clear Logs
                                        </button>
                                    )}
                                </div>
                            </div>

                            {/* Guest Portal Kill-Switch */}
                            <div className="px-6 py-4 border-b border-indigo-100 bg-gradient-to-r from-indigo-50/70 to-white flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
                                <div className="flex items-start gap-3">
                                    <span className={`mt-1.5 h-2.5 w-2.5 rounded-full shrink-0 ${guestPortalEnabled ? 'bg-emerald-500 animate-pulse' : 'bg-rose-500'}`} />
                                    <div>
                                        <p className="text-xs font-black text-gray-900 uppercase tracking-widest">Guest Portal Access</p>
                                        <p className="text-[11px] font-semibold text-gray-500 mt-0.5">
                                            {guestPortalBusy
                                                ? "Applying change..."
                                                : guestPortalEnabled
                                                    ? "Open — anyone can sign in with the universal guest account."
                                                    : "Shut down — every guest is logged out and guest sign-in is blocked."}
                                        </p>
                                    </div>
                                </div>
                                <label className="inline-flex items-center gap-3 cursor-pointer select-none shrink-0">
                                    <input
                                        type="checkbox"
                                        checked={guestPortalEnabled}
                                        disabled={guestPortalBusy}
                                        onChange={(e) => handleToggleGuestPortal(e.target.checked)}
                                        className="h-5 w-5 rounded border-gray-300 text-indigo-600 focus:ring-indigo-500 disabled:opacity-50"
                                    />
                                    <span className={`text-[10px] font-black uppercase tracking-wider px-3.5 py-1.5 rounded-full border transition-all ${guestPortalEnabled ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-rose-50 text-rose-700 border-rose-200'}`}>
                                        {guestPortalBusy ? "Saving..." : guestPortalEnabled ? "Portal Open" : "Portal Shut Down"}
                                    </span>
                                </label>
                            </div>

                            {/* Live KPI Header */}
                            <div className="p-6 grid grid-cols-2 sm:grid-cols-3 gap-4 bg-gray-50/50 border-b border-gray-100">
                                <div className="bg-emerald-50/70 border border-emerald-100 rounded-2xl p-4">
                                    <span className="text-[10px] font-black uppercase tracking-wider text-emerald-700">Currently Active / Online</span>
                                    <p className="text-2xl font-black text-emerald-600 mt-1 flex items-center gap-2">
                                        {guestSessionStats.active_online_count}
                                        <span className="h-2.5 w-2.5 rounded-full bg-emerald-500 animate-ping" />
                                    </p>
                                    <p className="text-[10px] text-emerald-700 font-medium mt-0.5">Active in last 15 mins</p>
                                </div>
                                <div className="bg-indigo-50/70 border border-indigo-100 rounded-2xl p-4">
                                    <span className="text-[10px] font-black uppercase tracking-wider text-indigo-700">Total Recorded Logins</span>
                                    <p className="text-2xl font-black text-indigo-900 mt-1">{guestSessionStats.total_sessions}</p>
                                    <p className="text-[10px] text-indigo-700 font-medium mt-0.5">Logged student sessions</p>
                                </div>
                                <div className="col-span-2 sm:col-span-1 bg-white border border-gray-100 rounded-2xl p-3 flex items-center">
                                    <input
                                        type="text"
                                        placeholder="Search student name..."
                                        value={guestSearch}
                                        onChange={(e) => setGuestSearch(e.target.value)}
                                        className="w-full text-xs font-bold text-gray-800 placeholder:text-gray-400 bg-gray-50 border border-gray-150 rounded-xl px-3 py-2 outline-none focus:ring-2 focus:ring-indigo-500/20"
                                    />
                                </div>
                            </div>

                            {/* Table View */}
                            <div className="overflow-x-auto">
                                <table className="w-full text-left">
                                    <thead className="bg-gray-50/80 border-b border-gray-100">
                                        <tr>
                                            <th className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">Student / Guest Name</th>
                                            <th className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">Status</th>
                                            <th className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">Login Time</th>
                                            <th className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">Last Active</th>
                                            <th className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest text-right">Action</th>
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-gray-50">
                                        {filteredGuestSessions.length === 0 ? (
                                            <tr>
                                                <td colSpan={5} className="px-6 py-8 text-center text-xs text-gray-400 font-bold uppercase tracking-wider">
                                                    No guest student logins recorded yet.
                                                </td>
                                            </tr>
                                        ) : (
                                            filteredGuestSessions.map((gs) => (
                                                <tr key={gs.id} className="hover:bg-indigo-50/20 transition-colors">
                                                    <td className="px-6 py-4">
                                                        <div className="flex items-center gap-3">
                                                            <div className={`h-8.5 w-8.5 rounded-xl flex items-center justify-center font-black text-xs text-white shrink-0 ${gs.is_online ? 'bg-gradient-to-br from-emerald-500 to-teal-600' : 'bg-gradient-to-br from-slate-400 to-gray-500'}`}>
                                                                🎓
                                                            </div>
                                                            <div>
                                                                <p className="font-extrabold text-gray-900 text-xs">{gs.guest_name}</p>
                                                                <p className="text-[9.5px] font-bold text-gray-400">Guest User • IP: {gs.ip_address}</p>
                                                            </div>
                                                        </div>
                                                    </td>
                                                    <td className="px-6 py-4">
                                                        {gs.is_online ? (
                                                            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-[10px] font-black uppercase tracking-wider bg-emerald-50 text-emerald-700 border border-emerald-200">
                                                                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" />
                                                                ONLINE NOW
                                                            </span>
                                                        ) : (
                                                            <span className="inline-flex items-center gap-1 px-3 py-1 rounded-full text-[10px] font-bold uppercase tracking-wider bg-gray-50 text-gray-400 border border-gray-200">
                                                                OFFLINE
                                                            </span>
                                                        )}
                                                    </td>
                                                    <td className="px-6 py-4 text-xs font-semibold text-gray-600">
                                                        {gs.created_at || "—"}
                                                    </td>
                                                    <td className="px-6 py-4 text-xs font-semibold text-gray-600">
                                                        {gs.last_active || "—"}
                                                    </td>
                                                    <td className="px-6 py-4 text-right">
                                                        <button
                                                            onClick={() => handleRevokeGuestSession(gs.id)}
                                                            className="px-2.5 py-1 rounded-lg text-[10px] font-bold uppercase text-rose-500 hover:bg-rose-50 border border-rose-100 transition-all active:scale-95"
                                                        >
                                                            Remove Log
                                                        </button>
                                                    </td>
                                                </tr>
                                            ))
                                        )}
                                    </tbody>
                                </table>
                            </div>
                        </div>
                    </div>
                )}

                {/* Teachers Tab */}
                {activeTab === "teachers" && (
                    <div className="space-y-6">
                        {/* Teacher List Visibility Info Banner */}
                        <div className="rounded-3xl border border-teal-100 bg-teal-50/60 p-6 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
                            <div className="space-y-1">
                                <div className="flex items-center gap-2">
                                    <span className="text-xl">👥</span>
                                    <h2 className="text-base font-black text-teal-900">Teacher List Visibility Controls</h2>
                                </div>
                                <p className="text-xs text-teal-800/80 max-w-2xl font-medium">
                                    Use the <strong>"Show in Teachers List"</strong> toggle in the table below for each staff member to choose who appears in the Dashboard Teachers List, substitute planner, and teacher report selectors.
                                </p>
                            </div>
                            <div className="flex items-center gap-2 text-xs font-bold text-teal-800 bg-white px-3 py-1.5 rounded-xl border border-teal-100 shadow-sm shrink-0">
                                <span>Checked = Shown</span>
                                <span>•</span>
                                <span>Unchecked = Hidden</span>
                            </div>
                        </div>

                        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                            <input type="text" value={teacherSearch} onChange={(e) => setTeacherSearch(e.target.value)} placeholder="Search teachers & staff..."
                                className="rounded-2xl border border-gray-100 bg-white px-5 py-3 text-sm font-medium outline-none focus:ring-4 focus:ring-[#0d9488]/10 flex-1 sm:max-w-xs" />
                            <button onClick={openCreateTeacherModal} className="rounded-2xl bg-[#0d9488] px-6 py-3 text-sm font-bold text-white hover:bg-[#0a7a70] transition-all shadow-lg shadow-[#0d9488]/20">
                                + Add Teacher / Staff
                            </button>
                        </div>
                        <div className="rounded-3xl border border-gray-100 bg-white overflow-hidden">
                            <div className="overflow-x-auto">
                                <table className="w-full min-w-[800px] text-left">
                                    <thead className="bg-gray-50/80">
                                        <tr>
                                            {["Photo", "Name", "Username", "Password", "Class", "Show in Teachers List", "Actions"].map(h => (
                                                <th key={h} className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">{h}</th>
                                            ))}
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-gray-50">
                                        {filteredTeachers.map(teacher => (
                                            <tr key={teacher.id} className="hover:bg-gray-50/50 transition-colors">
                                                <td className="px-6 py-4">
                                                    <div className="flex items-center gap-3">
                                                        {teacher.imageUrl ? (
                                                            <img src={teacher.imageUrl} alt="" className="h-12 w-12 rounded-xl object-cover border border-gray-100" />
                                                        ) : (
                                                            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-gray-100 text-sm font-black text-gray-400">
                                                                {teacher.name?.charAt(0) || "T"}
                                                            </div>
                                                        )}
                                                        <div className="flex flex-col gap-1">
                                                            <label className={`cursor-pointer rounded-lg px-2 py-1 text-[9px] font-bold uppercase tracking-wider text-white text-center transition-all ${photoBusyTeacherId === teacher.id ? "bg-gray-300" : "bg-[#0d9488] hover:bg-[#0a7a70]"}`}>
                                                                {photoBusyTeacherId === teacher.id ? "..." : "Photo"}
                                                                <input type="file" accept="image/*" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; handleTeacherPhotoUpload(teacher, f); }} />
                                                            </label>
                                                            <button onClick={() => handleTeacherPhotoRemove(teacher)} disabled={!teacher.imageUrl} className="rounded-lg border border-gray-100 px-2 py-1 text-[9px] font-bold uppercase tracking-wider text-gray-400 hover:text-red-500 disabled:opacity-30 transition-all">
                                                                Remove
                                                            </button>
                                                        </div>
                                                    </div>
                                                </td>
                                                <td className="px-6 py-4">
                                                    <p className="font-bold text-gray-800">{teacher.name}</p>
                                                    <p className="text-[10px] text-gray-400">ID {teacher.id}</p>
                                                </td>
                                                <td className="px-6 py-4 font-mono text-xs font-bold text-[#0d9488]">{teacher.username}</td>
                                                <td className="px-6 py-4">
                                                    <span className={`rounded-lg px-2.5 py-1 font-mono text-xs font-bold ${teacher.hasPassword ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"}`}>
                                                        {teacher.password}
                                                    </span>
                                                </td>
                                                <td className="px-6 py-4 text-sm text-gray-500">{teacher.classTeacherOf || "—"}</td>
                                                <td className="px-6 py-4">
                                                    <label className="inline-flex items-center gap-2 cursor-pointer select-none">
                                                        <input
                                                            type="checkbox"
                                                            checked={teacher.is_teacher === 1 || teacher.is_teacher === true}
                                                            disabled={teachersBusy}
                                                            onChange={(e) => handleToggleTeacherStatus(teacher, e.target.checked)}
                                                            className="h-4 w-4 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]"
                                                        />
                                                        <span className={`text-xs font-semibold ${teacher.is_teacher === 1 || teacher.is_teacher === true ? "text-emerald-700" : "text-amber-700"}`}>
                                                            {teacher.is_teacher === 1 || teacher.is_teacher === true ? "Shown in Teachers List" : "Hidden from Teachers List"}
                                                        </span>
                                                    </label>
                                                </td>
                                                <td className="px-6 py-4">
                                                    <div className="flex gap-2">
                                                        <button onClick={() => openEditTeacherModal(teacher)} className="rounded-lg border border-gray-200 px-3 py-1.5 text-[10px] font-bold uppercase text-gray-600 hover:bg-gray-50 transition-all">Edit</button>
                                                        <button onClick={() => handleTeacherDelete(teacher)} disabled={teachersBusy} className="rounded-lg border border-red-100 px-3 py-1.5 text-[10px] font-bold uppercase text-red-500 hover:bg-red-50 disabled:opacity-50 transition-all">Delete</button>
                                                    </div>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>
                    </div>
                )}

                {/* Timetable Tab */}
                {activeTab === "timetable" && (
                    <div className="space-y-6">
                        <div className="flex flex-wrap gap-2">
                            {DAYS.map((day, idx) => (
                                <button key={day} onClick={() => setSelectedWeekday(idx)}
                                    className={`px-4 py-2 rounded-xl text-xs font-bold uppercase transition-all ${selectedWeekday === idx ? "bg-[#0d9488] text-white shadow-lg shadow-[#0d9488]/20" : "bg-white border border-gray-100 text-gray-500 hover:bg-gray-50"}`}>
                                    {day.slice(0, 3)}
                                </button>
                            ))}
                        </div>
                        <div className="rounded-3xl border border-gray-100 bg-white overflow-hidden">
                            <div className="overflow-auto">
                                <table className="w-full min-w-[900px] text-left">
                                    <thead className="bg-gray-50/80">
                                        <tr>
                                            <th className="px-6 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">Class</th>
                                            {PERIODS.map(p => <th key={p} className="px-4 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">{p}</th>)}
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-gray-50">
                                        {timetableRows.map(row => (
                                            <tr key={row.class}>
                                                <td className="px-6 py-4 font-bold text-gray-800">{row.class}</td>
                                                {PERIODS.map(period => {
                                                    const cell = row.periods?.[period] || {};
                                                    const isEditing = editingCell?.classId === row.class && editingCell?.period === period;
                                                    return (
                                                        <td key={period} className="px-4 py-3 align-top">
                                                            <div className={`rounded-2xl border p-3 transition-all cursor-pointer ${isEditing ? "border-[#0d9488]/30 bg-[#0d9488]/5 shadow-md" : "border-gray-100 bg-gray-50/50 hover:border-gray-200"}`}
                                                                onClick={() => openTimetableEditor(row.class, period, cell)}>
                                                                <p className="text-xs font-bold text-gray-700">{cell.subject || "—"}</p>
                                                                <p className="text-[10px] text-gray-400 mt-0.5">{cell.teacher || "Empty"}</p>
                                                            </div>
                                                            {isEditing && (
                                                                <div className="mt-2 space-y-2 rounded-xl border border-[#0d9488]/20 bg-white p-3 shadow-lg" onClick={e => e.stopPropagation()}>
                                                                    <select value={timetableEditor.teacherId} onChange={(e) => handleTeacherChangeForCell(e.target.value)}
                                                                        className="w-full rounded-xl border border-gray-100 px-3 py-2 text-xs font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20">
                                                                        <option value="">Clear</option>
                                                                        {teachers.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
                                                                    </select>
                                                                    <div className="flex items-center justify-between">
                                                                        <label className="text-[10px] font-bold text-gray-400 uppercase">Subject</label>
                                                                        <button onClick={() => setManualSubjectEntry(p => !p)} disabled={!timetableEditor.teacherId}
                                                                            className="text-[10px] font-bold text-[#0d9488] disabled:text-gray-300">{manualSubjectEntry ? "List" : "Type"}</button>
                                                                    </div>
                                                                    {manualSubjectEntry ? (
                                                                        <input list={`sub-${row.class}-${period}`} value={timetableEditor.subject} onChange={(e) => setTimetableEditor(p => ({ ...p, subject: e.target.value }))} disabled={!timetableEditor.teacherId}
                                                                            className="w-full rounded-xl border border-gray-100 px-3 py-2 text-xs outline-none focus:ring-2 focus:ring-[#0d9488]/20 disabled:bg-gray-100" />
                                                                    ) : (
                                                                        <select value={timetableEditor.subject} onChange={(e) => setTimetableEditor(p => ({ ...p, subject: e.target.value }))} disabled={!timetableEditor.teacherId}
                                                                            className="w-full rounded-xl border border-gray-100 px-3 py-2 text-xs outline-none focus:ring-2 focus:ring-[#0d9488]/20 disabled:bg-gray-100">
                                                                            <option value="">Select</option>
                                                                            {subjectOptions.map(s => <option key={s} value={s}>{s}</option>)}
                                                                        </select>
                                                                    )}
                                                                    <div className="flex gap-2">
                                                                        <button onClick={() => { setEditingCell(null); setSubjectOptions([]); setManualSubjectEntry(false); setTimetableEditor({ classId: "", period: "", teacherId: "", subject: "" }); }}
                                                                            className="flex-1 rounded-xl border border-gray-100 py-2 text-[10px] font-bold uppercase text-gray-500">Cancel</button>
                                                                        <button onClick={saveTimetableCell} disabled={timetableBusy}
                                                                            className="flex-1 rounded-xl bg-[#0d9488] py-2 text-[10px] font-bold uppercase text-white hover:bg-[#0a7a70] disabled:opacity-50">Save</button>
                                                                    </div>
                                                                </div>
                                                            )}
                                                        </td>
                                                    );
                                                })}
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>
                    </div>
                )}

                {/* Broadcasts Tab */}
                {activeTab === "broadcasts" && (
                    <div className="space-y-6">
                        <div className="grid grid-cols-1 lg:grid-cols-[380px_1fr] gap-6">
                            <div className="rounded-3xl border border-gray-100 bg-white p-6 h-fit">
                                <h3 className="text-sm font-bold text-gray-900 mb-4">{announcementForm.id ? "Edit Broadcast" : "New Broadcast"}</h3>
                                <form onSubmit={handleSaveAnnouncement} className="space-y-4">
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Heading</label>
                                        <input type="text" value={announcementForm.heading} onChange={(e) => setAnnouncementForm(p => ({ ...p, heading: e.target.value }))}
                                            className="w-full rounded-xl border border-gray-100 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20" required />
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Content</label>
                                        <textarea value={announcementForm.content} onChange={(e) => setAnnouncementForm(p => ({ ...p, content: e.target.value }))} rows={4}
                                            className="w-full rounded-xl border border-gray-100 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20 resize-none" required />
                                        <p className="mt-1 text-[9px] font-bold text-[#0d9488] uppercase">Use {"{teacherName}"} for personalization</p>
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Footer</label>
                                        <input type="text" value={announcementForm.footer} onChange={(e) => setAnnouncementForm(p => ({ ...p, footer: e.target.value }))}
                                            className="w-full rounded-xl border border-gray-100 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20" />
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Type</label>
                                        <div className="grid grid-cols-2 gap-2">
                                            <button type="button"
                                                onClick={() => setAnnouncementForm(p => ({ ...p, type: "announcement" }))}
                                                className={`rounded-xl border px-3 py-3 text-xs font-bold transition-all ${announcementForm.type !== "blast" ? "border-[#0d9488] bg-[#0d9488]/10 text-[#0d9488]" : "border-gray-100 bg-gray-50/50 text-gray-500 hover:bg-gray-50"}`}>
                                                📢 Announcement
                                            </button>
                                            <button type="button"
                                                onClick={() => setAnnouncementForm(p => ({ ...p, type: "blast" }))}
                                                className={`rounded-xl border px-3 py-3 text-xs font-bold transition-all ${announcementForm.type === "blast" ? "border-orange-400 bg-orange-50 text-orange-600" : "border-gray-100 bg-gray-50/50 text-gray-500 hover:bg-gray-50"}`}>
                                                📄 Paper Blast
                                            </button>
                                        </div>
                                        <p className="mt-1 text-[9px] font-bold text-gray-400 uppercase">Paper Blast flies in as a paper sheet — shows once per teacher</p>
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Send To</label>
                                        <div className="rounded-xl border border-gray-100 bg-gray-50/50 p-3 max-h-40 overflow-y-auto space-y-1.5">
                                            <label className="flex items-center gap-2.5 cursor-pointer px-2 py-1.5 rounded-lg hover:bg-white transition-all">
                                                <input type="checkbox" checked={announcementForm.targetTeacherIds.length === 0}
                                                    onChange={() => setAnnouncementForm(p => ({ ...p, targetTeacherIds: [] }))}
                                                    className="h-4 w-4 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]" />
                                                <span className="text-sm font-bold text-gray-700">All Teachers</span>
                                            </label>
                                            <div className="border-t border-gray-100 my-1" />
                                            {teachers.map(t => (
                                                <label key={t.id} className="flex items-center gap-2.5 cursor-pointer px-2 py-1.5 rounded-lg hover:bg-white transition-all">
                                                    <input type="checkbox"
                                                        checked={announcementForm.targetTeacherIds.includes(String(t.id))}
                                                        onChange={(e) => {
                                                            const id = String(t.id);
                                                            setAnnouncementForm(p => ({
                                                                ...p,
                                                                targetTeacherIds: e.target.checked
                                                                    ? [...p.targetTeacherIds, id]
                                                                    : p.targetTeacherIds.filter(x => x !== id)
                                                            }));
                                                        }}
                                                        className="h-4 w-4 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]" />
                                                    <span className="text-sm font-medium text-gray-700">{t.name}</span>
                                                    <span className="text-[10px] text-gray-400">@{t.username}</span>
                                                </label>
                                            ))}
                                        </div>
                                        {announcementForm.targetTeacherIds.length > 0 && (
                                            <p className="mt-1 text-[9px] font-bold text-[#0d9488] uppercase">{announcementForm.targetTeacherIds.length} teacher(s) selected</p>
                                        )}
                                    </div>
                                    <label className="flex items-center gap-3 cursor-pointer">
                                        <input type="checkbox" checked={announcementForm.active} onChange={(e) => setAnnouncementForm(p => ({ ...p, active: e.target.checked }))}
                                            className="h-5 w-5 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]" />
                                        <span className="text-sm font-bold text-gray-600">Active</span>
                                    </label>
                                    <div className="flex gap-2">
                                        <button type="submit" disabled={announcementBusy}
                                            className="flex-1 rounded-xl bg-[#0d9488] py-3 text-xs font-bold uppercase text-white hover:bg-[#0a7a70] disabled:opacity-50 transition-all">
                                            {announcementForm.id ? "Save" : "Publish"}
                                        </button>
                                        {announcementForm.id && (
                                            <button type="button" onClick={resetAnnouncementForm}
                                                className="rounded-xl border border-gray-200 px-4 py-3 text-xs font-bold uppercase text-gray-500 hover:bg-gray-50 transition-all">Cancel</button>
                                        )}
                                    </div>
                                </form>
                            </div>
                            <div className="space-y-3">
                                <div className="flex items-center justify-between gap-3">
                                    <h3 className="text-sm font-bold text-gray-900">History</h3>
                                    <button
                                        onClick={handleRevokeAllAnnouncements}
                                        disabled={announcementBusy || !announcements.some(a => a.active)}
                                        className="rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-[10px] font-black uppercase tracking-wider text-red-600 hover:bg-red-100 disabled:opacity-40 disabled:cursor-not-allowed transition-all"
                                    >
                                        ⛔ Revoke All
                                    </button>
                                </div>
                                <div className="space-y-3 max-h-[500px] overflow-y-auto pr-1">
                                    {announcements.map(ann => (
                                        <div key={ann.id} className="rounded-2xl border border-gray-100 bg-white p-5 hover:shadow-md transition-all">
                                            <div className="flex items-start justify-between gap-4">
                                            <div className="min-w-0 flex-1">
                                                <div className="flex items-center gap-2 flex-wrap">
                                                    <span className={`px-2 py-0.5 rounded-full text-[9px] font-bold uppercase ${ann.active ? 'bg-emerald-50 text-emerald-700' : 'bg-gray-100 text-gray-500'}`}>
                                                        {ann.active ? "Active" : "Off"}
                                                    </span>
                                                    {ann.type === "blast" && (
                                                        <span className="px-2 py-0.5 rounded-full text-[9px] font-bold uppercase bg-orange-50 text-orange-600">
                                                            📄 Paper Blast
                                                        </span>
                                                    )}
                                                    {ann.targetTeacherIds && ann.targetTeacherIds.length > 0 ? (
                                                        <span className="px-2 py-0.5 rounded-full text-[9px] font-bold uppercase bg-blue-50 text-blue-700">
                                                            {ann.targetTeacherIds.length} teacher(s)
                                                        </span>
                                                    ) : (
                                                        <span className="px-2 py-0.5 rounded-full text-[9px] font-bold uppercase bg-gray-50 text-gray-500">All</span>
                                                    )}
                                                    <button onClick={() => handleOpenViewers(ann)} className="text-[9px] font-bold text-[#0d9488] hover:underline">
                                                        {ann.dismissedCount || 0} dismissed
                                                    </button>
                                                </div>
                                                    <h4 className="mt-2 font-bold text-gray-900">{ann.heading}</h4>
                                                    <p className="mt-1 text-sm text-gray-500 line-clamp-2">{ann.content}</p>
                                                    <p className="mt-2 text-[9px] text-gray-300 uppercase">{ann.createdAt}</p>
                                                </div>
                                                <div className="flex gap-1.5 shrink-0">
                                                    <button onClick={() => handleEditAnnouncement(ann)} className="rounded-lg border border-gray-200 px-2.5 py-1.5 text-[10px] font-bold uppercase text-gray-600 hover:bg-gray-50">Edit</button>
                                                    <button onClick={() => handleToggleAnnouncementActive(ann)}
                                                        className={`rounded-lg border px-2.5 py-1.5 text-[10px] font-bold uppercase ${ann.active ? 'border-amber-200 text-amber-600 hover:bg-amber-50' : 'border-emerald-200 text-emerald-600 hover:bg-emerald-50'}`}>
                                                        {ann.active ? "Disable" : "Enable"}
                                                    </button>
                                                    <button onClick={() => handleDeleteAnnouncement(ann)} className="rounded-lg border border-red-100 px-2.5 py-1.5 text-[10px] font-bold uppercase text-red-500 hover:bg-red-50">Del</button>
                                                </div>
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        </div>
                    </div>
                )}

                {/* Notifications Tab */}
                {activeTab === "notifications" && (
                    <div className="space-y-6">
                        <div className="rounded-3xl border border-purple-100 bg-white p-6 shadow-sm">
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-4">
                                <div className="space-y-1">
                                    <div className="flex items-center gap-2">
                                        <span className="text-2xl">🔔</span>
                                        <h2 className="text-lg font-black text-gray-900">Web Push Notifications & Attendance Reminders</h2>
                                    </div>
                                    <p className="text-xs text-gray-500 max-w-xl">
                                        Configure browser push notifications and daily automated <b>"DONT SCANNED YET"</b> attendance reminders sent to teachers who haven't marked attendance.
                                    </p>
                                </div>
                                <label className="inline-flex items-center gap-3 cursor-pointer select-none self-start sm:self-center">
                                    <input
                                        type="checkbox"
                                        checked={pushEnabled}
                                        disabled={pushBusy}
                                        onChange={(e) => {
                                            const val = e.target.checked;
                                            setPushEnabled(val);
                                            handleSavePushSetting(val, pushReminderTime);
                                        }}
                                        className="h-5 w-5 rounded border-gray-300 text-purple-600 focus:ring-purple-500"
                                    />
                                    <span className={`text-xs font-bold uppercase tracking-wider px-3.5 py-1.5 rounded-full border transition-all ${pushEnabled ? 'bg-purple-50 text-purple-700 border-purple-200' : 'bg-gray-50 text-gray-500 border-gray-200'}`}>
                                        {pushEnabled ? "Push System Active" : "Push System Disabled"}
                                    </span>
                                </label>
                            </div>

                            <div className="pt-4 border-t border-gray-100 grid grid-cols-1 md:grid-cols-2 gap-4">
                                <div>
                                    <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">
                                        Daily Reminder Time (08:00 AM Default)
                                    </label>
                                    <div className="flex gap-2">
                                        <input
                                            type="time"
                                            value={pushReminderTime}
                                            onChange={(e) => setPushReminderTime(e.target.value)}
                                            disabled={!pushEnabled || pushBusy}
                                            className="flex-1 rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2 text-sm font-semibold outline-none focus:border-purple-500 disabled:opacity-50"
                                        />
                                        <button
                                            type="button"
                                            onClick={() => handleSavePushSetting(pushEnabled, pushReminderTime)}
                                            disabled={!pushEnabled || pushBusy}
                                            className="px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-bold transition-all disabled:opacity-50"
                                        >
                                            {pushBusy ? "Saving..." : "Save Time"}
                                        </button>
                                    </div>
                                    <p className="mt-1 text-[11px] text-gray-400">
                                        Sends automated reminder to teachers who haven't scanned QR code by this time today.
                                    </p>
                                </div>

                                <div>
                                    <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">
                                        Active Subscribed Devices
                                    </label>
                                    <div className="rounded-xl bg-purple-50/50 border border-purple-100 p-3 flex items-center justify-between">
                                        <div>
                                            <span className="text-xl font-black text-purple-700">{pushSubCount}</span>
                                            <span className="text-xs text-purple-600 font-medium ml-2">Registered PWA / Web devices</span>
                                        </div>
                                        <span className="text-xs font-bold text-purple-600 bg-purple-100 px-2.5 py-1 rounded-lg">Active</span>
                                    </div>
                                </div>
                            </div>

                            <div className="mt-6 rounded-2xl border border-amber-100 bg-amber-50/50 p-4">
                                <div className="flex flex-wrap items-center justify-between gap-3">
                                    <div>
                                        <h3 className="text-sm font-black text-gray-900">School Bell Schedule</h3>
                                        <p className="mt-1 text-[11px] text-gray-500">Add multiple daily bell times. Bell notifications can reach push-enabled devices when the app is closed; device notification settings control their sound.</p>
                                    </div>
                                    <button type="button" onClick={previewBell} className="rounded-xl border border-amber-200 bg-white px-3 py-2 text-xs font-bold text-amber-800 hover:bg-amber-100">🔔 Test Bell</button>
                                </div>
                                <div className="mt-4 flex flex-col gap-2 sm:flex-row">
                                    <input type="time" value={newBellTime} onChange={(e) => setNewBellTime(e.target.value)} className="rounded-xl border border-gray-200 bg-white px-3.5 py-2 text-sm font-semibold" />
                                    <button type="button" disabled={pushBusy || bellSchedule.some((entry) => entry.time === newBellTime)} onClick={() => handleSaveBellSchedule([...bellSchedule, { id: `${Date.now()}`, time: newBellTime, enabled: true, message: "" }].sort((a, b) => a.time.localeCompare(b.time)))} className="rounded-xl bg-amber-500 px-4 py-2 text-xs font-black text-white hover:bg-amber-600 disabled:opacity-50">Add Bell Time</button>
                                    <button type="button" disabled={pushBusy} onClick={() => handleSaveBellSchedule()} className="rounded-xl bg-slate-900 px-4 py-2 text-xs font-black text-white hover:bg-black disabled:opacity-50">{pushBusy ? "Saving..." : "Save Bell Schedule"}</button>
                                </div>
                                <div className="mt-3 space-y-2">
                                    {bellSchedule.length === 0 ? <p className="rounded-xl border border-dashed border-amber-200 bg-white/70 px-3 py-4 text-center text-xs text-gray-400">No bell times added yet.</p> : bellSchedule.map((entry) => (
                                        <div key={entry.id || entry.time} className="rounded-xl border border-gray-100 bg-white px-3 py-3">
                                            <div className="flex items-center justify-between gap-3">
                                                <label className="flex items-center gap-3 text-sm font-bold text-gray-800">
                                                    <input type="checkbox" checked={entry.enabled !== false} onChange={(e) => setBellSchedule((current) => current.map((item) => item === entry ? { ...item, enabled: e.target.checked } : item))} className="h-4 w-4 rounded border-gray-300 text-amber-500 focus:ring-amber-400" />
                                                    <span>{entry.time}</span>
                                                    <span className="text-[10px] font-semibold uppercase tracking-wider text-gray-400">{entry.enabled === false ? "Disabled" : "Daily"}</span>
                                                </label>
                                                <button type="button" disabled={pushBusy} onClick={() => handleSaveBellSchedule(bellSchedule.filter((item) => item !== entry))} className="rounded-lg px-3 py-1.5 text-xs font-bold text-red-500 hover:bg-red-50">Remove</button>
                                            </div>
                                            <input type="text" maxLength={200} value={entry.message || ""} onChange={(e) => setBellSchedule((current) => current.map((item) => item === entry ? { ...item, message: e.target.value } : item))} placeholder="Message to show on screen (optional)" aria-label={`Message for ${entry.time} bell`} className="mt-3 w-full rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold text-gray-800 outline-none focus:border-amber-400" />
                                            {(() => {
                                                const latestDelivery = bellDeliveryLog.filter((record) => record.time === entry.time).sort((a, b) => String(b.date || "").localeCompare(String(a.date || "")))[0];
                                                return latestDelivery ? (
                                                    <div className="mt-2 rounded-lg bg-emerald-50 px-3 py-2 text-[11px] text-emerald-800">
                                                        <span className="font-black">Push accepted for {latestDelivery.delivered_teacher_count || 0} of {latestDelivery.total_teacher_count || 0} subscribed teachers</span>
                                                        <span className="ml-1 text-emerald-700">({latestDelivery.date})</span>
                                                        <p className="mt-1 text-[10px] text-emerald-700">{(latestDelivery.delivered_teacher_names || []).join(", ") || "No subscribed teachers received the push."}</p>
                                                        <p className="mt-1 text-[9px] text-emerald-700/80">This counts push sends accepted for teachers’ devices. Android does not report whether notification sound was audible.</p>
                                                    </div>
                                                ) : <p className="mt-2 text-[10px] text-gray-400">No delivery record yet. The count updates after this bell’s scheduled push.</p>;
                                            })()}
                                        </div>
                                    ))}
                                </div>
                            </div>

                            {/* Send Test Push Section */}
                            <div className="mt-6 pt-4 border-t border-gray-100">
                                <h3 className="text-xs font-black uppercase text-gray-700 tracking-wider mb-2">Send Test Push Broadcast</h3>
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-3">
                                    <input
                                        type="text"
                                        value={pushTestTitle}
                                        onChange={(e) => setPushTestTitle(e.target.value)}
                                        placeholder="Notification Title"
                                        className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2 text-xs font-medium outline-none focus:border-purple-500"
                                    />
                                    <input
                                        type="text"
                                        value={pushTestMessage}
                                        onChange={(e) => setPushTestMessage(e.target.value)}
                                        placeholder="Notification Message"
                                        className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2 text-xs font-medium outline-none focus:border-purple-500"
                                    />
                                </div>
                                <button
                                    type="button"
                                    onClick={handleSendTestPush}
                                    disabled={!pushEnabled || pushTestBusy || pushSubCount === 0}
                                    className="px-4 py-2.5 rounded-xl bg-slate-900 hover:bg-black text-white text-xs font-bold transition-all flex items-center gap-2 active:scale-95 disabled:opacity-50"
                                >
                                    <span>🚀</span> {pushTestBusy ? "Sending Test Push..." : "Send Test Push Notification Now"}
                                </button>
                            </div>
                        </div>
                    </div>
                )}

                {/* System Tab */}
                {activeTab === "system" && (
                    <div className="grid gap-5 xl:grid-cols-2">
                        {/* Namaz Monitor */}
                        <div className="rounded-3xl border border-gray-100 bg-white p-6">
                            <div className="flex items-center justify-between mb-5">
                                <h2 className="text-lg font-black text-gray-900">Namaz API</h2>
                                <button onClick={async () => { const m = await getNamazApiMonitor(); setNamazApiMonitor(m || null); }}
                                    className="rounded-xl bg-gray-900 px-4 py-2 text-xs font-bold text-white hover:bg-black transition-all">Refresh</button>
                            </div>
                            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                                <div className="rounded-xl bg-emerald-50/50 border border-emerald-100 p-4">
                                    <p className="text-[10px] font-bold text-gray-400 uppercase">Status</p>
                                    <p className="mt-1 text-lg font-black text-emerald-700">{namazApiMonitor?.apiStatus || "—"}</p>
                                </div>
                                <div className="rounded-xl bg-blue-50/50 border border-blue-100 p-4">
                                    <p className="text-[10px] font-bold text-gray-400 uppercase">Sessions</p>
                                    <p className="mt-1 text-lg font-black text-blue-700">{namazApiMonitor?.sessionsReceivedToday ?? 0}</p>
                                </div>
                                <div className="rounded-xl bg-purple-50/50 border border-purple-100 p-4">
                                    <p className="text-[10px] font-bold text-gray-400 uppercase">Last Sync</p>
                                    <p className="mt-1 text-xs font-bold text-purple-700 break-words">{namazApiMonitor?.lastSyncTime || "—"}</p>
                                </div>
                                <div className="rounded-xl bg-amber-50/50 border border-amber-100 p-4">
                                    <p className="text-[10px] font-bold text-gray-400 uppercase">Last Session</p>
                                    <p className="mt-1 text-xs font-bold text-amber-700 break-words">
                                        {namazApiMonitor?.lastSessionReceived ? `${namazApiMonitor.lastSessionReceived.sessionName} ${namazApiMonitor.lastSessionReceived.className}` : "—"}
                                    </p>
                                </div>
                            </div>
                            <div className="mt-5 rounded-2xl border border-gray-100 overflow-hidden">
                                <table className="w-full text-left">
                                    <thead className="bg-gray-50/80">
                                        <tr>
                                            {["Time", "Status", "Session", "Source", "Message"].map(h => (
                                                <th key={h} className="px-5 py-3 text-[10px] font-black text-gray-400 uppercase tracking-widest">{h}</th>
                                            ))}
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-gray-50">
                                        {(namazApiMonitor?.recentEvents || []).map((e, i) => (
                                            <tr key={`${e.createdAt}-${i}`}>
                                                <td className="px-5 py-3 text-xs text-gray-500">{e.createdAt}</td>
                                                <td className="px-5 py-3">
                                                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${e.status === "received" ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-600"}`}>{e.status}</span>
                                                </td>
                                                <td className="px-5 py-3 text-xs font-bold text-gray-700">{e.sessionId || "—"}</td>
                                                <td className="px-5 py-3 text-xs text-gray-500">{e.source || "—"}</td>
                                                <td className="px-5 py-3 text-xs text-gray-500">{e.message || "—"}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>

                        {/* Reset Data */}
                        <div className="rounded-3xl border border-gray-100 bg-white p-6">
                            <h2 className="text-lg font-black text-gray-900 mb-4">Reset Data</h2>
                            <div className="grid grid-cols-1 md:grid-cols-4 gap-4 items-end">
                                <div>
                                    <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Category</label>
                                    <select value={resetConfig.category} onChange={(e) => setResetConfig(p => ({ ...p, category: e.target.value }))}
                                        className="w-full rounded-xl border border-gray-100 bg-gray-50 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20">
                                        <option value="all">All</option>
                                        <option value="namaz">Namaz</option>
                                        <option value="program">Events</option>
                                    </select>
                                </div>
                                <div>
                                    <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Class</label>
                                    <select value={resetConfig.className} onChange={(e) => setResetConfig(p => ({ ...p, className: e.target.value }))}
                                        className="w-full rounded-xl border border-gray-100 bg-gray-50 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20">
                                        <option value="all">All</option>
                                        {["HS1", "HSU1", "HS2", "HSU2", "BS1", "BS2", "BS3", "BS4", "BS5"].map(c => <option key={c} value={c}>{c}</option>)}
                                    </select>
                                </div>
                                <div>
                                    <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">Date</label>
                                    <select value={resetConfig.dateMode} onChange={(e) => setResetConfig(p => ({ ...p, dateMode: e.target.value, date: e.target.value === "all" ? "all" : getIstDateString() }))}
                                        className="w-full rounded-xl border border-gray-100 bg-gray-50 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20">
                                        <option value="all">All Time</option>
                                        <option value="single">Specific</option>
                                    </select>
                                </div>
                                <button onClick={handleResetData} disabled={resettingData}
                                    className="rounded-xl bg-red-600 px-5 py-3 text-sm font-bold uppercase text-white hover:bg-red-700 disabled:opacity-50 transition-all">
                                    {resettingData ? "..." : "Reset"}
                                </button>
                            </div>
                        </div>

                        {/* Substitute Coordinators */}
                        <div className="rounded-3xl border border-gray-100 bg-white p-6">
                            <h2 className="text-lg font-black text-gray-900 mb-2">Substitute Coordinators</h2>
                            <p className="text-xs text-gray-400 mb-4 uppercase font-bold">Select teachers who are authorized to assign substitute periods</p>
                            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3 max-h-60 overflow-y-auto p-1 border border-gray-100 rounded-2xl bg-gray-50/30">
                                {teachers.map(t => (
                                    <label key={t.id} className="flex items-center gap-3 cursor-pointer p-3 rounded-xl border border-gray-100 bg-white hover:bg-gray-50 transition-all">
                                        <input type="checkbox" checked={subCoordinators.includes(String(t.id)) || subCoordinators.includes(t.username)}
                                            onChange={() => handleToggleCoordinator(t.id)}
                                            className="h-5 w-5 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]" />
                                        <div className="min-w-0">
                                            <p className="text-sm font-bold text-gray-800 truncate">{t.name}</p>
                                            <p className="text-[10px] font-bold text-gray-400 uppercase">@{t.username}</p>
                                        </div>
                                    </label>
                                ))}
                            </div>
                        </div>

                        {/* Timetable Editors */}
                        <div className="rounded-3xl border border-gray-100 bg-white p-6">
                            <h2 className="text-lg font-black text-gray-900 mb-2">Timetable Editors</h2>
                            <p className="text-xs text-gray-400 mb-4 uppercase font-bold">Select teachers who can edit the timetable from their dashboard</p>
                            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3 max-h-60 overflow-y-auto p-1 border border-gray-100 rounded-2xl bg-gray-50/30">
                                {teachers.map(t => (
                                    <label key={t.id} className="flex items-center gap-3 cursor-pointer p-3 rounded-xl border border-gray-100 bg-white hover:bg-gray-50 transition-all">
                                        <input type="checkbox" checked={timetableEditors.includes(String(t.id)) || timetableEditors.includes(t.username)}
                                            onChange={() => handleToggleTimetableEditor(t.id)}
                                            className="h-5 w-5 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]" />
                                        <div className="min-w-0">
                                            <p className="text-sm font-bold text-gray-800 truncate">{t.name}</p>
                                            <p className="text-[10px] font-bold text-gray-400 uppercase">@{t.username}</p>
                                        </div>
                                    </label>
                                ))}
                            </div>
                        </div>

                        {/* Session & Device Security */}
                        <div className="rounded-3xl border border-gray-100 bg-white p-6">
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                                <div className="space-y-1">
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl">📱</span>
                                        <h2 className="text-lg font-black text-gray-900">Auto-Logout Previous Device on Login</h2>
                                    </div>
                                    <p className="text-xs text-gray-500 max-w-xl">
                                        {singleSessionEnabled 
                                            ? "When a user logs in on a new device, their previous session on any other device is automatically logged out."
                                            : "Multi-device login is allowed. Users can remain logged in on multiple devices concurrently."}
                                    </p>
                                </div>
                                <label className="inline-flex items-center gap-3 cursor-pointer select-none self-start sm:self-center">
                                    <input
                                        type="checkbox"
                                        checked={singleSessionEnabled}
                                        disabled={singleSessionBusy}
                                        onChange={(e) => handleToggleSingleSession(e.target.checked)}
                                        className="h-5 w-5 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]"
                                    />
                                    <span className={`text-xs font-bold uppercase tracking-wider px-3 py-1.5 rounded-full ${singleSessionEnabled ? 'bg-emerald-50 text-emerald-700 border border-emerald-100' : 'bg-amber-50 text-amber-700 border border-amber-100'}`}>
                                        {singleSessionEnabled ? "Auto-Logout Enabled" : "Multi-Device Allowed"}
                                    </span>
                                </label>
                            </div>
                        </div>

                        {/* Staff Attendance Mode Setting */}
                        <div className="rounded-3xl border border-indigo-100 bg-white p-6 shadow-sm">
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                                <div className="space-y-1">
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl">📷</span>
                                        <h2 className="text-lg font-black text-indigo-950">Staff Attendance Scanning Mode</h2>
                                    </div>
                                    <p className="text-xs text-gray-500 max-w-xl">
                                        Staff attendance is configured to <b>Single Scan Per Day</b>. Staff members scanning the QR code once at any time during the day are recorded as <b>PRESENT</b>.
                                    </p>
                                </div>
                                <div className="flex items-center gap-3 self-start sm:self-center">
                                    <span className="px-3.5 py-2 rounded-xl bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-black uppercase tracking-wider">
                                        Once Per Day (Active)
                                    </span>
                                </div>
                            </div>
                        </div>

                        {/* Campus Geofence Location Settings */}
                        <div className="rounded-3xl border border-teal-100 bg-white p-6 shadow-sm">
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-2">
                                <div className="space-y-1">
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl">📍</span>
                                        <h2 className="text-lg font-black text-gray-900">Campus Geofence Location Check</h2>
                                    </div>
                                    <p className="text-xs text-gray-500 max-w-xl">
                                        Enforce device location verification during QR code scanning so staff attendance can only be marked when teachers are physically on campus.
                                    </p>
                                </div>
                                <label className="inline-flex items-center gap-3 cursor-pointer select-none self-start sm:self-center">
                                    <input
                                        type="checkbox"
                                        checked={geofenceEnabled}
                                        disabled={geofenceBusy}
                                        onChange={(e) => {
                                            const val = e.target.checked;
                                            setGeofenceEnabled(val);
                                            handleSaveGeofence(val);
                                        }}
                                        className="h-5 w-5 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]"
                                    />
                                    <span className={`text-xs font-bold uppercase tracking-wider px-3.5 py-1.5 rounded-full border transition-all ${geofenceEnabled ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-gray-50 text-gray-500 border-gray-200'}`}>
                                        {geofenceEnabled ? "Geofence Active" : "Geofence Disabled"}
                                    </span>
                                </label>
                            </div>

                            {geofenceEnabled && (
                                <div className="mt-4 pt-4 border-t border-gray-100 grid grid-cols-1 md:grid-cols-3 gap-4 animate-in fade-in duration-200">
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1">Campus Latitude</label>
                                        <input
                                            type="number"
                                            step="any"
                                            value={geofenceLat}
                                            onChange={(e) => setGeofenceLat(e.target.value)}
                                            placeholder="e.g. 11.123456"
                                            className="w-full rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-[#0d9488]"
                                        />
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1">Campus Longitude</label>
                                        <input
                                            type="number"
                                            step="any"
                                            value={geofenceLng}
                                            onChange={(e) => setGeofenceLng(e.target.value)}
                                            placeholder="e.g. 75.123456"
                                            className="w-full rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-[#0d9488]"
                                        />
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1">Max Radius (Meters)</label>
                                        <input
                                            type="number"
                                            value={geofenceRadius}
                                            onChange={(e) => setGeofenceRadius(e.target.value)}
                                            placeholder="100"
                                            className="w-full rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-[#0d9488]"
                                        />
                                    </div>

                                    <div className="md:col-span-3 flex flex-wrap items-center justify-between gap-3 pt-2">
                                        <button
                                            type="button"
                                            onClick={handleFetchAdminLocation}
                                            disabled={gettingLocation}
                                            className="px-4 py-2.5 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold transition-all flex items-center gap-2 active:scale-95 disabled:opacity-50"
                                        >
                                            <span>🎯</span> {gettingLocation ? "Detecting location..." : "Set to My Current Location"}
                                        </button>

                                        <button
                                            type="button"
                                            onClick={() => handleSaveGeofence()}
                                            disabled={geofenceBusy}
                                            className="px-5 py-2.5 rounded-xl bg-[#0d9488] hover:bg-[#0a7a70] text-white text-xs font-black uppercase tracking-wider transition-all shadow-md active:scale-95 disabled:opacity-50"
                                        >
                                            {geofenceBusy ? "Saving..." : "Save Geofence Settings"}
                                        </button>
                                    </div>
                                </div>
                            )}
                        </div>

                        {/* Study Leave Feature Control */}
                        <div className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-2">
                                <div className="space-y-1">
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl">📚</span>
                                        <h2 className="text-lg font-black text-gray-900">Study Leave Attendance</h2>
                                    </div>
                                    <p className="text-xs text-gray-500 max-w-xl">
                                        Shows the <b>STUDY LEAVE</b> card on every dashboard so teachers can mark session-based attendance
                                        (Before Breakfast, After Breakfast, Afternoon, First Dars). Each session records its power number of attendance per student.
                                    </p>
                                </div>
                                <label className="inline-flex items-center gap-3 cursor-pointer select-none self-start sm:self-center">
                                    <input
                                        type="checkbox"
                                        checked={studyLeaveEnabled}
                                        disabled={studyLeaveBusy}
                                        onChange={(e) => handleToggleStudyLeave(e.target.checked)}
                                        className="h-5 w-5 rounded border-gray-300 text-slate-700 focus:ring-slate-600"
                                    />
                                    <span className={`text-xs font-bold uppercase tracking-wider px-3.5 py-1.5 rounded-full border transition-all ${studyLeaveEnabled ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-rose-50 text-rose-700 border-rose-200'}`}>
                                        {studyLeaveBusy ? "Saving..." : studyLeaveEnabled ? "Visible To All" : "Hidden From All"}
                                    </span>
                                </label>
                            </div>

                            <div className="mt-4 pt-4 border-t border-gray-100">
                                <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-2">
                                    Session Power — attendance records per student per marking
                                </label>
                                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                                    {STUDY_SESSION_FIELDS.map(({ key, label }) => (
                                        <div key={key}>
                                            <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1">{label}</label>
                                            <input
                                                type="number"
                                                min="1"
                                                max="50"
                                                value={studyLeavePowers[key] ?? 1}
                                                onChange={(e) => setStudyLeavePowers(prev => ({ ...prev, [key]: e.target.value }))}
                                                disabled={studyLeaveBusy}
                                                className="w-full rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-slate-600 disabled:opacity-50"
                                            />
                                        </div>
                                    ))}
                                </div>
                                <div className="flex flex-wrap items-center justify-between gap-3 pt-3">
                                    <p className="text-[11px] text-gray-400">
                                        Example: power <b>3</b> on Before Breakfast writes 3 attendance records for every student in one flow.
                                    </p>
                                    <button
                                        type="button"
                                        onClick={handleSaveStudyLeavePowers}
                                        disabled={studyLeaveBusy}
                                        className="px-5 py-2.5 rounded-xl bg-slate-700 hover:bg-slate-800 text-white text-xs font-black uppercase tracking-wider transition-all shadow-md active:scale-95 disabled:opacity-50"
                                    >
                                        {studyLeaveBusy ? "Saving..." : "Save Session Powers"}
                                    </button>
                                </div>
                            </div>

                            {/* Platforms (floors) — drive the wizard's "Select Platform" step */}
                            <div className="mt-4 pt-4 border-t border-gray-100 space-y-3">
                                <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest">
                                    Platforms — filters the class list in the study leave wizard
                                </label>
                                <div className="flex gap-2">
                                    <input
                                        type="text"
                                        value={platformNameInput}
                                        onChange={(e) => setPlatformNameInput(e.target.value)}
                                        onKeyDown={(e) => { if (e.key === "Enter") handleAddPlatform(); }}
                                        placeholder="e.g. First Floor"
                                        disabled={platformBusy}
                                        className="flex-1 rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-slate-600 disabled:opacity-50"
                                    />
                                    <button
                                        type="button"
                                        onClick={handleAddPlatform}
                                        disabled={platformBusy || !platformNameInput.trim()}
                                        className="px-5 py-2.5 rounded-xl bg-slate-700 hover:bg-slate-800 text-white text-xs font-black uppercase tracking-wider transition-all shadow-md active:scale-95 disabled:opacity-50"
                                    >
                                        {platformBusy ? "Saving..." : "Add"}
                                    </button>
                                </div>

                                {platforms.length === 0 ? (
                                    <p className="text-[11px] text-gray-400">
                                        No platforms yet. Once you add one, teachers get a <b>Select Platform</b> step that narrows the class list.
                                    </p>
                                ) : (
                                    <div className="space-y-2">
                                        {platforms.map((p) => (
                                            <div key={p.id} className="rounded-xl border border-gray-200 bg-white px-3.5 py-3 flex items-center justify-between gap-3">
                                                <div className="min-w-0">
                                                    <p className="text-sm font-black text-gray-900 truncate">{p.name}</p>
                                                    <p className="text-[10px] font-bold text-gray-400 truncate">
                                                        {p.classes.length
                                                            ? `${p.classes.length} class${p.classes.length > 1 ? "es" : ""}: ${p.classes.join(", ")}`
                                                            : "No classes assigned yet"}
                                                    </p>
                                                </div>
                                                <div className="flex items-center gap-1.5 shrink-0">
                                                    <button
                                                        type="button"
                                                        onClick={() => setPlatformModalId(p.id)}
                                                        disabled={platformBusy}
                                                        className="px-3 py-2 rounded-lg text-[10px] font-black uppercase tracking-wider bg-slate-50 text-slate-700 border border-slate-200 active:scale-95 disabled:opacity-50"
                                                    >
                                                        Classes
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={() => handleRemovePlatform(p)}
                                                        disabled={platformBusy}
                                                        className="px-3 py-2 rounded-lg text-[10px] font-black uppercase tracking-wider bg-red-50 text-red-500 border border-red-100 active:scale-95 disabled:opacity-50"
                                                    >
                                                        Remove
                                                    </button>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                )}
                            </div>
                        </div>

                        {/* Platform class picker */}
                        {platformModalId && (() => {
                            const platform = platforms.find((x) => x.id === platformModalId);
                            if (!platform) return null;
                            return (
                                <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-gray-950/40 backdrop-blur-sm">
                                    <div className="absolute inset-0" onClick={() => setPlatformModalId(null)} />
                                    <div className="relative bg-white rounded-[2rem] w-full max-w-md max-h-[85vh] flex flex-col p-6 shadow-2xl overflow-hidden border border-gray-100">
                                        <div className="flex items-center justify-between border-b border-gray-50 pb-3 mb-4">
                                            <div>
                                                <h4 className="text-sm font-black text-gray-900 uppercase tracking-wider">Classes in {platform.name}</h4>
                                                <p className="text-[10px] text-gray-400 font-bold uppercase tracking-wider mt-0.5">A class sits on one platform only</p>
                                            </div>
                                            <button onClick={() => setPlatformModalId(null)} className="text-gray-400 hover:text-gray-600 transition-colors text-xs font-bold w-6 h-6 rounded-full bg-gray-50 flex items-center justify-center">✕</button>
                                        </div>
                                        <div className="flex-1 overflow-y-auto space-y-1 pr-1">
                                            {allClasses.length === 0 ? (
                                                <p className="py-8 text-center text-xs font-bold text-gray-400 uppercase">No classes found.</p>
                                            ) : (
                                                allClasses.map((cls) => {
                                                    const isChecked = platform.classes.includes(cls);
                                                    return (
                                                        <button
                                                            key={cls}
                                                            type="button"
                                                            onClick={() => handleTogglePlatformClass(platform.id, cls)}
                                                            className={`w-full flex items-center justify-between px-4 py-2.5 rounded-xl text-xs font-bold transition-all text-left ${isChecked ? "bg-slate-700 text-white" : "hover:bg-gray-50 text-gray-600"}`}
                                                        >
                                                            <span>{cls}</span>
                                                            <span className={isChecked ? "text-white font-extrabold" : "text-gray-300"}>{isChecked ? "✓" : "—"}</span>
                                                        </button>
                                                    );
                                                })
                                            )}
                                        </div>
                                        <div className="border-t border-gray-50 pt-4 mt-2">
                                            <button type="button" onClick={() => setPlatformModalId(null)} className="w-full py-3 bg-slate-700 hover:bg-slate-800 text-white text-xs font-black uppercase tracking-wider rounded-xl transition-all shadow-md shadow-slate-600/20">
                                                Done ({platform.classes.length} assigned)
                                            </button>
                                        </div>
                                    </div>
                                </div>
                            );
                        })()}

                        {/* Study Leave History */}
                        <div className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-4">
                                <div className="space-y-1">
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl">🕘</span>
                                        <h2 className="text-lg font-black text-gray-900">Study Leave History</h2>
                                    </div>
                                    <p className="text-xs text-gray-500 max-w-xl">
                                        Every study leave marking grouped by date, class and session — tap a row to see the student list.
                                    </p>
                                </div>
                                <button
                                    type="button"
                                    onClick={() => setHistoryFilters(prev => ({ ...prev }))}
                                    disabled={historyLoading}
                                    className="px-5 py-2.5 rounded-xl bg-slate-700 hover:bg-slate-800 text-white text-xs font-black uppercase tracking-wider transition-all shadow-md active:scale-95 disabled:opacity-50 self-start sm:self-center"
                                >
                                    {historyLoading ? "Loading..." : "Refresh"}
                                </button>
                            </div>

                            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 mb-4">
                                <input
                                    type="date"
                                    value={historyFilters.date}
                                    onChange={(e) => updateHistoryFilter({ date: e.target.value })}
                                    className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-slate-600"
                                />
                                <select
                                    value={historyFilters.session}
                                    onChange={(e) => updateHistoryFilter({ session: e.target.value })}
                                    className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-slate-600"
                                >
                                    <option value="">All sessions</option>
                                    {STUDY_SESSION_FIELDS.map((s) => (
                                        <option key={s.key} value={s.key}>{s.label}</option>
                                    ))}
                                </select>
                                <select
                                    value={historyFilters.class}
                                    onChange={(e) => updateHistoryFilter({ class: e.target.value })}
                                    className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2.5 text-sm font-semibold outline-none focus:border-slate-600"
                                >
                                    <option value="">All classes</option>
                                    {allClasses.map((cls) => (
                                        <option key={cls} value={cls}>{cls}</option>
                                    ))}
                                </select>
                            </div>

                            {historyLoading ? (
                                <p className="py-8 text-center text-[10px] font-black uppercase tracking-widest text-gray-400">Loading history...</p>
                            ) : studyHistory.length === 0 ? (
                                <p className="py-8 text-center text-[10px] font-black uppercase tracking-widest text-gray-400">No study leave records match.</p>
                            ) : (
                                <div className="space-y-2">
                                    {studyHistory.map((g) => {
                                        const rowKey = `${g.date}|${g.class}|${g.period}`;
                                        const isOpen = historyOpenKey === rowKey;
                                        return (
                                            <div key={rowKey} className="rounded-xl border border-gray-200 overflow-hidden">
                                                <button
                                                    type="button"
                                                    onClick={() => setHistoryOpenKey(isOpen ? "" : rowKey)}
                                                    className="w-full px-4 py-3 flex items-center justify-between gap-3 text-left hover:bg-gray-50 transition-colors"
                                                >
                                                    <div className="min-w-0">
                                                        <p className="text-sm font-black text-gray-900">{g.class} • {g.sessionLabel}</p>
                                                        <p className="text-[10px] font-bold text-gray-400 mt-0.5 truncate">
                                                            {formatHistoryDate(g.date)} • {g.studentCount} students • {g.records} records
                                                            {g.teachers?.length ? ` • ${g.teachers.join(", ")}` : ""}
                                                        </p>
                                                    </div>
                                                    <div className="flex items-center gap-1.5 shrink-0">
                                                        <span className="text-[9px] font-black uppercase tracking-widest text-green-600 bg-green-50 border border-green-100 px-2 py-0.5 rounded-full">P {g.counts?.present ?? 0}</span>
                                                        <span className="text-[9px] font-black uppercase tracking-widest text-red-500 bg-red-50 border border-red-100 px-2 py-0.5 rounded-full">A {g.counts?.absent ?? 0}</span>
                                                        <span className="text-[9px] font-black uppercase tracking-widest text-blue-600 bg-blue-50 border border-blue-100 px-2 py-0.5 rounded-full">SL {g.counts?.special_leave ?? 0}</span>
                                                        <span className={`text-gray-300 transition-transform ${isOpen ? "rotate-90" : ""}`}>›</span>
                                                    </div>
                                                </button>
                                                {isOpen && (
                                                    <div className="border-t border-gray-100 bg-gray-50/50 divide-y divide-gray-100">
                                                        {(g.students || []).map((s) => {
                                                            const cfg = HISTORY_STATUS[s.status] || HISTORY_STATUS.present;
                                                            return (
                                                                <div key={s.studentId} className="px-4 py-2 flex items-center justify-between gap-3">
                                                                    <div className="flex items-center gap-2 min-w-0">
                                                                        <span className="text-[10px] font-black text-gray-400 w-6 shrink-0">{s.rollNo}</span>
                                                                        <span className="text-xs font-bold text-gray-700 truncate">{s.name || `Student #${s.studentId}`}</span>
                                                                    </div>
                                                                    <span className={`text-[9px] font-black uppercase tracking-widest px-2 py-0.5 rounded-full border shrink-0 ${cfg.cls}`}>{cfg.label}</span>
                                                                </div>
                                                            );
                                                        })}
                                                        {(g.students || []).length === 0 && (
                                                            <p className="px-4 py-3 text-xs font-bold text-gray-400">No student details available.</p>
                                                        )}
                                                    </div>
                                                )}
                                            </div>
                                        );
                                    })}
                                </div>
                            )}

                            {historyMeta.truncated && (
                                <p className="text-[10px] font-bold text-gray-400 mt-3">
                                    Showing the 200 most recent groups ({historyMeta.total} total) — narrow it with the filters above.
                                </p>
                            )}
                        </div>

                        {/* Web Push Notifications & Attendance Reminder Control */}
                        <div className="rounded-3xl border border-purple-100 bg-white p-6 shadow-sm">
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-4">
                                <div className="space-y-1">
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl">🔔</span>
                                        <h2 className="text-lg font-black text-gray-900">Web Push Notifications & Attendance Reminders</h2>
                                    </div>
                                    <p className="text-xs text-gray-500 max-w-xl">
                                        Configure browser push notifications and daily automated <b>"DONT SCANNED YET"</b> attendance reminders sent to teachers who haven't marked attendance.
                                    </p>
                                </div>
                                <label className="inline-flex items-center gap-3 cursor-pointer select-none self-start sm:self-center">
                                    <input
                                        type="checkbox"
                                        checked={pushEnabled}
                                        disabled={pushBusy}
                                        onChange={(e) => {
                                            const val = e.target.checked;
                                            setPushEnabled(val);
                                            handleSavePushSetting(val, pushReminderTime);
                                        }}
                                        className="h-5 w-5 rounded border-gray-300 text-purple-600 focus:ring-purple-500"
                                    />
                                    <span className={`text-xs font-bold uppercase tracking-wider px-3.5 py-1.5 rounded-full border transition-all ${pushEnabled ? 'bg-purple-50 text-purple-700 border-purple-200' : 'bg-gray-50 text-gray-500 border-gray-200'}`}>
                                        {pushEnabled ? "Push Enabled" : "Push Disabled"}
                                    </span>
                                </label>
                            </div>

                            <div className="pt-4 border-t border-gray-100 grid grid-cols-1 md:grid-cols-2 gap-4">
                                <div>
                                    <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">
                                        Daily Reminder Time (08:00 AM Default)
                                    </label>
                                    <div className="flex gap-2">
                                        <input
                                            type="time"
                                            value={pushReminderTime}
                                            onChange={(e) => setPushReminderTime(e.target.value)}
                                            disabled={!pushEnabled || pushBusy}
                                            className="flex-1 rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2 text-sm font-semibold outline-none focus:border-purple-500 disabled:opacity-50"
                                        />
                                        <button
                                            type="button"
                                            onClick={() => handleSavePushSetting(pushEnabled, pushReminderTime)}
                                            disabled={!pushEnabled || pushBusy}
                                            className="px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-bold transition-all disabled:opacity-50"
                                        >
                                            {pushBusy ? "Saving..." : "Save Time"}
                                        </button>
                                    </div>
                                    <p className="mt-1 text-[11px] text-gray-400">
                                        Sends automated reminder to teachers who haven't scanned QR code by this time today.
                                    </p>
                                </div>

                                <div>
                                    <label className="block text-[10px] font-bold text-gray-400 uppercase tracking-widest mb-1.5">
                                        Active Devices Subscribed
                                    </label>
                                    <div className="rounded-xl bg-purple-50/50 border border-purple-100 p-3 flex items-center justify-between">
                                        <div>
                                            <span className="text-xl font-black text-purple-700">{pushSubCount}</span>
                                            <span className="text-xs text-purple-600 font-medium ml-2">Registered PWA / Web devices</span>
                                        </div>
                                        <span className="text-xs font-bold text-purple-600 bg-purple-100 px-2.5 py-1 rounded-lg">Active</span>
                                    </div>
                                </div>
                            </div>

                            {/* Send Test Push Section */}
                            <div className="mt-6 pt-4 border-t border-gray-100">
                                <h3 className="text-xs font-black uppercase text-gray-700 tracking-wider mb-2">Test Push Broadcast</h3>
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-3">
                                    <input
                                        type="text"
                                        value={pushTestTitle}
                                        onChange={(e) => setPushTestTitle(e.target.value)}
                                        placeholder="Notification Title"
                                        className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2 text-xs font-medium outline-none focus:border-purple-500"
                                    />
                                    <input
                                        type="text"
                                        value={pushTestMessage}
                                        onChange={(e) => setPushTestMessage(e.target.value)}
                                        placeholder="Notification Message"
                                        className="rounded-xl border border-gray-200 bg-gray-50 px-3.5 py-2 text-xs font-medium outline-none focus:border-purple-500"
                                    />
                                </div>
                                <button
                                    type="button"
                                    onClick={handleSendTestPush}
                                    disabled={!pushEnabled || pushTestBusy || pushSubCount === 0}
                                    className="px-4 py-2.5 rounded-xl bg-slate-900 hover:bg-black text-white text-xs font-bold transition-all flex items-center gap-2 active:scale-95 disabled:opacity-50"
                                >
                                    <span>🚀</span> {pushTestBusy ? "Sending Test Push..." : "Send Test Push Notification Now"}
                                </button>
                            </div>
                        </div>

                        {/* Password + DB */}
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                            <div className="rounded-3xl border border-gray-100 bg-white p-6">
                                <h2 className="text-lg font-black text-gray-900 mb-4">Change Password</h2>
                                <form onSubmit={handlePasswordChange} className="space-y-3">
                                    <input type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} placeholder="New password"
                                        className="w-full rounded-xl border border-gray-100 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20" />
                                    <input type="password" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} placeholder="Confirm password"
                                        className="w-full rounded-xl border border-gray-100 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20" />
                                    <button type="submit" disabled={updatingPassword}
                                        className="w-full rounded-xl bg-[#0d9488] py-3 text-sm font-bold uppercase text-white hover:bg-[#0a7a70] disabled:opacity-50 transition-all">
                                        {updatingPassword ? "Updating..." : "Update Password"}
                                    </button>
                                </form>
                            </div>
                            <div className="rounded-3xl border border-gray-100 bg-white p-6">
                                <h2 className="text-lg font-black text-gray-900 mb-4">Database</h2>
                                <div className="space-y-3">
                                    <button onClick={handleDownload} className="w-full rounded-xl border border-gray-200 bg-gray-50 px-5 py-3 text-sm font-bold text-gray-700 hover:bg-gray-100 transition-all">
                                        ⬇ Download DB
                                    </button>
                                    <label className={`block w-full rounded-xl px-5 py-3 text-center text-sm font-bold cursor-pointer transition-all ${uploading ? "bg-gray-200 text-gray-500" : "bg-[#0d9488] text-white hover:bg-[#0a7a70]"}`}>
                                        {uploading ? "Uploading..." : "⬆ Upload DB"}
                                        <input type="file" className="hidden" accept=".db" onChange={handleUpload} disabled={uploading} />
                                    </label>
                                    <p className="text-[10px] text-gray-400 text-center">{systemInfo?.dbPath}</p>
                                </div>
                            </div>
                        </div>
                    </div>
                )}

                {/* Teacher Modal */}
                {teacherModalOpen && (
                    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm" onClick={(e) => { if (e.target === e.currentTarget) setTeacherModalOpen(false); }}>
                        <div className="w-full max-w-md rounded-3xl border border-gray-100 bg-white p-6 shadow-2xl">
                            <h3 className="text-lg font-black text-gray-900">{teacherForm.id ? "Edit Teacher" : "Add Teacher"}</h3>
                            <form onSubmit={submitTeacherForm} className="mt-5 space-y-3">
                                <input type="text" value={teacherForm.name} onChange={(e) => setTeacherForm(p => ({ ...p, name: e.target.value }))} placeholder="Name" required
                                    className="w-full rounded-xl border border-gray-100 bg-gray-50 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20" />
                                <input type="text" value={teacherForm.username} onChange={(e) => setTeacherForm(p => ({ ...p, username: e.target.value }))} placeholder="Username" required
                                    className="w-full rounded-xl border border-gray-100 bg-gray-50 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20" />
                                <input type="password" value={teacherForm.password} onChange={(e) => setTeacherForm(p => ({ ...p, password: e.target.value }))}
                                    placeholder={teacherForm.id ? "Leave blank to keep" : "Default password"}
                                    className="w-full rounded-xl border border-gray-100 bg-gray-50 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-[#0d9488]/20" />
                                <label className="flex items-center gap-2.5 px-1 py-1 cursor-pointer select-none border-t border-gray-100 pt-3 mt-1">
                                    <input
                                        type="checkbox"
                                        checked={teacherForm.is_teacher === 1 || teacherForm.is_teacher === true}
                                        onChange={(e) => setTeacherForm(p => ({ ...p, is_teacher: e.target.checked ? 1 : 0 }))}
                                        className="h-4 w-4 rounded border-gray-300 text-[#0d9488] focus:ring-[#0d9488]"
                                    />
                                    <div className="flex flex-col">
                                        <span className="text-sm font-semibold text-gray-800">Show in Teachers List (Teacher Access)</span>
                                        <span className="text-[10px] text-gray-400">When checked, this user appears in teacher lists and dropdowns across the app.</span>
                                    </div>
                                </label>
                                <div className="flex gap-2 pt-2">
                                    <button type="button" onClick={() => setTeacherModalOpen(false)}
                                        className="flex-1 rounded-xl border border-gray-200 py-3 text-sm font-bold text-gray-600 hover:bg-gray-50 transition-all">Cancel</button>
                                    <button type="submit" disabled={teachersBusy}
                                        className="flex-1 rounded-xl bg-[#0d9488] py-3 text-sm font-bold text-white hover:bg-[#0a7a70] disabled:opacity-50 transition-all">
                                        {teachersBusy ? "..." : (teacherForm.id ? "Save" : "Create")}
                                    </button>
                                </div>
                            </form>
                        </div>
                    </div>
                )}

                {/* Viewers Modal */}
                {viewersModal.open && (
                    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm" onClick={(e) => { if (e.target === e.currentTarget) setViewersModal(p => ({ ...p, open: false })); }}>
                        <div className="w-full max-w-md rounded-3xl border border-gray-100 bg-white p-6 shadow-2xl">
                            <div className="flex items-center justify-between">
                                <h3 className="text-lg font-black text-gray-900 truncate">{viewersModal.heading}</h3>
                                <button onClick={() => setViewersModal(p => ({ ...p, open: false }))} className="text-gray-400 hover:text-gray-600">✕</button>
                            </div>
                            <div className="mt-5 max-h-[350px] overflow-y-auto space-y-2">
                                {viewersModal.loading ? (
                                    <ContentSkeleton rows={3} />
                                ) : (
                                    viewersModal.list.map(v => (
                                        <div key={v.id} className="flex items-center justify-between rounded-xl bg-gray-50 border border-gray-100 p-4">
                                            <div>
                                                <p className="text-sm font-bold text-gray-800">{v.name}</p>
                                                <p className="text-[10px] font-bold text-[#0d9488]">@{v.username}</p>
                                            </div>
                                            <p className="text-xs text-gray-500">{v.dismissedAt}</p>
                                        </div>
                                    ))
                                )}
                                {!viewersModal.loading && viewersModal.list.length === 0 && (
                                    <p className="py-12 text-center text-xs font-bold text-gray-400 uppercase">No viewers yet</p>
                                )}
                            </div>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
}
