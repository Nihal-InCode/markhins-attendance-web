# attendance.py
import sqlite3
from datetime import datetime as dt
import datetime
import sys, json, os, re, shutil, math
import io
import html

def calculate_haversine_distance_meters(lat1, lon1, lat2, lon2):
    """Calculates distance between two geographical points in meters using Haversine formula."""
    try:
        R = 6371000.0  # Earth radius in meters
        dlat = math.radians(float(lat2) - float(lat1))
        dlon = math.radians(float(lon2) - float(lon1))
        a = (math.sin(dlat / 2.0) ** 2 +
             math.cos(math.radians(float(lat1))) * math.cos(math.radians(float(lat2))) *
             math.sin(dlon / 2.0) ** 2)
        c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
        return R * c
    except Exception:
        return 999999.0

def get_ist_now():
    """Returns the current datetime in IST (UTC + 5:30) regardless of server timezone."""
    # Use UTC then add 5:30 for India
    return dt.utcnow() + datetime.timedelta(hours=5, minutes=30)

def get_remaining_days_excluding_friday():
    """Returns the count of days left in the current month, excluding Fridays."""
    now_ist = get_ist_now()
    if now_ist.month == 12:
        next_month = now_ist.replace(year=now_ist.year + 1, month=1, day=1)
    else:
        next_month = now_ist.replace(month=now_ist.month + 1, day=1)
    last_day = next_month - datetime.timedelta(days=1)
    
    remaining_days = 0
    curr = now_ist.date()
    end = last_day.date()
    while curr <= end:
        if curr.weekday() != 4:  # Friday is 4
            remaining_days += 1
        curr += datetime.timedelta(days=1)
    return remaining_days


def escape_html(text):
    if not isinstance(text, str):
        return str(text)
    return html.escape(text, quote=True)


def _guest_portal_enabled(c):
    """Admin kill-switch for the student Guest Portal ('1' = open, '0' = shut down)."""
    try:
        c.execute("SELECT value FROM system_settings WHERE key='guest_portal_enabled'")
        row = c.fetchone()
    except sqlite3.Error:
        return True
    return (str(row[0]) if row else "1") != "0"


# ─────────────────────────────────────────────────────────────────────
# STUDY LEAVE
# Study leave attendance lives in period_attendance under synthetic period
# labels (SL1..SL4). Each session has a "power": the number of attendance
# records written per student for a single marking flow (Before Breakfast
# power=3 -> 3 rows per student), so totals across the app grow accordingly.
# ─────────────────────────────────────────────────────────────────────
STUDY_SESSIONS = [
    {"key": "pre_breakfast", "label": "Before Breakfast", "period": "SL1", "default_power": 3},
    {"key": "after_breakfast", "label": "After Breakfast", "period": "SL2", "default_power": 4},
    {"key": "afternoon", "label": "Afternoon", "period": "SL3", "default_power": 2},
    {"key": "first_dars", "label": "First Dars", "period": "SL4", "default_power": 2},
]
STUDY_SESSION_BY_KEY = {s["key"]: s for s in STUDY_SESSIONS}
STUDY_SESSION_BY_PERIOD = {s["period"]: s for s in STUDY_SESSIONS}
STUDY_LEAVE_SETTINGS_KEY = "study_leave_settings"
STUDY_PERIOD_PREFIX = "SL"
# Web console identities (non-teacher logins) whose markings are kept in the DB
# but hidden from the study leave history screens.
STUDY_LEAVE_ADMIN_MARKER_IDS = {"system-admin", "majlis-user"}
# period_attendance stores single-letter status codes; the app talks in names.
SL_STATUS_TO_NAME = {"P": "present", "A": "absent", "SL": "special_leave", "S": "sick", "L": "leave"}


def _is_study_leave_period(period):
    return str(period or "").upper().startswith(STUDY_PERIOD_PREFIX)


def _study_session_from_ref(ref):
    """Resolves a session from its key ('pre_breakfast'), period label
    ('SL1') or display label ('Before Breakfast'). Returns dict or None."""
    if ref is None:
        return None
    val = str(ref).strip()
    if not val:
        return None
    if val in STUDY_SESSION_BY_KEY:
        return STUDY_SESSION_BY_KEY[val]
    upper = val.upper()
    if upper in STUDY_SESSION_BY_PERIOD:
        return STUDY_SESSION_BY_PERIOD[upper]
    lowered = val.lower()
    for s in STUDY_SESSIONS:
        if s["label"].lower() == lowered:
            return s
    return None


def _default_study_leave_settings():
    return {
        "enabled": False,
        "powers": {s["key"]: s["default_power"] for s in STUDY_SESSIONS},
    }


def _load_study_leave_settings(c):
    """Reads study leave settings (enabled flag + per-session power)."""
    settings = _default_study_leave_settings()
    try:
        c.execute("SELECT value FROM system_settings WHERE key=?", (STUDY_LEAVE_SETTINGS_KEY,))
        row = c.fetchone()
        raw = row[0] if row else None
    except sqlite3.Error:
        return settings
    if raw:
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            if "enabled" in parsed:
                settings["enabled"] = parsed.get("enabled") is True or str(parsed.get("enabled")).lower() in ("1", "true")
            powers = parsed.get("powers")
            if isinstance(powers, dict):
                for s in STUDY_SESSIONS:
                    if s["key"] in powers:
                        try:
                            val = int(powers.get(s["key"]))
                        except (TypeError, ValueError):
                            val = s["default_power"]
                        settings["powers"][s["key"]] = min(max(val, 1), 50)
    return settings


# Platforms (floors) are an admin-managed grouping used by the study leave
# wizard to filter the class list: {"id", "name", "classes": [cls, ...]}.
STUDY_PLATFORMS_KEY = "study_leave_platforms"


def _normalize_study_leave_platforms(value):
    """Keeps only well-formed platforms: {id, name, classes:[str, ...]}."""
    if not isinstance(value, list):
        return []
    normalized = []
    seen_ids = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        classes = item.get("classes")
        if not isinstance(classes, list):
            classes = []
        cleaned_classes = []
        for cls in classes:
            cls = str(cls or "").strip()
            if cls and cls not in cleaned_classes:
                cleaned_classes.append(cls)
        pid = str(item.get("id") or "").strip() or os.urandom(4).hex()
        while pid in seen_ids:
            pid = os.urandom(4).hex()
        seen_ids.add(pid)
        normalized.append({"id": pid, "name": name, "classes": cleaned_classes})
    return normalized


def _load_study_leave_platforms(c):
    """Reads the admin-defined platform list ([] when never configured)."""
    try:
        c.execute("SELECT value FROM system_settings WHERE key=?", (STUDY_PLATFORMS_KEY,))
        row = c.fetchone()
        raw = row[0] if row else None
    except sqlite3.Error:
        return []
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return _normalize_study_leave_platforms(parsed)


# Shown on the custom 404 screen whenever someone tries the guest login while it is off.
GUEST_PORTAL_SHUTDOWN_MESSAGE = (
    "The Guest Portal is temporarily unavailable due to administrative restrictions. "
    "Access will be restored once the necessary administrative actions have been "
    "completed. Please check back later."
)


def get_teacher_image_url(teacher_id):
    """Return the public URL for a teacher photo if a matching file exists."""
    teacher_id = str(teacher_id or "").strip()
    if not teacher_id:
        return None

    app_root = os.path.dirname(os.path.abspath(__file__))
    db_dir = os.path.dirname(DB_NAME)
    teachers_dir = os.path.join(db_dir, "teachers")
    if not os.path.exists(teachers_dir):
        teachers_dir = os.path.join(app_root, "frontend", "public", "teachers")
        
    for extension in ("jpg", "jpeg", "png", "webp"):
        filename = f"{teacher_id}.{extension}"
        file_path = os.path.join(teachers_dir, filename)
        if os.path.exists(file_path):
            version = int(os.path.getmtime(file_path))
            return f"/api/proxy/teachers/{filename}?v={version}"

    return None

# === Force UTF-8 output to handle emojis on Windows ===
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# === Database Path Configuration ===
def resolve_db_path():
    configured = (os.environ.get("ATTENDANCE_DB_PATH") or "").strip()
    if configured and os.path.exists(configured):
        return configured

    file_dir_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "attendance.db")
    if os.path.exists(file_dir_db):
        return file_dir_db

    cwd_db = os.path.join(os.getcwd(), "attendance.db")
    if os.path.exists(cwd_db):
        return cwd_db

    return configured or file_dir_db


DB_NAME = resolve_db_path()

# Ensure the directory for the database exists
db_dir = os.path.dirname(DB_NAME)
if db_dir and not os.path.exists(db_dir):
    try:
        os.makedirs(db_dir, exist_ok=True)
    except Exception as e:
        print(f"Warning: Could not create database directory {db_dir}: {e}")

# Silence startup prints for cleaner Node.js bridge communication
if "--verbose" in sys.argv:
    print("==============================")
    print("Using DB file:", DB_NAME)
    print("DB exists:", os.path.exists(DB_NAME))
    print("Current working dir:", os.getcwd())

    if os.path.exists(DB_NAME):
        try:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='students'")
            if c.fetchone():
                c.execute("SELECT COUNT(*) FROM students")
                print("Total students in DB:", c.fetchone()[0])
            conn.close()
        except:
            pass
    print("==============================")



# ================================
# 🔧 Database Migration - Safe Schema Updates
# ================================
REGISTER_NUMBERS_BY_CLASS = {
    "BS5": {
        "1101": "B220065", "1102": "B220066", "1103": "B220067",
        "1104": "B220068", "1105": "B220069", "1106": "B220070",
        "1107": "B220071", "1108": "B220072", "1109": "B220073",
        "1110": "B220074", "1111": "B220474", "1112": "B220475",
        "1113": "B220476",
    },
    "BS4": {
        "1201": "B230533", "1202": "B230534", "1203": "B230535",
        "1204": "B230536", "1205": "B230537", "1206": "B230539",
        "1207": "B230540", "1208": "B230541", "1209": "B230542",
        "1210": "B230544", "1211": "B230545", "1212": "B230546",
        "1213": "B230547", "1214": "B230548", "1215": "B230549",
        "1216": "B230550", "1217": "B230551", "1218": "B230555",
    },
    "BS3": {
        "1301": "B240072", "1302": "B240073", "1303": "B240074",
        "1304": "B240075", "1305": "B240076", "1306": "B240077",
        "1307": "B240078", "1308": "B240079", "1309": "B240080",
        "1310": "B240081", "1311": "B240082", "1312": "B240442",
        "1313": "B240443", "1314": "B240444", "1315": "B240553",
        "1316": "B240554", "1317": "B240555", "1319": "B240558",
    },
    "BS2": {
        "1401": "B250087", "1402": "B250088", "1403": "B250089",
        "1404": "B250090", "1405": "B250091", "1406": "B250092",
        "1407": "B250093", "1408": "B250094", "1409": "B250095",
        "1410": "B250096", "1412": "B250098", "1413": "B250099",
        "1414": "B250100", "1415": "B250101", "1418": "B250106",
    },
    "BS1": {
        "1501": "B260833", "1502": "B260928", "1503": "B260929",
        "1504": "B260836", "1505": "B260834", "1506": "B260838",
        "1507": "B260925", "1508": "B260832", "1509": "B260841",
        "1510": "B260829", "1511": "B260926", "1512": "B260830",
        "1513": "B260840", "1514": "B260839", "1515": "B260835",
        "1516": "B260927", "1517": "B260831", "1518": "B260837",
    },
    "HS2": {
        "1601": "H250288", "1602": "H250289", "1603": "H250290",
        "1604": "H250291", "1605": "H250292", "1606": "H250293",
        "1607": "H250294", "1608": "H250295", "1609": "H250296",
        "1610": "H250297", "1611": "H250299", "1612": "H250300",
        "1613": "H250301", "1614": "H250302", "1615": "H250304",
        "1616": "H250306", "1617": "H250307", "1618": "H250308",
        "1619": "H250309", "1620": "H250311", "1621": "H250312",
        "1622": "H250314", "1623": "H251301",
    },
    "HS1": {
        "1701": "H260509", "1703": "H260506", "1704": "H260515",
        "1705": "H260516", "1706": "H260514", "1707": "H260519",
        "1708": "H260511", "1709": "H260507", "1710": "H260520",
        "1711": "H260510", "1712": "H260508", "1713": "H260512",
        "1714": "H260513", "1715": "H260521", "1716": "H260522",
        "1717": "H260517", "1720": "H260518",
    },
}


def run_migrations():
    """
    Ensures database schema is up-to-date.
    Creates all necessary tables if they don't exist.
    Runs safe migrations that can be executed multiple times.
    """
    try:
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        
        # 1. CORE TABLES (from db_setup.py)
        c.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                roll_no TEXT UNIQUE,
                register_no TEXT,
                name TEXT,
                class TEXT,
                parent_name TEXT,
                parent_phone TEXT,
                class_teacher INTEGER DEFAULT 0
            )
        """)

        # Keep register numbers on the student record so they follow the unique roll number.
        try:
            c.execute("ALTER TABLE students ADD COLUMN register_no TEXT")
        except sqlite3.OperationalError:
            pass
        c.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_students_register_no
            ON students(register_no)
            WHERE register_no IS NOT NULL AND TRIM(register_no) != ''
        """)
        # Backfill the supplied numbers on each deployment database. Existing
        # values are preserved, and unmatched rolls are intentionally skipped.
        for class_name, class_register_numbers in REGISTER_NUMBERS_BY_CLASS.items():
            c.executemany(
                """
                UPDATE students
                SET register_no=?
                WHERE UPPER(TRIM(class))=?
                  AND CAST(roll_no AS TEXT)=?
                  AND (register_no IS NULL OR TRIM(register_no)='')
                """,
                [
                    (register_no, class_name, roll_no)
                    for roll_no, register_no in class_register_numbers.items()
                ],
            )

        c.execute("""
            CREATE TABLE IF NOT EXISTS teachers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT,
                username TEXT UNIQUE,
                telegram_username TEXT UNIQUE,
                telegram_chat_id TEXT,
                class_teacher_of TEXT,
                subject TEXT DEFAULT 'General'
            )
        """)

        # Ensure all columns exist on teachers table before any queries or seeds
        for col_def in [
            ("active_session_token", "TEXT"),
            ("last_login", "TEXT"),
            ("role", "TEXT DEFAULT 'Faculty'"),
            ("subject", "TEXT DEFAULT 'General'"),
            ("class_teacher_of", "TEXT"),
            ("is_teacher", "INTEGER DEFAULT 1")
        ]:
            try:
                c.execute(f"ALTER TABLE teachers ADD COLUMN {col_def[0]} {col_def[1]}")
            except sqlite3.OperationalError:
                pass


        c.execute("""
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT,
                class TEXT,
                period TEXT,
                student_id INTEGER,
                status TEXT,
                marked_by INTEGER,
                subject TEXT,
                created_at TEXT,
                FOREIGN KEY (student_id) REFERENCES students (id),
                FOREIGN KEY (marked_by) REFERENCES teachers (id)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS period_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                class TEXT NOT NULL,
                period TEXT NOT NULL,
                student_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                teacher_id INTEGER NOT NULL,
                FOREIGN KEY (student_id) REFERENCES students (id),
                FOREIGN KEY (teacher_id) REFERENCES teachers (id)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS timetable (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                class TEXT NOT NULL,
                weekday INTEGER NOT NULL,
                period_label TEXT NOT NULL,
                start_time TEXT,
                end_time TEXT,
                subject TEXT,
                teacher_id INTEGER,
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (teacher_id) REFERENCES teachers(id),
                UNIQUE(class, weekday, period_label)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS teacher_subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                teacher_id INTEGER,
                class TEXT,
                subject TEXT,
                period TEXT,
                FOREIGN KEY (teacher_id) REFERENCES teachers (id)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS extra_classes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                class TEXT NOT NULL,
                subject TEXT NOT NULL,
                teacher TEXT NOT NULL,
                time TEXT,
                absent_rolls TEXT,
                period TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS substitute_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                class TEXT NOT NULL,
                period TEXT NOT NULL,
                subject TEXT NOT NULL,
                actual_teacher TEXT NOT NULL,
                substitute_teacher TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS manual_substitute_assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                period TEXT NOT NULL,
                class TEXT NOT NULL,
                original_teacher_id INTEGER NOT NULL,
                original_teacher_name TEXT NOT NULL,
                substitute_teacher_id INTEGER NOT NULL,
                substitute_teacher_name TEXT NOT NULL,
                subject TEXT NOT NULL,
                assigned_by TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Migration to add leave_type and leave_periods to manual_substitute_assignments
        try:
            c.execute("ALTER TABLE manual_substitute_assignments ADD COLUMN original_teacher_leave_type TEXT DEFAULT 'full'")
        except Exception as e:
            pass
        try:
            c.execute("ALTER TABLE manual_substitute_assignments ADD COLUMN original_teacher_leave_periods TEXT")
        except Exception as e:
            pass
            
        c.execute("""
            CREATE TABLE IF NOT EXISTS teacher_leaves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                teacher_id INTEGER NOT NULL,
                leave_type TEXT NOT NULL, -- 'full' or 'partial'
                periods TEXT, -- comma-separated list of periods if partial
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(date, teacher_id)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS guest_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_token TEXT UNIQUE NOT NULL,
                guest_name TEXT NOT NULL,
                ip_address TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                last_active DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        c.execute("SELECT 1 FROM system_settings WHERE key='authorized_substitute_coordinators'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('authorized_substitute_coordinators', '')")

        c.execute("SELECT 1 FROM system_settings WHERE key='timetable_editors'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('timetable_editors', '')")

        c.execute("SELECT 1 FROM system_settings WHERE key='single_session_enforcement'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('single_session_enforcement', '1')")

        c.execute("SELECT 1 FROM system_settings WHERE key='geofence_enabled'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_enabled', '1')")

        c.execute("SELECT 1 FROM system_settings WHERE key='geofence_latitude'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_latitude', '12.9727')")

        c.execute("SELECT 1 FROM system_settings WHERE key='geofence_longitude'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_longitude', '77.6306')")

        c.execute("SELECT 1 FROM system_settings WHERE key='geofence_radius'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_radius', '150')")

        c.execute("SELECT 1 FROM system_settings WHERE key='guest_portal_enabled'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('guest_portal_enabled', '1')")

        c.execute("SELECT 1 FROM system_settings WHERE key='study_leave_settings'")
        if not c.fetchone():
            default_study_leave = {"enabled": False, "powers": {s["key"]: s["default_power"] for s in STUDY_SESSIONS}}
            c.execute("INSERT INTO system_settings (key, value) VALUES ('study_leave_settings', ?)", (json.dumps(default_study_leave),))

        c.execute("SELECT 1 FROM system_settings WHERE key='study_leave_platforms'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('study_leave_platforms', ?)", (json.dumps([]),))

        c.execute("""
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                teacher_id INTEGER NOT NULL,
                endpoint TEXT UNIQUE NOT NULL,
                subscription_json TEXT NOT NULL,
                user_agent TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        c.execute("SELECT 1 FROM system_settings WHERE key='push_notifications_enabled'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('push_notifications_enabled', '1')")

        c.execute("SELECT 1 FROM system_settings WHERE key='push_reminder_time'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('push_reminder_time', '08:00')")

        c.execute("SELECT 1 FROM system_settings WHERE key='vapid_public_key'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('vapid_public_key', '')")

        c.execute("SELECT 1 FROM system_settings WHERE key='vapid_private_key'")
        if not c.fetchone():
            c.execute("INSERT INTO system_settings (key, value) VALUES ('vapid_private_key', '')")

        c.execute("SELECT id FROM teachers WHERE LOWER(username)='guest'")
        if not c.fetchone():
            c.execute("""
                INSERT INTO teachers (name, username, phone, class_teacher_of, subject, is_teacher, role)
                VALUES ('Student Guest Portal', 'guest', '560008', '', 'General', 0, 'Guest')
            """)
        else:
            c.execute("UPDATE teachers SET phone='560008', is_teacher=0 WHERE LOWER(username)='guest'")

        c.execute("""
            CREATE TABLE IF NOT EXISTS admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER UNIQUE NOT NULL,
                name TEXT,
                added_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS teacher_announcements (
                teacher_id TEXT NOT NULL,
                announcement_key TEXT NOT NULL,
                dismissed_at TEXT,
                PRIMARY KEY (teacher_id, announcement_key)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS announcement_broadcasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                announcement_key TEXT UNIQUE NOT NULL,
                heading TEXT NOT NULL,
                content TEXT NOT NULL,
                footer TEXT,
                active INTEGER DEFAULT 1,
                type TEXT DEFAULT 'announcement',
                created_at TEXT,
                updated_at TEXT
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS namaz_sessions (
                sessionId TEXT PRIMARY KEY,
                sessionName TEXT NOT NULL,
                className TEXT NOT NULL,
                source TEXT,
                date TEXT NOT NULL,
                category TEXT DEFAULT 'namaz',
                createdAt TEXT NOT NULL
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS namaz_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessionId TEXT NOT NULL,
                studentId TEXT NOT NULL,
                status TEXT NOT NULL,
                FOREIGN KEY (sessionId) REFERENCES namaz_sessions(sessionId),
                UNIQUE(sessionId, studentId)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS namaz_api_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL,
                sessionId TEXT,
                message TEXT,
                source TEXT,
                ip TEXT,
                createdAt TEXT NOT NULL
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS namaz_edit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessionId TEXT NOT NULL,
                editorName TEXT NOT NULL,
                editedAt TEXT NOT NULL,
                FOREIGN KEY (sessionId) REFERENCES namaz_sessions(sessionId)
            )
        """)

        c.execute("CREATE INDEX IF NOT EXISTS idx_namaz_sessions_date_class ON namaz_sessions(date, className)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_namaz_attendance_session ON namaz_attendance(sessionId)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_namaz_attendance_student ON namaz_attendance(studentId)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_namaz_edit_logs_session ON namaz_edit_logs(sessionId)")

        now_str = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
        c.execute("""
            INSERT OR IGNORE INTO announcement_broadcasts
                (announcement_key, heading, content, footer, active, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, ?, ?)
        """, (
            "fresh-semester-start-v1",
            "A fresh semester begins",
            "Respected {teacherName}, welcome to the new semester. Kindly review your class list, timetable and assigned periods once before taking attendance.",
            "If anything goes wrong or does not work correctly, please inform the developer.",
            now_str,
            now_str
        ))

        # 2. MIGRATIONS & SCHEMA UPDATES
        
        # Ensure 'absent_rolls' and 'period' exist in extra_classes
        try:
            c.execute("ALTER TABLE extra_classes ADD COLUMN absent_rolls TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE extra_classes ADD COLUMN period TEXT")
        except sqlite3.OperationalError:
            pass

        # Ensure 'teacher_id' exists in extra_classes
        try:
            c.execute("ALTER TABLE extra_classes ADD COLUMN teacher_id INTEGER")
        except sqlite3.OperationalError:
            pass

        # Ensure 'session_ref' exists in extra_classes.
        # Each web marking session gets its own uuid so a second extra class for the
        # same class/subject/teacher/day becomes its own row instead of overwriting.
        try:
            c.execute("ALTER TABLE extra_classes ADD COLUMN session_ref TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_extra_classes_session_ref "
                "ON extra_classes(session_ref) WHERE session_ref IS NOT NULL"
            )
        except sqlite3.OperationalError:
            pass

        # The approval workflow table was never implemented - drop it if empty.
        try:
            c.execute("SELECT COUNT(*) FROM extra_class_requests")
            if c.fetchone()[0] == 0:
                c.execute("DROP TABLE IF EXISTS extra_class_requests")
        except sqlite3.OperationalError:
            pass
        conn.commit()

        # Backfill teacher_id from teachers.name where missing
        try:
            c.execute("""
                UPDATE extra_classes SET teacher_id = (
                    SELECT t.id FROM teachers t WHERE t.name = extra_classes.teacher
                ) WHERE teacher_id IS NULL AND teacher IS NOT NULL
            """)
            # Fix any name mismatches: if teacher name doesn't match teachers table,
            # try to find a partial match (e.g. "HAFIZ ABDUL BASITH" -> "ABDUL BASITH QADIRI")
            c.execute("""
                UPDATE extra_classes SET teacher_id = (
                    SELECT t.id FROM teachers t 
                    WHERE extra_classes.teacher NOT IN (SELECT name FROM teachers)
                    AND (
                        t.name LIKE '%' || extra_classes.teacher || '%'
                        OR extra_classes.teacher LIKE '%' || t.name || '%'
                        OR REPLACE(t.name, 'QADIRI', '') = REPLACE(extra_classes.teacher, 'HAFIZ', '')
                    )
                    LIMIT 1
                ) WHERE teacher_id IS NULL AND teacher IS NOT NULL
            """)
            conn.commit()
            # Sync teacher TEXT column to match current teachers.name
            c.execute("""
                UPDATE extra_classes SET teacher = (
                    SELECT t.name FROM teachers t WHERE t.id = extra_classes.teacher_id
                ) WHERE teacher_id IS NOT NULL
            """)
            conn.commit()
        except Exception as e:
            print(f"[MIGRATION] extra_classes teacher_id backfill note: {e}")

        # Check and add other missing columns in substitute_log
        try:
            c.execute("PRAGMA table_info(substitute_log)")
            columns = [col[1] for col in c.fetchall()]
            
            if 'period' not in columns:
                c.execute("ALTER TABLE substitute_log ADD COLUMN period TEXT")
            if 'subject' not in columns:
                c.execute("ALTER TABLE substitute_log ADD COLUMN subject TEXT")
            if 'actual_teacher' not in columns:
                c.execute("ALTER TABLE substitute_log ADD COLUMN actual_teacher TEXT")
            if 'substitute_teacher' not in columns:
                c.execute("ALTER TABLE substitute_log ADD COLUMN substitute_teacher TEXT")
        except Exception as e:
            print(f"[MIGRATION] substitute_log column update note: {e}")

        # Ensure 'created_at' exists in attendance
        try:
            c.execute("ALTER TABLE attendance ADD COLUMN created_at TEXT")
        except sqlite3.OperationalError:
            pass

        # Mark time for study leave rows (period_attendance has no timestamp otherwise)
        try:
            c.execute("ALTER TABLE period_attendance ADD COLUMN created_at TEXT")
        except sqlite3.OperationalError:
            pass

        # Ensure 'category' exists in namaz_sessions
        try:
            c.execute("ALTER TABLE namaz_sessions ADD COLUMN category TEXT DEFAULT 'namaz'")
        except sqlite3.OperationalError:
            pass

        # Targeted broadcasts migration
        try:
            c.execute("ALTER TABLE announcement_broadcasts ADD COLUMN target_teacher_ids TEXT")
        except sqlite3.OperationalError:
            pass

        # Broadcast type migration ('announcement' | 'blast')
        try:
            c.execute("ALTER TABLE announcement_broadcasts ADD COLUMN type TEXT DEFAULT 'announcement'")
        except sqlite3.OperationalError:
            pass

        # === SESSION & TEACHER COLUMNS MIGRATION ===
        try:
            c.execute("ALTER TABLE teachers ADD COLUMN active_session_token TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE teachers ADD COLUMN last_login TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE teachers ADD COLUMN role TEXT DEFAULT 'Faculty'")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE teachers ADD COLUMN subject TEXT DEFAULT 'General'")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE teachers ADD COLUMN class_teacher_of TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE teachers ADD COLUMN is_teacher INTEGER DEFAULT 1")
        except sqlite3.OperationalError:
            pass

        # === SYLLABUS TRACKER MIGRATIONS ===
        c.execute("""
            CREATE TABLE IF NOT EXISTS syllabus_configs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                class TEXT NOT NULL,
                subject TEXT NOT NULL,
                teacher_id INTEGER NOT NULL,
                academic_year TEXT,
                semester TEXT,
                book_name TEXT,
                start_page INTEGER,
                end_page INTEGER,
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (teacher_id) REFERENCES teachers (id)
            )
        """)
        try:
            c.execute("ALTER TABLE syllabus_configs ADD COLUMN book_name TEXT")
        except sqlite3.OperationalError:
            pass
        c.execute("""
            CREATE TABLE IF NOT EXISTS syllabus_monthly_targets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                syllabus_config_id INTEGER NOT NULL,
                month TEXT NOT NULL,
                target_end_page INTEGER NOT NULL,
                FOREIGN KEY (syllabus_config_id) REFERENCES syllabus_configs (id),
                UNIQUE(syllabus_config_id, month)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS syllabus_progress (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                syllabus_config_id INTEGER NOT NULL,
                current_page INTEGER NOT NULL,
                updated_by INTEGER NOT NULL,
                updated_at TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (syllabus_config_id) REFERENCES syllabus_configs (id),
                FOREIGN KEY (updated_by) REFERENCES teachers (id)
            )
        """)

        # === SYLLABUS TRACKING TYPE MIGRATION ===
        try:
            c.execute("ALTER TABLE syllabus_configs ADD COLUMN tracking_type TEXT DEFAULT 'page'")
        except sqlite3.OperationalError:
            pass

        # === PERMISSION MANAGER MIGRATIONS ===
        c.execute("""
            CREATE TABLE IF NOT EXISTS permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                permission_number TEXT UNIQUE NOT NULL,
                student_id INTEGER NOT NULL,
                student_name TEXT NOT NULL,
                class TEXT NOT NULL,
                permission_type TEXT NOT NULL,
                reason TEXT NOT NULL,
                destination TEXT NOT NULL,
                attendance_status TEXT NOT NULL,
                remarks TEXT,
                leaving_time TEXT,
                leaving_date TEXT,
                expected_return_time TEXT,
                expected_return_date TEXT,
                created_by INTEGER,
                created_by_role TEXT,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL,
                approval_required INTEGER DEFAULT 0,
                approved_by INTEGER,
                approved_role TEXT,
                approved_time TEXT,
                approved_date TEXT,
                returned_teacher_id INTEGER,
                returned_teacher_time TEXT,
                returned_principal_id INTEGER,
                returned_principal_time TEXT,
                returned_date TEXT,
                created_day TEXT,
                created_date TEXT,
                FOREIGN KEY (student_id) REFERENCES students (id),
                FOREIGN KEY (created_by) REFERENCES teachers (id),
                FOREIGN KEY (approved_by) REFERENCES teachers (id),
                FOREIGN KEY (returned_teacher_id) REFERENCES teachers (id),
                FOREIGN KEY (returned_principal_id) REFERENCES teachers (id)
            )
        """)
        c.execute("CREATE INDEX IF NOT EXISTS idx_permissions_student ON permissions(student_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_permissions_status ON permissions(status)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_permissions_created_date ON permissions(created_date)")
        for column_sql in (
            "ALTER TABLE permissions ADD COLUMN approved_by INTEGER",
            "ALTER TABLE permissions ADD COLUMN approved_role TEXT",
            "ALTER TABLE permissions ADD COLUMN approved_time TEXT",
            "ALTER TABLE permissions ADD COLUMN approved_date TEXT",
            "ALTER TABLE permissions ADD COLUMN leaving_time TEXT",
            "ALTER TABLE permissions ADD COLUMN leaving_date TEXT",
            "ALTER TABLE permissions ADD COLUMN returned_teacher_id INTEGER",
            "ALTER TABLE permissions ADD COLUMN returned_teacher_time TEXT",
            "ALTER TABLE permissions ADD COLUMN returned_principal_id INTEGER",
            "ALTER TABLE permissions ADD COLUMN returned_principal_time TEXT",
            "ALTER TABLE permissions ADD COLUMN returned_date TEXT",
        ):
            try:
                c.execute(column_sql)
            except sqlite3.OperationalError:
                pass

        # ── WebAuthn Credentials Table ──
        c.execute("""
            CREATE TABLE IF NOT EXISTS webauthn_credentials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                teacher_id INTEGER NOT NULL,
                credential_id TEXT NOT NULL UNIQUE,
                public_key BLOB NOT NULL,
                counter INTEGER DEFAULT 0,
                device_name TEXT,
                transports TEXT,
                created_at TEXT NOT NULL,
                last_used_at TEXT,
                FOREIGN KEY (teacher_id) REFERENCES teachers(id)
            )
        """)
        c.execute("CREATE INDEX IF NOT EXISTS idx_webauthn_teacher ON webauthn_credentials(teacher_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_webauthn_credential_id ON webauthn_credentials(credential_id)")

        # ── Teacher Attendance Table ──
        c.execute("""
            CREATE TABLE IF NOT EXISTS teacher_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                teacher_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                scan_time TEXT NOT NULL,
                scanned_at DATETIME NOT NULL,
                created_at DATETIME DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (teacher_id) REFERENCES teachers(id),
                CONSTRAINT unique_teacher_daily_attendance UNIQUE (teacher_id, date)
            )
        """)
        c.execute("CREATE INDEX IF NOT EXISTS idx_teacher_att_date ON teacher_attendance(date)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_teacher_att_teacher_date ON teacher_attendance(teacher_id, date)")

        # Column migrations for teacher_attendance (FN / AN 2-scans per day)
        c.execute("PRAGMA table_info(teacher_attendance)")
        ta_cols = [c_info[1] for c_info in c.fetchall()]
        if "scan_time_fn" not in ta_cols:
            c.execute("ALTER TABLE teacher_attendance ADD COLUMN scan_time_fn TEXT")
        if "scan_time_an" not in ta_cols:
            c.execute("ALTER TABLE teacher_attendance ADD COLUMN scan_time_an TEXT")
        if "status" not in ta_cols:
            c.execute("ALTER TABLE teacher_attendance ADD COLUMN status TEXT")

        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[MIGRATION] Error during database migration: {e}")

# Run migrations on startup
run_migrations()

def get_teacher_conflict(c, teacher_id, date, weekday, period, leaves_config, not_working_classes):
    """
    Unified Teacher Availability Engine (detailed variant).
    Returns None when the teacher is free, otherwise a tuple (status, reason)
    where status is 'on_leave' or 'busy'.
    leaves_config: dict mapping teacher_id to leave info
    """
    try:
        if int(teacher_id) in (-1, -2):
            return None
    except (ValueError, TypeError):
        if str(teacher_id) in ("-1", "-2"):
            return None

    # 1. Check if on Full Day Leave
    t_leave = leaves_config.get(int(teacher_id)) or leaves_config.get(str(teacher_id))
    if t_leave:
        if t_leave.get("type") == "full":
            return ("on_leave", "Full day leave")
        # 2. Check if on Partial Leave for this specific period
        elif t_leave.get("type") == "partial":
            p_label = str(period).strip().upper()
            if not p_label.startswith("P"):
                p_label = f"P{p_label}"
            
            leave_periods = t_leave.get("periods", [])
            normalized_leave_periods = []
            for lp in leave_periods:
                lp_str = str(lp).strip().upper()
                if not lp_str.startswith("P"):
                    lp_str = f"P{lp_str}"
                normalized_leave_periods.append(lp_str)
            
            if p_label in normalized_leave_periods:
                return ("on_leave", "Partial leave")

    # 3. Check if teaching another scheduled class during that period in timetable (unless class is not working)
    not_working_clause = ""
    not_working_params = []
    if not_working_classes:
        not_working_clause = " AND UPPER(class) NOT IN ({})".format(",".join("?" * len(not_working_classes)))
        not_working_params = [str(x).strip().upper() for x in not_working_classes]

    p_query = str(period).strip().upper()
    if not p_query.startswith("P"):
        p_query = f"P{p_query}"

    c.execute(f"""
        SELECT class FROM timetable
        WHERE teacher_id = ? AND weekday = ? AND period_label = ?
        {not_working_clause}
        LIMIT 1
    """, (teacher_id, weekday, p_query, *not_working_params))
    busy_row = c.fetchone()
    if busy_row:
        return ("busy", f"Teaching {busy_row[0]}")

    # 4. Check if already assigned as a substitute during that period on this date
    c.execute("""
        SELECT COUNT(*) FROM manual_substitute_assignments
        WHERE date = ? AND period = ? AND substitute_teacher_id = ?
    """, (date, p_query, teacher_id))
    if c.fetchone()[0] > 0:
        return ("busy", "Already substituting")

    return None


def is_teacher_available(c, teacher_id, date, weekday, period, leaves_config, not_working_classes):
    """
    Unified Teacher Availability Engine
    leaves_config: dict mapping teacher_id to leave info
    """
    return get_teacher_conflict(c, teacher_id, date, weekday, period, leaves_config, not_working_classes) is None

NAMAZ_SESSION_TYPES = ["Fajr", "Dhuhr", "Asr", "Maghrib", "Isha"]

# Admin edits are anonymous: never recorded in namaz_edit_logs and never
# exposed in the session "editors" history shown in the UI.
ADMIN_EDITOR_NAMES = ("admin", "system-admin", "system administrator")

def _date_range_days(from_date, to_date):
    start = dt.strptime(from_date, "%Y-%m-%d").date()
    end = dt.strptime(to_date, "%Y-%m-%d").date()
    if end < start:
        start, end = end, start
    days = []
    current = start
    while current <= end:
        days.append(current.strftime("%Y-%m-%d"))
        current += datetime.timedelta(days=1)
    return days

def _pct(present, total):
    return round((present / total) * 100, 2) if total else 0

def _namaz_filters(data):
    today = get_ist_now().strftime("%Y-%m-%d")
    return {
        "fromDate": str(data.get("fromDate") or today).strip(),
        "toDate": str(data.get("toDate") or today).strip(),
        "className": str(data.get("className") or data.get("classId") or "").strip(),
        "studentId": str(data.get("studentId") or "").strip(),
        "sessionType": str(data.get("sessionType") or "").strip(),
    }

def _filtered_namaz_sessions(c, filters):
    where = ["date BETWEEN ? AND ?", "category = 'namaz'"]
    params = [filters["fromDate"], filters["toDate"]]
    if filters["className"]:
        where.append("className = ?")
        params.append(filters["className"])
    if filters["sessionType"]:
        where.append("sessionName = ?")
        params.append(filters["sessionType"])
    if filters["studentId"]:
        where.append("sessionId IN (SELECT sessionId FROM namaz_attendance WHERE studentId = ?)")
        params.append(filters["studentId"])
    c.execute(f"""
        SELECT sessionId, sessionName, className, source, date, createdAt
        FROM namaz_sessions
        WHERE {' AND '.join(where)}
        ORDER BY date DESC, createdAt DESC
    """, params)
    
    sessions_list = []
    c2 = c.connection.cursor()
    for row in c.fetchall():
        s_id = row[0]
        c2.execute("""
            SELECT a.studentId, a.status, s.name
            FROM namaz_attendance a
            LEFT JOIN students s ON s.roll_no = a.studentId
            WHERE a.sessionId = ?
            ORDER BY a.studentId
        """, (s_id,))
        students = [
            {"rollNo": r[0], "status": r[1], "name": r[2] or r[0]}
            for r in c2.fetchall()
        ]
        placeholders_admin = ",".join("?" for _ in ADMIN_EDITOR_NAMES)
        c2.execute(f"""
            SELECT DISTINCT editorName
            FROM namaz_edit_logs
            WHERE sessionId = ?
              AND LOWER(TRIM(editorName)) NOT IN ({placeholders_admin})
            ORDER BY id ASC
        """, (s_id, *ADMIN_EDITOR_NAMES))
        editors = [r[0] for r in c2.fetchall() if r[0]]

        sessions_list.append({
            "sessionId": row[0],
            "sessionName": row[1],
            "className": row[2],
            "source": row[3],
            "date": row[4],
            "createdAt": row[5],
            "editors": editors,
            "students": students
        })
    return sessions_list

def handle_namaz_api_event(c, data):
    c.execute("""
        INSERT INTO namaz_api_events (status, sessionId, message, source, ip, createdAt)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        data.get("status") or "unknown",
        data.get("sessionId"),
        data.get("message"),
        data.get("source"),
        data.get("ip"),
        get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),
    ))
    return {"success": True}

def handle_create_namaz_session(c, data):
    required = ["sessionId", "sessionName", "date", "className", "presentStudents"]
    missing = [key for key in required if data.get(key) in (None, "")]
    if missing:
        return {"success": False, "message": f"Missing fields: {', '.join(missing)}"}

    session_id = str(data.get("sessionId")).strip()
    session_name = str(data.get("sessionName")).strip()
    class_name = str(data.get("className")).strip()
    date = str(data.get("date")).strip()
    source = str(data.get("source") or "").strip()
    category = str(data.get("category") or "namaz").strip()
    present_students = {str(s).strip() for s in data.get("presentStudents") or [] if str(s).strip()}

    if category == "namaz" and session_name not in NAMAZ_SESSION_TYPES:
        return {"success": False, "message": "Invalid sessionName"}

    try:
        dt.strptime(date, "%Y-%m-%d")
    except ValueError:
        return {"success": False, "message": "Invalid date. Use YYYY-MM-DD"}

    now_str = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")

    c.execute("SELECT 1 FROM namaz_sessions WHERE sessionId=?", (session_id,))
    if c.fetchone():
        c.execute("SELECT studentId FROM namaz_attendance WHERE sessionId=? AND status='namaz_special_leave'", (session_id,))
        existing_special_leave = {r[0] for r in c.fetchall()}
        c.execute("DELETE FROM namaz_attendance WHERE sessionId=?", (session_id,))
        c.execute("UPDATE namaz_sessions SET createdAt=? WHERE sessionId=?", (now_str, session_id))
        
        c.execute("SELECT roll_no FROM students WHERE class=? ORDER BY roll_no", (class_name,))
        class_rolls = [str(row[0]) for row in c.fetchall()]
        if not class_rolls:
            handle_namaz_api_event(c, {
                "status": "rejected",
                "sessionId": session_id,
                "message": f"No students found for class {class_name}",
                "source": source,
                "ip": data.get("ip"),
            })
            return {"success": False, "message": f"No students found for class {class_name}"}

        rows = [
            (session_id, roll, "present" if roll in present_students else ("namaz_special_leave" if roll in existing_special_leave else "absent"))
            for roll in class_rolls
        ]
        c.executemany("""
            INSERT OR IGNORE INTO namaz_attendance (sessionId, studentId, status)
            VALUES (?, ?, ?)
        """, rows)
        
        handle_namaz_api_event(c, {
            "status": "updated",
            "sessionId": session_id,
            "message": f"Updated: {len(present_students)} present of {len(class_rolls)} students",
            "source": source,
            "ip": data.get("ip"),
        })
        return {
            "success": True,
            "message": "Session Updated",
            "data": {
                "sessionId": session_id,
                "totalStudents": len(class_rolls),
                "presentCount": sum(1 for _, _, status in rows if status in ("present", "namaz_special_leave")),
                "absentCount": sum(1 for _, _, status in rows if status == "absent"),
            }
        }

    c.execute("SELECT roll_no FROM students WHERE class=? ORDER BY roll_no", (class_name,))
    class_rolls = [str(row[0]) for row in c.fetchall()]
    if not class_rolls:
        handle_namaz_api_event(c, {
            "status": "rejected",
            "sessionId": session_id,
            "message": f"No students found for class {class_name}",
            "source": source,
            "ip": data.get("ip"),
        })
        return {"success": False, "message": f"No students found for class {class_name}"}

    now_str = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
    c.execute("""
        INSERT INTO namaz_sessions (sessionId, sessionName, className, source, date, category, createdAt)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (session_id, session_name, class_name, source, date, category, now_str))

    rows = [
        (session_id, roll, "present" if roll in present_students else "absent")
        for roll in class_rolls
    ]
    c.executemany("""
        INSERT OR IGNORE INTO namaz_attendance (sessionId, studentId, status)
        VALUES (?, ?, ?)
    """, rows)
    handle_namaz_api_event(c, {
        "status": "received",
        "sessionId": session_id,
        "message": f"{len(present_students)} present of {len(class_rolls)} students",
        "source": source,
        "ip": data.get("ip"),
    })
    return {
        "success": True,
        "message": "Session Recorded",
        "data": {
            "sessionId": session_id,
            "totalStudents": len(class_rolls),
            "presentCount": sum(1 for _, _, status in rows if status in ("present", "namaz_special_leave")),
            "absentCount": sum(1 for _, _, status in rows if status == "absent"),
        }
    }

def build_namaz_analytics(c, data):
    filters = _namaz_filters(data)
    sessions = _filtered_namaz_sessions(c, filters)
    session_ids = [s["sessionId"] for s in sessions]

    c.execute("""SELECT DISTINCT class FROM students WHERE class IS NOT NULL AND class != ''
        ORDER BY CASE class
            WHEN 'HS1' THEN 1 WHEN 'HSU1' THEN 2 WHEN 'HS2' THEN 3 WHEN 'HSU2' THEN 4
            WHEN 'BS1' THEN 5 WHEN 'BSU1' THEN 6 WHEN 'BS2' THEN 7 WHEN 'BS3' THEN 8
            WHEN 'BS4' THEN 9 WHEN 'BS5' THEN 10 ELSE 99 END""")
    all_classes = [row[0] for row in c.fetchall()]
    classes_scope = [filters["className"]] if filters["className"] else all_classes
    if filters["studentId"] and not filters["className"]:
        c.execute("SELECT class FROM students WHERE roll_no=?", (filters["studentId"],))
        row = c.fetchone()
        classes_scope = [row[0]] if row else []

    session_types_scope = [filters["sessionType"]] if filters["sessionType"] else NAMAZ_SESSION_TYPES
    try:
        day_count = len(_date_range_days(filters["fromDate"], filters["toDate"]))
    except ValueError:
        day_count = 0
    expected_sessions = day_count * len(classes_scope) * len(session_types_scope)
    missing_session_data = max(expected_sessions - len(set(session_ids)), 0)

    attendance_rows = []
    if session_ids:
        placeholders = ",".join("?" for _ in session_ids)
        params = session_ids[:]
        student_clause = ""
        if filters["studentId"]:
            student_clause = " AND a.studentId=?"
            params.append(filters["studentId"])
        c.execute(f"""
            SELECT a.studentId, a.status, s.sessionName, s.className, s.date, st.name
            FROM namaz_attendance a
            JOIN namaz_sessions s ON s.sessionId = a.sessionId
            LEFT JOIN students st ON st.roll_no = a.studentId
            WHERE a.sessionId IN ({placeholders}){student_clause}
        """, params)
        attendance_rows = c.fetchall()

    total_marked = len(attendance_rows)
    total_present = sum(1 for row in attendance_rows if row[1] in ("present", "namaz_special_leave"))
    by_session_type = {}
    for session_type in NAMAZ_SESSION_TYPES:
        rows = [row for row in attendance_rows if row[2] == session_type]
        by_session_type[session_type] = {
            "present": sum(1 for row in rows if row[1] in ("present", "namaz_special_leave")),
            "specialLeave": sum(1 for row in rows if row[1] == "namaz_special_leave"),
            "total": len(rows),
            "percent": _pct(sum(1 for row in rows if row[1] in ("present", "namaz_special_leave")), len(rows)),
        }

    student_totals = {}
    for roll, status, stype, _cls, _date, name in attendance_rows:
        item = student_totals.setdefault(roll, {
            "rollNo": roll, 
            "name": name or roll, 
            "present": 0, 
            "total": 0,
            "prayers": {
                "Fajr": {"present": 0, "total": 0, "percent": 0},
                "Dhuhr": {"present": 0, "total": 0, "percent": 0},
                "Asr": {"present": 0, "total": 0, "percent": 0},
                "Maghrib": {"present": 0, "total": 0, "percent": 0},
                "Isha": {"present": 0, "total": 0, "percent": 0}
            }
        })
        item["total"] += 1
        if status in ("present", "namaz_special_leave"):
            item["present"] += 1
        if stype in item["prayers"]:
            item["prayers"][stype]["total"] += 1
            if status in ("present", "namaz_special_leave"):
                item["prayers"][stype]["present"] += 1

    if filters["className"]:
        c.execute("SELECT roll_no, name FROM students WHERE class=? ORDER BY roll_no", (filters["className"],))
        for r_no, s_name in c.fetchall():
            roll_str = str(r_no)
            if roll_str not in student_totals:
                student_totals[roll_str] = {
                    "rollNo": roll_str, 
                    "name": s_name or roll_str, 
                    "present": 0, 
                    "total": 0,
                    "prayers": {
                        "Fajr": {"present": 0, "total": 0, "percent": 0},
                        "Dhuhr": {"present": 0, "total": 0, "percent": 0},
                        "Asr": {"present": 0, "total": 0, "percent": 0},
                        "Maghrib": {"present": 0, "total": 0, "percent": 0},
                        "Isha": {"present": 0, "total": 0, "percent": 0}
                    }
                }

    student_rows = []
    for item in student_totals.values():
        item["percent"] = _pct(item["present"], item["total"])
        for p_name, p_data in item["prayers"].items():
            p_data["percent"] = _pct(p_data["present"], p_data["total"])
        student_rows.append(item)

    class_analytics = None
    if filters["className"]:
        class_students = [item for item in student_rows]
        class_students.sort(key=lambda x: x["percent"], reverse=True)
        class_analytics = {
            "className": filters["className"],
            "classAverage": _pct(total_present, total_marked),
            "bestStudent": class_students[0] if class_students else None,
            "lowestStudent": class_students[-1] if class_students else None,
            "totalSessions": len(set(session_ids)),
            "missingSessions": missing_session_data,
        }

    student_analytics = None
    if filters["studentId"]:
        student_item = student_totals.get(filters["studentId"], {"rollNo": filters["studentId"], "name": filters["studentId"], "present": 0, "total": 0})
        student_analytics = {
            "rollNo": student_item["rollNo"],
            "name": student_item["name"],
            "overall": _pct(student_item["present"], student_item["total"]),
            "presentCount": student_item["present"],
            "absentCount": max(student_item["total"] - student_item["present"], 0),
            "sessions": by_session_type,
        }

    def grouped_trend(index):
        groups = {}
        for _roll, status, stype, _cls, date, _name in attendance_rows:
            key = date[:7] if index == "month" else (stype if index == "session" else date)
            item = groups.setdefault(key, {"label": key, "present": 0, "total": 0})
            item["total"] += 1
            if status in ("present", "namaz_special_leave"):
                item["present"] += 1
        return [
            {**item, "percent": _pct(item["present"], item["total"])}
            for item in sorted(groups.values(), key=lambda x: x["label"])
        ]

    # Class-level aggregated statistics
    class_totals = {}
    for _roll, status, _stype, cls_name, _date, _name in attendance_rows:
        if cls_name:
            c_item = class_totals.setdefault(cls_name, {"className": cls_name, "present": 0, "total": 0})
            c_item["total"] += 1
            if status in ("present", "namaz_special_leave"):
                c_item["present"] += 1
    class_summaries = []
    for c_item in class_totals.values():
        c_item["percent"] = _pct(c_item["present"], c_item["total"])
        class_summaries.append(c_item)
    class_summaries.sort(key=lambda x: x["percent"], reverse=True)

    return {
        "success": True,
        "data": {
            "filters": filters,
            "cards": {
                "overallAttendance": _pct(total_present, total_marked),
                "totalSessions": len(set(session_ids)),
                "missingSessionData": missing_session_data,
                "studentsAbove90": sum(1 for item in student_rows if item["percent"] >= 90),
                "students80To89": sum(1 for item in student_rows if 80 <= item["percent"] < 90),
                "students70To79": sum(1 for item in student_rows if 70 <= item["percent"] < 80),
                "studentsBelow70": sum(1 for item in student_rows if item["percent"] < 70),
                "studentsBelow80": sum(1 for item in student_rows if item["percent"] < 80),
                **{f"{name.lower()}Percent": by_session_type[name]["percent"] for name in NAMAZ_SESSION_TYPES},
            },
            "sessionTypes": by_session_type,
            "classAnalytics": class_analytics,
            "studentAnalytics": student_analytics,
            "classSummaries": class_summaries,
            "trends": grouped_trend("date"),
            "monthlyTrends": grouped_trend("month"),
            "sessionComparison": grouped_trend("session"),
            "sessions": sessions,
            "students": sorted(student_rows, key=lambda x: x["rollNo"]),
        }
    }

def build_namaz_api_monitor(c):
    today = get_ist_now().strftime("%Y-%m-%d")
    c.execute("SELECT sessionId, sessionName, className, source, date, createdAt FROM namaz_sessions ORDER BY createdAt DESC LIMIT 1")
    last = c.fetchone()
    c.execute("SELECT COUNT(*) FROM namaz_sessions WHERE date=?", (today,))
    today_count = c.fetchone()[0]
    c.execute("SELECT createdAt FROM namaz_api_events ORDER BY createdAt DESC LIMIT 1")
    sync = c.fetchone()
    c.execute("SELECT status, sessionId, message, source, ip, createdAt FROM namaz_api_events ORDER BY createdAt DESC LIMIT 20")
    events = [
        {"status": r[0], "sessionId": r[1], "message": r[2], "source": r[3], "ip": r[4], "createdAt": r[5]}
        for r in c.fetchall()
    ]
    return {
        "success": True,
        "data": {
            "lastSessionReceived": {
                "sessionId": last[0],
                "sessionName": last[1],
                "className": last[2],
                "source": last[3],
                "date": last[4],
                "createdAt": last[5],
            } if last else None,
            "lastSyncTime": sync[0] if sync else None,
            "sessionsReceivedToday": today_count,
            "apiStatus": "Online",
            "recentEvents": events,
        }
    }

def get_event_attendance(c):
    c.execute("""
        SELECT sessionId, sessionName, className, date, createdAt
        FROM namaz_sessions
        WHERE category = 'program' OR category = 'event'
        ORDER BY date DESC, createdAt DESC
    """)
    sessions = c.fetchall()
    
    events_map = {}
    for session_id, event_name, class_name, date, created_at in sessions:
        # Fetch students for this session
        c.execute("""
            SELECT a.studentId, a.status, s.name
            FROM namaz_attendance a
            LEFT JOIN students s ON s.roll_no = a.studentId
            WHERE a.sessionId = ?
            ORDER BY a.studentId
        """, (session_id,))
        att_rows = c.fetchall()
        
        students_list = [
            {"rollNo": row[0], "status": row[1], "name": row[2] or row[0]}
            for row in att_rows
        ]
        
        present_count = sum(1 for s in students_list if s["status"] == "present")
        
        item = {
            "sessionId": session_id,
            "date": date,
            "className": class_name,
            "createdAt": created_at,
            "presentCount": present_count,
            "totalCount": len(students_list),
            "students": students_list
        }
        
        events_map.setdefault(event_name, []).append(item)
        
    result_list = [
        {"eventName": name, "history": history}
        for name, history in events_map.items()
    ]
    
    return {"success": True, "data": result_list}

def handle_update_namaz_attendance(c, data):
    session_id = str(data.get("sessionId") or "").strip()
    if not session_id:
        return {"success": False, "message": "Missing required field: sessionId"}

    c.execute("SELECT date FROM namaz_sessions WHERE sessionId=?", (session_id,))
    session_row = c.fetchone()
    if not session_row:
        return {"success": False, "message": "Namaz session not found"}

    session_date = session_row[0]
    today_ist = get_ist_now().strftime("%Y-%m-%d")
    # The system admin may edit sessions from any day; everyone else is today-only.
    allow_any_day = str(data.get("allowAnyDay") or "").strip().lower() in ("1", "true", "yes", "on")
    if session_date != today_ist and not allow_any_day:
        return {"success": False, "message": "Editing attendance is only permitted on the same day"}

    edited_by = str(data.get("editedBy") or data.get("editorName") or "Admin").strip()

    # Admin edits stay anonymous: no namaz_edit_logs row is written, so the
    # "Edited by" history never reveals that the admin changed anything.
    anonymous_flag = str(data.get("anonymous") or "").strip().lower() in ("1", "true", "yes", "on")
    is_anonymous = anonymous_flag or edited_by.lower() in ADMIN_EDITOR_NAMES

    def _log_edit():
        if is_anonymous:
            return
        c.execute("""
            INSERT INTO namaz_edit_logs (sessionId, editorName, editedAt)
            VALUES (?, ?, ?)
        """, (session_id, edited_by, get_ist_now().strftime("%Y-%m-%d %H:%M:%S")))

    valid_statuses = {"present", "absent", "namaz_special_leave"}

    updates = data.get("updates")
    if isinstance(updates, list):
        count = 0
        for item in updates:
            st_id = str(item.get("studentId") or "").strip()
            st_status = str(item.get("status") or "").strip()
            if st_id and st_status in valid_statuses:
                c.execute("SELECT 1 FROM namaz_attendance WHERE sessionId=? AND studentId=?", (session_id, st_id))
                if c.fetchone():
                    c.execute("UPDATE namaz_attendance SET status=? WHERE sessionId=? AND studentId=?", (st_status, session_id, st_id))
                else:
                    c.execute("INSERT INTO namaz_attendance (sessionId, studentId, status) VALUES (?, ?, ?)", (session_id, st_id, st_status))
                count += 1

        if count > 0:
            _log_edit()

        return {
            "success": True,
            "message": f"Updated {count} student statuses successfully",
            "sessionId": session_id,
            "updatedCount": count
        }

    student_id = str(data.get("studentId") or "").strip()
    status = str(data.get("status") or "").strip()

    if not student_id or not status:
        return {"success": False, "message": "Missing required fields: studentId, status"}

    if status not in valid_statuses:
        return {"success": False, "message": f"Invalid status. Allowed: {', '.join(valid_statuses)}"}

    c.execute("SELECT 1 FROM namaz_attendance WHERE sessionId=? AND studentId=?", (session_id, student_id))
    if c.fetchone():
        c.execute("UPDATE namaz_attendance SET status=? WHERE sessionId=? AND studentId=?", (status, session_id, student_id))
    else:
        c.execute("INSERT INTO namaz_attendance (sessionId, studentId, status) VALUES (?, ?, ?)", (session_id, student_id, status))

    _log_edit()

    return {
        "success": True,
        "message": "Namaz attendance status updated successfully",
        "sessionId": session_id,
        "studentId": student_id,
        "status": status
    }

def handle_reset_namaz_data(c, data):
    category = str(data.get("category") or "all").strip().lower()
    class_name = str(data.get("className") or "all").strip()
    date = str(data.get("date") or "all").strip()

    where_clauses = []
    params = []

    if category == "namaz":
        where_clauses.append("category = 'namaz'")
    elif category == "program":
        where_clauses.append("category = 'program'")

    if class_name != "all":
        where_clauses.append("className = ?")
        params.append(class_name)

    if date != "all":
        where_clauses.append("date = ?")
        params.append(date)

    where_str = ""
    if where_clauses:
        where_str = "WHERE " + " AND ".join(where_clauses)

    c.execute(f"SELECT sessionId FROM namaz_sessions {where_str}", params)
    session_ids = [row[0] for row in c.fetchall()]

    if not session_ids:
        return {"success": True, "message": "No matching sessions found to delete.", "deletedCount": 0}

    # Delete from namaz_attendance
    placeholders = ",".join("?" for _ in session_ids)
    c.execute(f"DELETE FROM namaz_attendance WHERE sessionId IN ({placeholders})", session_ids)
    attendance_deleted = c.rowcount

    # Delete from namaz_sessions
    c.execute(f"DELETE FROM namaz_sessions WHERE sessionId IN ({placeholders})", session_ids)
    sessions_deleted = c.rowcount

    # Delete associated api events
    c.execute(f"DELETE FROM namaz_api_events WHERE sessionId IN ({placeholders})", session_ids)

    return {
        "success": True,
        "message": f"Successfully reset data. Deleted {sessions_deleted} sessions and {attendance_deleted} student attendance records.",
        "deletedCount": sessions_deleted
    }


# ================================
# 📊 Helper Functions
# ================================

def generate_daily_aggregate_report(c, date):
    """Generates a summary of which classes/periods have attendance taken."""
    # Legend
    report = [f"📊 <b>Daily Attendance Status — {date}</b>\n"]
    report.append("Legend:")
    report.append("✅ Taken")
    report.append("❌ Not Taken")
    report.append("🆓 Free\n")
    
    # Get all unique classes from students table
    c.execute("SELECT DISTINCT class FROM students ORDER BY class")
    classes = [row[0] for row in c.fetchall()]
    
    # Weekday for timetable check (0=Mon, ..., 6=Sun)
    current_date_obj = dt.strptime(date, "%Y-%m-%d")
    weekday = current_date_obj.weekday()
    
    for cls in classes:
        report.append(f"<b>{cls}</b>")
        line_parts = []
        # Check P1 to P7
        for p in ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]:
            # 1. Fetch Appointed Teacher from Timetable
            c.execute("""
                SELECT t.id, t.name 
                FROM timetable tt 
                JOIN teachers t ON tt.teacher_id = t.id 
                WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? LIMIT 1
            """, (cls, weekday, p))
            tt_row = c.fetchone()
            appointed_tid, appointed_name = tt_row if tt_row else (None, None)
            
            # 2. Fetch Actual Marking Teacher
            c.execute("""
                SELECT t.id, t.name 
                FROM period_attendance pa
                JOIN teachers t ON pa.teacher_id = t.id 
                WHERE pa.date=? AND pa.class=? AND pa.period=? LIMIT 1
            """, (date, cls, p))
            pa_row = c.fetchone()
            actual_tid, actual_name = pa_row if pa_row else (None, None)
            
            # 3. Apply Display Logic
            if not appointed_name and not actual_name:
                # Case 1: No class scheduled
                line_parts.append(f"{p} — 🆓 Free")
            elif actual_name:
                if str(actual_tid) == str(appointed_tid):
                    # Case 2: Taken by Appointed Teacher
                    line_parts.append(f"{p} — ✅ {escape_html(appointed_name)}")
                else:
                    # Case 4: Taken by Substitute
                    app_ref = escape_html(appointed_name) if appointed_name else "Unknown Teacher"
                    line_parts.append(f"{p} — ❌ {app_ref} {{Appointed}}\n     (SUB — {escape_html(actual_name)} ✅)")
            else:
                # Case 3: Appointed exists but attendance NOT taken
                line_parts.append(f"{p} — ❌ {escape_html(appointed_name)}")
                
        report.append("\n".join(line_parts))
        report.append("") # Spacer between classes
    return "\n".join(report)

def get_student_current_status(c, sid):
    """
    Returns the current active status ('S', 'L') or None.
    Uses the new simple state-based logic: latest record (ORDER BY date DESC, id DESC).
    """
    c.execute("""
        SELECT status FROM attendance 
        WHERE student_id = ?
        ORDER BY date DESC, id DESC LIMIT 1
    """, (sid,))
    latest = c.fetchone()
    if latest:
        stat = latest[0]
        if stat in ('S', 'L'):
            return stat
    return None


def get_student_status_on_date(c, sid, date):
    """
    Returns the health status ('S', 'L') a student had ON (or before) the given
    date, or None. Same rule as get_student_current_status but bounded by date so
    historical extra-class records resolve correctly.
    """
    if not date:
        return get_student_current_status(c, sid)
    c.execute("""
        SELECT status FROM attendance
        WHERE student_id = ? AND date <= ?
        ORDER BY date DESC, id DESC LIMIT 1
    """, (sid, str(date)))
    latest = c.fetchone()
    if latest and latest[0] in ('S', 'L'):
        return latest[0]
    return None


def mark_extra_class_attendance(c, conn, data):
    """
    Record extra-class attendance from the web app.

    - Only absent roll numbers are stored (everyone else = present).
    - Sick / Leave students are locked in the UI and forced absent here, using
      the same rule as regular period marking (see mark_attendance), so the
      screen and the stored record can never disagree.
    - Every marking session carries a uuid (`sessionId`). Re-submitting the same
      session updates its own row (no duplicate on retry), while a genuinely new
      session always INSERTs - so a teacher can take two extra classes for the
      same class/subject/teacher/day and keep both.
    - `editId` explicitly updates an existing record.
    """
    class_id = str(data.get("classId") or "").strip()
    subject_name = str(data.get("subject") or "").strip() or "Extra Class"
    period_val = str(data.get("period") or "Extra").strip() or "Extra"
    records = data.get("records") or []
    date = str(data.get("date") or "").strip() or get_ist_now().strftime("%Y-%m-%d")
    now_ts = get_ist_now().strftime("%H:%M")
    session_ref = str(data.get("sessionId") or "").strip() or None
    edit_id = data.get("editId")

    if not class_id:
        return {"success": False, "message": "No class selected."}

    # --- Only real teacher accounts may record an extra class ---
    try:
        teacher_id = int(data.get("teacher_id"))
    except (TypeError, ValueError):
        return {"success": False, "message": "Only teacher accounts can record extra classes."}

    c.execute("SELECT name FROM teachers WHERE id=?", (teacher_id,))
    t_row = c.fetchone()
    if not t_row:
        return {"success": False, "message": "Only teacher accounts can record extra classes."}
    teacher_name = t_row[0]

    # Normalize period label
    if period_val != "Extra" and not period_val.startswith("P"):
        period_val = f"P{period_val}"

    absent_rolls = []
    sick_rolls = []
    leave_rolls = []
    present_count = 0

    for rec in records:
        roll = str(rec.get("rollNo") or "").strip()
        if not roll:
            continue
        student_id = rec.get("studentId")
        # Sick / Leave are locked on screen; force them absent here so the
        # stored record matches what the user saw.
        health = get_student_status_on_date(c, student_id, date) if student_id is not None else None
        if health in ("S", "L"):
            (sick_rolls if health == "S" else leave_rolls).append(roll)
            if roll not in absent_rolls:
                absent_rolls.append(roll)
            continue
        if str(rec.get("status") or "").strip().lower() in ("absent", "a"):
            if roll not in absent_rolls:
                absent_rolls.append(roll)
        else:
            present_count += 1

    absent_rolls_str = ",".join(absent_rolls)
    total_count = len(records)

    # --- Resolve which row to write ---
    existing_id = None
    if edit_id is not None and str(edit_id).strip():
        try:
            candidate = int(edit_id)
        except (TypeError, ValueError):
            candidate = None
        if candidate is not None:
            c.execute("SELECT id FROM extra_classes WHERE id=?", (candidate,))
            if c.fetchone():
                existing_id = candidate

    if existing_id is None and session_ref:
        c.execute("SELECT id FROM extra_classes WHERE session_ref=?", (session_ref,))
        row = c.fetchone()
        if row:
            existing_id = row[0]

    if existing_id is not None:
        c.execute("""
            UPDATE extra_classes
            SET date=?, class=?, subject=?, teacher=?, time=?, absent_rolls=?,
                period=?, teacher_id=?, session_ref=COALESCE(session_ref, ?)
            WHERE id=?
        """, (date, class_id, subject_name, teacher_name, now_ts, absent_rolls_str,
              period_val, teacher_id, session_ref, existing_id))
    else:
        c.execute("""
            INSERT INTO extra_classes
                (date, class, subject, teacher, time, absent_rolls, period, teacher_id, session_ref)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (date, class_id, subject_name, teacher_name, now_ts, absent_rolls_str,
              period_val, teacher_id, session_ref))
        existing_id = c.lastrowid

    conn.commit()

    return {
        "success": True,
        "message": f"Extra class attendance recorded for {class_id}.",
        "data": {
            "id": existing_id,
            "class": class_id,
            "subject": subject_name,
            "period": period_val,
            "date": date,
            "time": now_ts,
            "total": total_count,
            "present": present_count,
            "absent": len(absent_rolls),
            "sick": len(sick_rolls),
            "leave": len(leave_rolls)
        }
    }

def is_urdu_class(class_name):
    return 'u' in str(class_name or '').lower()

def is_urdu_principal_name(name):
    return str(name or '').strip().upper() == 'MAHROOF QADIRI'

def can_manage_health_for_class(class_teacher_of, student_class, teacher_name=None, teacher_id=None):
    if class_teacher_of == student_class or class_teacher_of == "PRINCIPAL":
        return True
    if teacher_id in (1, 3):  # Hardcoded Principal (3) & Vice Principal (1)
        return True
    return is_urdu_principal_name(teacher_name) and is_urdu_class(student_class)

def get_active_sl_emoji(c, sid, date):
    """
    Returns ' 💊', ' 🛖' or '' for active health status.
    Uses the new simple state-based logic.
    """
    stat = get_student_current_status(c, sid)
    if stat == 'S': return " 💊"
    if stat == 'L': return " 🛖"
    return ""

def get_attendance_list(c, class_, period, date):
    """
    Get list of students for a period/class, showing their status.
    Checks for Absences in the specific period.
    Checks for ANY active Sick (S) or Leave (L) status (ongoing until Cured/Returned).
    """
    # Get all students in the class
    c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (class_,))
    all_students = c.fetchall()

    # Get absentee records for this specific period/class/date
    c.execute("""SELECT student_id FROM period_attendance 
                 WHERE date=? AND class=? AND period=? AND status='A'""",
              (date, class_, period))
    absent_student_ids = {row[0] for row in c.fetchall()}

    # --- Determine if each student has an ACTIVE S/L status ---
    active_sl_status = {}
    for student_id, _, _ in all_students:
        c.execute("""
            SELECT status FROM attendance 
            WHERE student_id = ?
            ORDER BY date DESC, id DESC LIMIT 1
        """, (student_id,))
        latest_record = c.fetchone()
        if latest_record:
            ls_status = latest_record[0]
            if ls_status in ('S', 'L'):
                active_sl_status[student_id] = ls_status

    lines = []
    for i, (student_id, roll_no, name) in enumerate(all_students, 1):
        # Priority: Check for ACTIVE S/L status first (honors start period on same day)
        if student_id in active_sl_status:
            status_code = active_sl_status[student_id]
            if status_code == "S":
                mark = "🛌🏼"  # Sick
            elif status_code == "L":
                mark = "🏠"   # Leave
            else:
                mark = "❓"   # Should not happen
        # If not actively S/L, check for period absence
        elif student_id in absent_student_ids:
            mark = "❌"  # Absent
        else:
            # Check if attendance was explicitly recorded as present for this period
            c.execute("""SELECT status FROM period_attendance 
                         WHERE date=? AND class=? AND period=? AND student_id=?""",
                      (date, class_, period, student_id))
            attendance_record = c.fetchone()
            if attendance_record:
                if attendance_record[0] == 'P':
                    mark = "✅"  # Explicitly marked present
                elif attendance_record[0] == 'A':
                    mark = "❌"  # Marked absent (shouldn't reach here, but safety)
                else:
                    mark = "✅"  # Other status (consider as present)
            else:
                mark = "✅"  # Not recorded (considered present by default)
        lines.append(f"{i}. {escape_html(name)} {mark}")
    return "\n".join(lines)

# ===================================================
# 🧾 Get Individual Student Attendance History
# ===================================================
def get_student_stats(c, student_id, student_name, student_class, roll_no, start_date=None, end_date=None):
    """
    Calculates attendance statistics for a student.
    Optional start_date / end_date (YYYY-MM-DD) limit the stats to that date range.
    Returns: (total_classes, attended, percent, log)
    """
    date_sql = ""
    date_params = []
    if start_date:
        date_sql += " AND date >= ?"
        date_params.append(start_date)
    if end_date:
        date_sql += " AND date <= ?"
        date_params.append(end_date)

    # 1. Compute total_classes strictly using class-level attendance marks.
    # Study-leave sessions write "power" rows per student, so sessions are
    # weighted by the max row-count any student has for that session.
    # For regular periods every student has exactly 1 row, so this equals the
    # old COUNT(DISTINCT date || '-' || period).
    c.execute("""
        SELECT IFNULL(SUM(per_session), 0) FROM (
            SELECT date, period, MAX(cnt) AS per_session FROM (
                SELECT date, period, student_id, COUNT(*) AS cnt
                FROM period_attendance WHERE class = ?
        """ + date_sql + """
            GROUP BY date, period, student_id
            ) GROUP BY date, period
        )
    """, [student_class] + date_params)
    count_period = c.fetchone()[0] or 0

    c.execute("SELECT COUNT(*) FROM extra_classes WHERE class = ?" + date_sql, [student_class] + date_params)
    count_extra = c.fetchone()[0] or 0

    total_classes = count_period + count_extra

    attended = 0
    log = []

    # 2. Period Attendance (Student-level for attended count and logs)
    c.execute("SELECT date, period, status FROM period_attendance WHERE student_id=?" + date_sql, [student_id] + date_params)
    for d, p, s in c.fetchall():
        if s in ("P", "SL"):
            attended += 1
        log.append((d, p, s))

    # 3. Sick / Leave records from attendance table (Logs only, treated as absent)
    c.execute("SELECT date, period, status FROM attendance WHERE student_id=? AND status IN ('S','L')" + date_sql, [student_id] + date_params)
    for d, p, s in c.fetchall():
        log.append((d, p, s))

    # 4. Extra Classes
    c.execute("SELECT date, absent_rolls, period FROM extra_classes WHERE class=?" + date_sql, [student_class] + date_params)
    for d, absent_str, p in c.fetchall():
        absent_list = [x.strip() for x in absent_str.split(",")] if absent_str else []
        if str(roll_no) in absent_list:
            status = "A"
        else:
            status = "P"
            attended += 1
        log.append((d, f"{p} (Extra)", status))

    percent = round((attended / total_classes) * 100, 2) if total_classes else 0
    return total_classes, attended, percent, log

def get_student_history(c, roll_no):
    # Fetch student
    c.execute("SELECT id, name, class FROM students WHERE roll_no=?", (roll_no,))
    student = c.fetchone()
    if not student:
        return f"⚠️ No student found with Roll No: {roll_no}"

    sid, sname, sclass = student
    total, attended, percent, log = get_student_stats(c, sid, sname, sclass, roll_no)

    lines = [
        f"👩🎓 <b>STUDENT REPORT</b>",
        f"Name: {sname}",
        f"Class: {sclass}",
        f"Roll No: {roll_no}",
        f"Total Classes (Inc. Extra): {total}",
        f"Attended: {attended}",
        f"Not Attended: {total - attended}",
        f"Attendance %: {percent}%",
        "",
        "📘 Attendance Log:"
    ]

    for d, p, s in sorted(log):
        lines.append(f"• {d} — {s} ({p})")

    return "\n".join(lines)


def get_period_status_summary(c, class_, period, date, teacher_name):
    """Generates a detailed status report for all students in a class for a specific period."""
    c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (class_,))
    students = c.fetchall()
    if not students:
        return f"⚠️ No students found in class {class_}."

    # Get absentee records for this specific period/class/date
    c.execute("""SELECT student_id FROM period_attendance 
                 WHERE date=? AND class=? AND period=? AND status='A'""",
              (date, class_, period))
    absent_student_ids = {row[0] for row in c.fetchall()}

    # --- Determine if each student has an ACTIVE S/L status ---
    active_sl_status = {}
    for student_id, _, _ in students:
        c.execute("""
            SELECT status FROM attendance 
            WHERE student_id = ?
            ORDER BY date DESC, id DESC LIMIT 1
        """, (student_id,))
        latest_record = c.fetchone()
        if latest_record:
            ls_status = latest_record[0]
            if ls_status in ('S', 'L'):
                active_sl_status[student_id] = ls_status

    # Get present records for this specific period  
    c.execute("""SELECT student_id FROM period_attendance 
                 WHERE date=? AND class=? AND period=? AND status='P'""",
              (date, class_, period))
    present_student_ids = {row[0] for row in c.fetchall()}

    # Group students by status
    absent_names = []
    sick_names = []
    leave_names = []
    present_names = []

    for student_id, roll_no, name in students:
        if student_id in active_sl_status:
            status_code = active_sl_status[student_id]
            if status_code == "S":
                sick_names.append(f"{name} ({roll_no})")
            elif status_code == "L":
                leave_names.append(f"{name} ({roll_no})")
        elif student_id in absent_student_ids:
            absent_names.append(f"{name} ({roll_no})")
        else:
            present_names.append(f"{name} ({roll_no})")

    # Build Response
    lines = [f"📝 <b>Attendance Review</b>"]
    lines.append(f"📅 Date: {date}")
    lines.append(f"👤 Marked by: {teacher_name}")
    
    if absent_names:
        lines.append(f"\n❌ <b>Absent</b> ({len(absent_names)}):")
        lines.append("\n".join([f"• _{n}_" for n in absent_names]))
        
    if sick_names:
        lines.append(f"\n🛌🏼 <b>Sick</b> ({len(sick_names)}):")
        lines.append("\n".join([f"• _{n}_" for n in sick_names]))
        
    if leave_names:
        lines.append(f"\n🏠 <b>On Leave</b> ({len(leave_names)}):")
        lines.append("\n".join([f"• _{n}_" for n in leave_names]))

    if present_names:
         lines.append(f"\n✅ <b>Present</b> ({len(present_names)}):")
         if len(present_names) > 50:
             truncated = present_names[:50]
             lines.append("\n".join([f"• _{n}_" for n in truncated]))
             lines.append(f"• ...and {len(present_names)-50} more")
         else:
             lines.append("\n".join([f"• _{n}_" for n in present_names]))
    
    return "\n".join(lines)


# ================================
# 📌 Handle Teacher Messages
# ================================

def handle_message(telegram_username, chat_id, text, send_whatsapp_message, trusted_teacher_id=None):
    sender = str(chat_id)
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()

    # Schema is ensured at startup by run_migrations()

    # Special exception for .get_all_students command (system startup)
    parts = text.strip().split()
    if trusted_teacher_id:
        c.execute("""
            SELECT id, name, class_teacher_of, subject
            FROM teachers
            WHERE id = ?
        """, (trusted_teacher_id,))
        teacher = c.fetchone()
        if not teacher:
            conn.close()
            return "❌ Access Denied\n\nTeacher account was not found."
        teacher_id, teacher_name, class_teacher_of, subject_from_db = teacher
    elif parts and parts[0] == ".get_all_students" and (telegram_username == "system" or chat_id == 0):
        # Allow system calls for database loading
        pass
    else:
        # Check if message is from an authorized user
        if not telegram_username:
            conn.close()
            return None  # No response for unauthorized users
        
        # Lookup teacher by Telegram username OR Chat ID
        telegram_username = telegram_username.lstrip('@').lower() if telegram_username else ""
        c.execute("""
            SELECT id, name, class_teacher_of, subject 
            FROM teachers 
            WHERE (telegram_username IS NOT NULL AND LOWER(telegram_username) = ?) 
               OR (telegram_chat_id IS NOT NULL AND telegram_chat_id = ?)
        """, (telegram_username, str(chat_id)))
        
        teacher = c.fetchone()

        if not teacher:
            conn.close()
            print(f"⚠️ Unauthorized access attempt from @{telegram_username}")
            return f"❌ Access Denied\n\nUser @{telegram_username} is not registered in the system.\n\nPlease contact the administrator to register your Telegram username."

        teacher_id, teacher_name, class_teacher_of, subject_from_db = teacher

        # Update telegram_chat_id if provided
        if chat_id:
            try:
                c.execute("UPDATE teachers SET telegram_chat_id = ? WHERE id = ?", (str(chat_id), teacher_id))
                conn.commit()
            except Exception as e:
                print(f"Error updating chat_id: {e}")

    # Helper for Time in proper format
    utc_now = dt.utcnow()
    ist_now = utc_now + datetime.timedelta(hours=5, minutes=30)
    
    today = ist_now.strftime("%Y-%m-%d")  # Keep DB format for queries
    today_display = ist_now.strftime("%d.%m.%Y")  # Display format
    now_ts = ist_now.strftime("%Y-%m-%d %H:%M:%S")  # For created_at
    current_time_str = ist_now.strftime("%I:%M %p")

    # Hardcoded Admin Usernames
    ADMIN_USERNAMES = {"library_number", "markhins_official"}
    
    # Centralized Admin Check Function
    def is_admin(username):
        if not username: return False
        return username.lower() in ADMIN_USERNAMES

    # Handle Admin Bootstrap / Claim Admin
    if text.strip() == "/claim_admin":
        if telegram_username and telegram_username.lower() in ADMIN_USERNAMES:
            conn.close()
            return f"✅ Welcome Admin {telegram_username}! You have full access to all admin features."
        else:
            conn.close()
            return "❌ Access Denied: You are not an authorized admin. Contact developer or markhins_official for access."

    # Map teacher notifications (sender is the one marking)
    # attendance.created_at is handled in run_migrations()
    parts = text.strip().split()
    if not parts:
        conn.close()
        return "❓ Empty message."

    # Handle .edit prefix
    if parts[0].lower() == '.edit':
        parts = parts[1:]
        if not parts:
            conn.close()
            return "❌ No command provided after .edit"

    cmd = parts[0].lower()
    response = ""
    error_messages = []  # Separate error messages from main response

    # ================================
    # EXTRA CLASS MARKING (e.g., extra BS1 Mathematics)
    # ================================
    if cmd == "extra" or cmd == ".extra":
        if len(parts) < 3:
            conn.close()
            return "❌ Invalid format. Use: extra CLASS SUBJECT\nExample: extra BS1 Mathematics"
        
        class_name = parts[1].upper()
        subject_name = " ".join(parts[2:])  # Join remaining parts as subject name
        
        try:
            # Try to update existing manual entry if exists
            c.execute("""
                SELECT id FROM extra_classes 
                WHERE date=? AND class=? AND subject=? AND teacher=?
                ORDER BY created_at DESC LIMIT 1
            """, (today, class_name, subject_name, teacher_name))
            existing_extra = c.fetchone()
            
            if existing_extra:
                c.execute("""
                    UPDATE extra_classes 
                    SET time=?, absent_rolls='', teacher_id=?
                    WHERE id=?
                """, (current_time_str, teacher_id, existing_extra[0]))
            else:
                c.execute("""
                    INSERT INTO extra_classes (date, class, subject, teacher, time, absent_rolls, teacher_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (today, class_name, subject_name, teacher_name, current_time_str, "", teacher_id))
            conn.commit()
            
            response = (
                f"✅ <b>Present</b>\n\n"
                f"📅 Date: {today}\n"
                f"🏫 Class: {class_name}\n"
                f"📘 Subject: {subject_name}\n"
                f"👨‍🏫 Teacher: {teacher_name}\n"
                f"⏰ Time: {current_time_str}"
            )
            conn.close()
            return response
        except Exception as e:
            conn.close()
            return f"❌ Error recording extra class: {str(e)}"

    # ================================
    # EXTRA CLASS WITH ATTENDANCE
    # Usage: extra_att <CLASS> <SUBJECT> <ABSENT_ROLLS...>
    # ================================
    elif cmd == "extra_att" or cmd == ".extra_att":
        if len(parts) < 3:
            conn.close()
            return "❌ Invalid format."
            
        class_name = parts[1].upper()
        # Parse subject, period and rolls
        all_args = parts[2:]
        subject_parts = []
        rolls = []
        period_val = "Extra" # Default
        
        for arg in all_args:
            if arg.isdigit():
                rolls.append(arg)
            elif re.match(r"^[pP]\d+$", arg):
                period_val = arg.upper()
            else:
                subject_parts.append(arg)
        
        subject_name = " ".join(subject_parts)
        if not subject_name: 
            subject_name = "Unknown Subject"
            
        absent_rolls_str = ",".join(rolls)
        
        try:
            # Get all students in the class
            c.execute("SELECT id, roll_no, name FROM students WHERE class=?", (class_name,))
            all_students = c.fetchall()
            total_students = len(all_students)
            
            active_sick_rolls = set()
            active_leave_rolls = set()
            active_sick_details = []
            active_leave_details = []

            # Identify Sick/Leave students
            for student_id, roll_no, name in all_students:
                # 1. Find the MOST RECENT S or L record for this student
                c.execute("""
                    SELECT id, status, date, period FROM attendance 
                    WHERE student_id = ? AND status IN ('S', 'L') 
                    ORDER BY date DESC, id DESC LIMIT 1
                """, (student_id,))
                latest_sl = c.fetchone()
                
                is_active = False
                status_type = None
                
                if latest_sl:
                    sl_id, sl_status, sl_date, sl_period = latest_sl
                    # Check if cured/returned after
                    c.execute("""
                        SELECT 1 FROM attendance 
                        WHERE student_id = ? AND status IN ('C', 'R') 
                        AND (date > ? OR (date = ? AND id > ?))
                        LIMIT 1
                    """, (student_id, sl_date, sl_date, sl_id))
                    has_returned = c.fetchone()
                    
                    if not has_returned:
                        # Simple day-based check for Extra Class (assumes S/L applies to whole day/remaining day)
                        if sl_date == today:
                             is_active = True
                             status_type = sl_status
                        elif sl_date < today:
                             is_active = True
                             status_type = sl_status
                
                if is_active:
                    detail = f"{escape_html(roll_no)} {escape_html(name)} ({escape_html(class_name)})"
                    if status_type == 'S':
                        active_sick_rolls.add(str(roll_no))
                        active_sick_details.append(detail)
                    elif status_type == 'L':
                        active_leave_rolls.add(str(roll_no))
                        active_leave_details.append(detail)

            # Calculate stats
            absent_rolls_set = set(rolls)
            
            # Combine all non-present
            all_non_present = absent_rolls_set | active_sick_rolls | active_leave_rolls
            present_count = total_students - len(all_non_present)
            
            # Get absentee details for summary
            absent_details = []
            if rolls:
                placeholders = ','.join(['?'] * len(rolls))
                c.execute(f"SELECT roll_no, name FROM students WHERE class=? AND roll_no IN ({placeholders})", tuple([class_name] + rolls))
                absent_details = [f"{escape_html(r[0])} {escape_html(r[1])} ({escape_html(class_name)})" for r in c.fetchall()]

            # Try to update existing record instead of creating duplicate if within same session
            c.execute("""
                SELECT id FROM extra_classes 
                WHERE date=? AND class=? AND subject=? AND teacher=? AND period=?
                ORDER BY created_at DESC LIMIT 1
            """, (today, class_name, subject_name, teacher_name, period_val))
            existing_extra = c.fetchone()

            if existing_extra:
                c.execute("""
                    UPDATE extra_classes 
                    SET absent_rolls=?, time=?, teacher_id=?
                    WHERE id=?
                """, (absent_rolls_str, current_time_str, teacher_id, existing_extra[0]))
            else:
                c.execute("""
                    INSERT INTO extra_classes (date, class, subject, teacher, time, absent_rolls, period, teacher_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (today, class_name, subject_name, teacher_name, current_time_str, absent_rolls_str, period_val, teacher_id))
            conn.commit()
            
            # Build Summary
            summary_parts = []
            
            if rolls:
                summary_parts.append(f"❌ Absent: {len(rolls)}")
            if active_sick_rolls:
                summary_parts.append(f"🛌 Sick: {len(active_sick_rolls)}")
            if active_leave_rolls:
                summary_parts.append(f"🏠 Leave: {len(active_leave_rolls)}")
            
            if not summary_parts:
                summary_text = "Attendance: All students present"
            else:
                summary_text = " | ".join(summary_parts)
                if rolls:
                     summary_text += f"\n\n❌ Absentees ({len(rolls)}):\n" + "\n".join([f"• {x}" for x in absent_details])
                
                if active_sick_details:
                     summary_text += f"\n\n🩺 Sick Students ({len(active_sick_details)}):\n" + "\n".join([f"• {x}" for x in sorted(active_sick_details)])

                if active_leave_details:
                     summary_text += f"\n\n🏠 On Leave ({len(active_leave_details)}):\n" + "\n".join([f"• {x}" for x in sorted(active_leave_details)])

            response_reply = (
                f"✅ <b>Extra class & Attendance recorded</b>\n\n"
                f"📅 Date: {escape_html(today)}\n"
                f"🏫 Class: {escape_html(class_name)}\n"
                f"📘 Subject: {escape_html(subject_name)}\n"
                f"⏰ Period: {escape_html(period_val)}\n"
                f"⏰ Time: {escape_html(current_time_str)}\n\n"
                f"📊 <b>Attendance Summary:</b>\n"
                f"Total Students: {total_students}\n"
                f"✅ Present: {present_count}\n"
                f"❌ Absent: {len(rolls)}\n"
                f"🛌 Sick: {len(active_sick_rolls)}\n"
                f"🏠 Leave: {len(active_leave_rolls)}\n\n"
                f"{summary_text}"
            )

            # Notifications logic
            notifications = []
            
            # Message template for Class Teacher
            notif_msg_teacher = (
                f"👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>\n\n"
                f"📘 <b>Extra Class Attendance</b>\n\n"
                f"📅 Date: {escape_html(today)}\n"
                f"🏫 Class: {escape_html(class_name)}\n"
                f"📘 Subject: {escape_html(subject_name)}\n"
                f"👨‍🏫 Teacher: {escape_html(teacher_name)}\n\n"
                f"📊 {escape_html(summary_text)}"
            )

            # Message template for Principal
            notif_msg_principal = (
                f"🏛️ <b>PRINCIPAL LEVEL NOTIFICATION</b>\n\n"
                f"📘 <b>Extra Class Attendance</b>\n\n"
                f"📅 Date: {escape_html(today)}\n"
                f"🏫 Class: {escape_html(class_name)}\n"
                f"📘 Subject: {escape_html(subject_name)}\n"
                f"👨‍🏫 Teacher: {escape_html(teacher_name)}\n\n"
                f"📊 {escape_html(summary_text)}"
            )

            # 1. Notify Class Teacher
            c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (class_name,))
            ct_row = c.fetchone()
            if ct_row and ct_row[0]:
                notifications.append({"chat_id": str(ct_row[0]), "message": notif_msg_teacher, "role": "Class Teacher"})

            # 2. Notify Principal
            c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of) = 'PRINCIPAL' OR UPPER(name) = 'PRINCIPAL'")
            p_row = c.fetchone()
            if p_row and p_row[0]:
                notifications.append({"chat_id": str(p_row[0]), "message": notif_msg_principal, "role": "Principal"})

            conn.close()
            # Return data for Node.js via the regular handle_message return
            # notifications is already a list of dicts that handle_message uses
            for n in notifications:
                send_whatsapp_message(n.get("chat_id"), n.get("message"))
            
            return response_reply
        except Exception as e:
            conn.close()
            return f"❌ Error recording extra class: {str(e)}"


    # ================================
    # Period Attendance Marking (e.g., p1 A 1201 1202)
    # Also handles Substitute Marking (e.g., sp1 10A A 1201)
    # ================================
    is_substitute = False
    if cmd.startswith("sp"):
        is_substitute = True
        cmd = cmd[1:] # Remove 's' prefix to treat as normal period command
        parts[0] = parts[0][1:] # Update parts[0] too

    if cmd.startswith("p") or cmd.startswith("P"):
        period_input = parts[0].upper()
        if not re.match(r"^P\d+$", period_input):
            conn.close()
            return "❌ Invalid period format. Use 'P' followed by a number (e.g., P1, P2)."
        period = period_input
        
        # The command should be like "p1 A 1201 1202" where 'A' is the only explicit status
        # The system will then determine S/L/P for other students.
        explicit_absent_rolls_in_command = set(re.findall(r"\d+", " ".join(parts[2:])))
        
        # Get the class from the command itself, rolls, or assume class_teacher_of
        target_class = None
        
        # 1. Check if class is provided in command (Bot sends e.g. "P1 12A A")
        if len(parts) > 1:
            potential_class = parts[1].upper()
            if potential_class not in ['A', 'S', 'L', 'P', 'R', 'C']:
                target_class = potential_class

        # 2. Prefer class from roll numbers if provided (overrides bot class if rolls belong elsewhere)
        if explicit_absent_rolls_in_command:
            first_roll = next(iter(explicit_absent_rolls_in_command))
            c.execute("SELECT class FROM students WHERE roll_no=?", (first_roll,))
            row = c.fetchone()
            if row:
                target_class = row[0]
        
        # 3. Fallback to teacher's assigned class
        if not target_class:
            if class_teacher_of and class_teacher_of != "PRINCIPAL":
                target_class = class_teacher_of
            else:
                conn.close()
                return "❌ Could not determine class. Please specify at least one student roll number or ensure you are a class teacher."

        # Check if attendance is already marked for this class + period + date
        # If it's an edit (starts with .edit), we bypass this guard to allow updates
        if not text.startswith('.edit'):
            c.execute("SELECT 1 FROM period_attendance WHERE class=? AND date=? AND period=? LIMIT 1", (target_class, today, period))
            if c.fetchone():
                conn.close()
                return f"❌ Attendance for {target_class} - {period} has already been marked for today ({today})."
        
        # ========== SUBSTITUTE DETECTION - START ==========
        notifications_to_send = [] # Initialize here to capture substitute notifications
        principal_notifications = [] # Initialize here too

        # Detect if this teacher is substituting for another teacher's period
        # Step 1: Detect Substitute
        current_date_obj = dt.strptime(today, "%Y-%m-%d")
        current_weekday = current_date_obj.weekday()
        
        c.execute("""
            SELECT t.id, t.name, tt.subject
            FROM timetable tt
            JOIN teachers t ON tt.teacher_id = t.id
            WHERE tt.class = ? AND tt.weekday = ? AND tt.period_label = ?
        """, (target_class, current_weekday, period))
        
        timetable_entry = c.fetchone()
        
        # Explicit substitute variable as requested
        substitute_detected = False 
        
        if timetable_entry:
            scheduled_teacher_id, scheduled_teacher_name, scheduled_subject = timetable_entry
            
            # START USER RULES: markedTeacher !== timetableTeacher
            
            if str(scheduled_teacher_id) != str(teacher_id):
                substitute_detected = True # This maps to isSubstitute
                marked_teacher_name = teacher_name
                actual_teacher_name = scheduled_teacher_name
                subject_name = scheduled_subject if scheduled_subject else "General"
                
                # Step 3: Log Substitute in Database
                # Insert both IDs (for NOT NULL constraints) and names (for readability)
                
                c.execute("""
                    INSERT INTO substitute_log
                    (date, class, period, subject, 
                     scheduled_teacher_id, substitute_teacher_id,
                     actual_teacher, substitute_teacher)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (today, target_class, period, subject_name, 
                      scheduled_teacher_id, teacher_id,
                      actual_teacher_name, marked_teacher_name))
                conn.commit()
                
                # Step 2: Send Notifications
                
                # A) Message to Actual (Assigned) Teacher
                c.execute("SELECT telegram_chat_id FROM teachers WHERE id = ?", (scheduled_teacher_id,))
                actual_teacher_row = c.fetchone()
                if actual_teacher_row and actual_teacher_row[0]:
                    actual_teacher_chat_id = actual_teacher_row[0]
                    msg_actual = (
                        f"ℹ️ Substitute Class Update\n\n"
                        f"Your scheduled class was taken by a substitute today.\n\n"
                        f"📅 Date: {escape_html(today)}\n"
                        f"🏫 Class: {escape_html(target_class)}\n"
                        f"⏰ Period: {escape_html(period)}\n"
                        f"📘 Subject: {escape_html(subject_name)}\n"
                        f"👨‍🏫 Taken by: {escape_html(marked_teacher_name)}"
                    )
                    notifications_to_send.append({"chat_id": str(actual_teacher_chat_id), "message": msg_actual})
                
                # B) Message to Class Group (via Class Teacher)
                c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (target_class,))
                class_teacher_row = c.fetchone()
                if class_teacher_row and class_teacher_row[0]:
                    class_group_chat_id = class_teacher_row[0]
                    msg_class = (
                        f"👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>\n\n"
                        f"📢 Class Update\n\n"
                        f"📅 Date: {escape_html(today)}\n"
                        f"🏫 Class: {escape_html(target_class)}\n"
                        f"⏰ Period: {escape_html(period)}\n"
                        f"📘 Subject: {escape_html(subject_name)}\n\n"
                        f"Assigned Teacher: {escape_html(actual_teacher_name)}\n"
                        f"Substitute Teacher: {escape_html(marked_teacher_name)}"
                    )
                    # Check if actual teacher is same as class teacher to avoid dupe, though text is different so sending both might be okay. 
                    # But traditionally one person doesn't need 2 msgs.
                    if not actual_teacher_row or (actual_teacher_row and actual_teacher_row[0] != class_group_chat_id):
                        notifications_to_send.append({"chat_id": str(class_group_chat_id), "message": msg_class})

                # Fetch substitute teacher's normally assigned subject for this class
                c.execute("SELECT DISTINCT subject FROM timetable WHERE teacher_id = ? AND UPPER(class) = UPPER(?) LIMIT 1", (teacher_id, target_class))
                sub_subject_row = c.fetchone()
                sub_teacher_subject = sub_subject_row[0] if sub_subject_row and sub_subject_row[0] else "Not assigned for this class"

                # C) Message to Principal / Admin
                c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of)='PRINCIPAL' OR UPPER(name)='PRINCIPAL' LIMIT 1")
                principal_row = c.fetchone()
                if principal_row and principal_row[0]:
                    principal_chat_id = principal_row[0]
                    msg_principal = (
                        f"🏛️ <b>PRINCIPAL LEVEL NOTIFICATION</b>\n\n"
                        f"📄 Substitute Class Report\n\n"
                        f"Date: {escape_html(today)}\n"
                        f"Class: {escape_html(target_class)}\n"
                        f"Period: {escape_html(period)}\n"
                        f"Subject: {escape_html(subject_name)}\n\n"
                        f"Assigned Teacher: {escape_html(actual_teacher_name)}\n"
                        f"Substitute Teacher: {escape_html(marked_teacher_name)}\n"
                        f"Substitute’s Subject: {escape_html(sub_teacher_subject)}"
                    )
                    notifications_to_send.append({"chat_id": str(principal_chat_id), "message": msg_principal})

        # ========== SUBSTITUTE DETECTION - END ==========

        # Get all students in the target class
        c.execute("SELECT id, roll_no, name, parent_phone FROM students WHERE class=? ORDER BY roll_no", (target_class,))
        all_students_in_class = c.fetchall()

        if not all_students_in_class:
            conn.close()
            return f"❌ No students found in class {target_class}."

        # --- Determine active S/L status for all students in the class ---
        active_sl_status = {} # {student_id: 'S' or 'L'}
        for student_id, _, _, _ in all_students_in_class:
            c.execute("""
                SELECT status FROM attendance 
                WHERE student_id = ?
                ORDER BY date DESC, id DESC LIMIT 1
            """, (student_id,))
            latest_record = c.fetchone()
            if latest_record:
                ls_status = latest_record[0]
                if ls_status in ('S', 'L'):
                    active_sl_status[student_id] = ls_status


        absent_names = []
        sick_names = []
        leave_names = []
        present_names = []
        # notifications_to_send is already initialized in substitute block
        # principal_notifications is already initialized in substitute block
        
        students_processed_in_this_command = set() # To track rolls from the command

        for student_id, roll_no, student_name, parent_phone in all_students_in_class:
            final_status = 'P' # Default to Present

            # Priority 1: Explicitly marked Absent in the command
            if str(roll_no) in explicit_absent_rolls_in_command:
                final_status = 'A'
                absent_names.append(f"{student_name} ({roll_no})")
                explicit_absent_rolls_in_command.discard(str(roll_no)) # Remove to avoid re-processing

            # Priority 2: Active Sick/Leave status
            elif student_id in active_sl_status:
                final_status = active_sl_status[student_id]
                if final_status == 'S':
                    sick_names.append(f"{student_name} ({roll_no})")
                elif final_status == 'L':
                    leave_names.append(f"{student_name} ({roll_no})")
            
            # Priority 3: Otherwise, Present (default)
            else:
                present_names.append(f"{student_name} ({roll_no})")

            # Insert or Update period_attendance
            c.execute("""SELECT id FROM period_attendance 
                         WHERE student_id=? AND date=? AND period=? AND class=?""",
                      (student_id, today, period, target_class))
            existing_record = c.fetchone()

            if existing_record:
                c.execute("UPDATE period_attendance SET status=?, teacher_id=? WHERE id=?",
                          (final_status, teacher_id, existing_record[0]))
            else:
                c.execute("INSERT INTO period_attendance (date, class, period, student_id, status, teacher_id) VALUES (?, ?, ?, ?, ?, ?)",
                          (today, target_class, period, student_id, final_status, teacher_id))

            # Prepare notifications based on final_status
            if final_status == 'A' and parent_phone:
                notification_msg = (f"📚 Greetings! Your ward, <b>{escape_html(student_name)}</b> "
                                    f"(Roll: {escape_html(roll_no)}), was marked <b>absent</b> for <b>Period {escape_html(period)}</b> in <b>{escape_html(target_class)}</b> "
                                    f"today ({escape_html(today)}). Warm regards, MARKHINS Administration 🌟")
                notifications_to_send.append({"chat_id": str(parent_phone), "message": notification_msg})
                principal_notifications.append({
                    "student_name": student_name, "roll": roll_no, "student_class": target_class,
                    "status": "Absent", "period": period
                })
            elif final_status == 'S' and parent_phone:
                notification_msg = (f"🩺 Update: Your ward, <b>{escape_html(student_name)}</b> "
                                    f"(Roll: {escape_html(roll_no)}), has an active <b>Sick</b> for <b>Period {escape_html(period)}</b> today ({escape_html(today)}).")
                notifications_to_send.append({"chat_id": str(parent_phone), "message": notification_msg})
                principal_notifications.append({
                    "student_name": student_name, "roll": roll_no, "student_class": target_class,
                    "status": "Sick", "period": period
                })
            elif final_status == 'L' and parent_phone:
                notification_msg = (f"🏠 Update: Your ward, <b>{escape_html(student_name)}</b> "
                                    f"(Roll: {escape_html(roll_no)}), has an active <b>Leave</b> for <b>Period {escape_html(period)}</b> today ({escape_html(today)}).")
                notifications_to_send.append({"chat_id": str(parent_phone), "message": notification_msg})
                principal_notifications.append({
                    "student_name": student_name, "roll": roll_no, "student_class": target_class,
                    "status": "Leave", "period": period
                })

        # Handle any rolls in the command that were not found in the class
        for roll in explicit_absent_rolls_in_command:
            response += f"⚠️ Student with roll {roll} not found in class {target_class}. 😊\n"

        # Send consolidated Principal notification
        if principal_notifications:
            principal_phone = None
            c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of)='PRINCIPAL' OR UPPER(name)='PRINCIPAL' LIMIT 1")
            principal_record = c.fetchone()
            if principal_record:
                principal_phone = principal_record[0]
            if principal_phone and principal_phone != str(chat_id):
                principal_msg_lines = [f"📋 ATTENDANCE REPORT - MARKHINS BOT"]
                principal_msg_lines.append(f"Date: {escape_html(today)}")
                principal_msg_lines.append(f"Period: {escape_html(period)}")
                principal_msg_lines.append(f"Class: {escape_html(target_class)}")
                principal_msg_lines.append(f"Submitted by: {escape_html(teacher_name)}")
                principal_msg_lines.append(f"")
                
                if absent_names:
                    principal_msg_lines.append(f"ABSENT STUDENTS:")
                    for name in absent_names:
                        principal_msg_lines.append(f"• {escape_html(name)}")
                if sick_names:
                    principal_msg_lines.append(f"SICK STUDENTS:")
                    for name in sick_names:
                        principal_msg_lines.append(f"• {escape_html(name)}")
                if leave_names:
                    principal_msg_lines.append(f"ON LEAVE STUDENTS:")
                    for name in leave_names:
                        principal_msg_lines.append(f"• {escape_html(name)}")
                
                principal_msg_lines.append(f"")
                principal_msg_lines.append(f"Total Absentees (A+S+L): {len(absent_names) + len(sick_names) + len(leave_names)}")
                principal_msg_lines.append(f"Total Present: {len(present_names)}")
                principal_msg_lines.append(f"━━━━━━━━━━━━━━━━━━━━━")
                principal_msg_lines.append(f"MARKHINS Attendance System")
                send_whatsapp_message(principal_phone, "\n".join(principal_msg_lines))

        # Notify Class Teacher if different from sender
        c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (target_class,))
        ct_record = c.fetchone()
        if ct_record and ct_record[0] and ct_record[0] != str(chat_id):
            ct_chat_id = ct_record[0]
            ct_msg_lines = [f"📋 SUBSTITUTE ATTENDANCE REPORT" if is_substitute else f"📋 ATTENDANCE REPORT"]
            ct_msg_lines.append(f"Date: {escape_html(today)}")
            ct_msg_lines.append(f"Period: {escape_html(period)}")
            ct_msg_lines.append(f"Class: {escape_html(target_class)}")
            ct_msg_lines.append(f"Submitted by: {escape_html(teacher_name)}")
            ct_msg_lines.append(f"")
            
            if absent_names:
                ct_msg_lines.append(f"ABSENT STUDENTS:")
                for name in absent_names:
                    ct_msg_lines.append(f"• {escape_html(name)}")
            if sick_names:
                ct_msg_lines.append(f"SICK STUDENTS:")
                for name in sick_names:
                    ct_msg_lines.append(f"• {escape_html(name)}")
            if leave_names:
                ct_msg_lines.append(f"ON LEAVE STUDENTS:")
                for name in leave_names:
                    ct_msg_lines.append(f"• {escape_html(name)}")
            
            ct_msg_lines.append(f"")
            ct_msg_lines.append(f"Total Absentees: {len(absent_names) + len(sick_names) + len(leave_names)}")
            ct_msg_lines.append(f"Total Present: {len(present_names)}")
            ct_msg_lines.append(f"━━━━━━━━━━━━━━━━━━━━━")
            send_whatsapp_message(ct_chat_id, "\n".join(ct_msg_lines))

        # Send other notifications
        for notification in notifications_to_send:
            send_whatsapp_message(notification.get("chat_id") or notification.get("to"), notification.get("message") or notification.get("text"))

        conn.commit()
        
        response_parts = []
        response_parts.append(f"📝 <b>Period {escape_html(period)} Attendance</b> for <b>{escape_html(target_class)}</b> marked by {escape_html(teacher_name)}:")
        
        if absent_names:
            response_parts.append(f"\n❌ <b>Absent</b> ({len(absent_names)}):")
            response_parts.append("\n".join([f"• _{escape_html(n)}_" for n in absent_names]))
            
        if sick_names:
            response_parts.append(f"\n🛌🏼 <b>Sick</b> ({len(sick_names)}):")
            response_parts.append("\n".join([f"• _{escape_html(n)}_" for n in sick_names]))
            
        if leave_names:
            response_parts.append(f"\n🏠 <b>On Leave</b> ({len(leave_names)}):")
            response_parts.append("\n".join([f"• _{escape_html(n)}_" for n in leave_names]))

        if present_names:
             response_parts.append(f"\n✅ <b>Present</b> ({len(present_names)}):")
             if len(present_names) > 50:
                  truncated = present_names[:50]
                  response_parts.append("\n".join([f"• _{escape_html(n)}_" for n in truncated]))
                  response_parts.append(f"• ...and {len(present_names)-50} more")
             else:
                  response_parts.append("\n".join([f"• _{escape_html(n)}_" for n in present_names]))
        
        response = "\n".join(response_parts)
        
        # Add substitute notification to response
        if substitute_detected:
            response += "\n\n━━━━━━━━━━━━━━━━━━━━━"
            response += "\n🔄 <b>SUBSTITUTE CLASS</b>"
            response += "\n━━━━━━━━━━━━━━━━━━━━━"
            response += "\nThis period is not assigned to you in the timetable."
            response += "\nNotifications sent to:"
            response += "\n• Scheduled teacher"
            response += "\n• Principal"
            response += "\n• Class teacher"
       

    # ================================
    # ALL PRESENT COMMAND
    # Usage: "all present P1 BS3"
    # ================================
    elif cmd == "all" and len(parts) >= 3 and parts[1].lower() == "present":
        period_input = parts[2].upper()
        if not re.match(r"^P\d+$", period_input):
            conn.close()
            return "❌ Invalid format. Use: all present P1 BS3"

        period = period_input
        class_ = parts[3].upper() if len(parts) > 3 else None
        if not class_:
            conn.close()
            return "❌ Missing class name. Use: all present P1 BS3"
        
        # Rename class_ to target_class for consistency with regular marking flow
        target_class = class_
        
        # Check if attendance is already marked for this class + period + date
        c.execute("SELECT 1 FROM period_attendance WHERE class=? AND date=? AND period=? LIMIT 1", (target_class, today, period))
        if c.fetchone():
            conn.close()
            return f"❌ Attendance for {target_class} - {period} has already been marked for today ({today})."

        # ========== SUBSTITUTE DETECTION - START ==========
        # (Same logic as regular attendance marking)
        notifications_to_send = [] # Initialize here to capture substitute notifications
        principal_notifications = [] # Initialize here too

        # Detect if this teacher is substituting for another teacher's period
        current_date_obj = dt.strptime(today, "%Y-%m-%d")
        current_weekday = current_date_obj.weekday()
        
        c.execute("""
            SELECT t.id, t.name, tt.subject
            FROM timetable tt
            JOIN teachers t ON tt.teacher_id = t.id
            WHERE tt.class = ? AND tt.weekday = ? AND tt.period_label = ?
        """, (target_class, current_weekday, period))
        
        timetable_entry = c.fetchone()
        
        # Explicit substitute variable
        substitute_detected = False 
        
        if timetable_entry:
            scheduled_teacher_id, scheduled_teacher_name, scheduled_subject = timetable_entry
            
            # Check if marked teacher is different from scheduled teacher
            if str(scheduled_teacher_id) != str(teacher_id):
                substitute_detected = True
                marked_teacher_name = teacher_name
                actual_teacher_name = scheduled_teacher_name
                subject_name = scheduled_subject if scheduled_subject else "General"
                
                # Log Substitute in Database
                c.execute("""
                    INSERT INTO substitute_log
                    (date, class, period, subject, 
                     scheduled_teacher_id, substitute_teacher_id,
                     actual_teacher, substitute_teacher)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (today, target_class, period, subject_name, 
                      scheduled_teacher_id, teacher_id,
                      actual_teacher_name, marked_teacher_name))
                conn.commit()
                
                # Send Substitute Notifications
                # A) Message to Actual (Assigned) Teacher
                c.execute("SELECT telegram_chat_id FROM teachers WHERE id = ?", (scheduled_teacher_id,))
                actual_teacher_row = c.fetchone()
                if actual_teacher_row and actual_teacher_row[0]:
                    actual_teacher_chat_id = actual_teacher_row[0]
                    msg_actual = (
                        f"ℹ️ Substitute Class Update\n\n"
                        f"Your scheduled class was taken by a substitute today.\n\n"
                        f"📅 Date: {escape_html(today)}\n"
                        f"🏫 Class: {escape_html(target_class)}\n"
                        f"⏰ Period: {escape_html(period)}\n"
                        f"📘 Subject: {escape_html(subject_name)}\n"
                        f"👨‍🏫 Taken by: {escape_html(marked_teacher_name)}"
                    )
                    notifications_to_send.append({"chat_id": str(actual_teacher_chat_id), "message": msg_actual})
                
                # B) Message to Class Group (via Class Teacher)
                c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (target_class,))
                class_teacher_row = c.fetchone()
                if class_teacher_row and class_teacher_row[0]:
                    class_group_chat_id = class_teacher_row[0]
                    msg_class = (
                        f"👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>\n\n"
                        f"📢 Class Update\n\n"
                        f"📅 Date: {escape_html(today)}\n"
                        f"🏫 Class: {escape_html(target_class)}\n"
                        f"⏰ Period: {escape_html(period)}\n"
                        f"📘 Subject: {escape_html(subject_name)}\n\n"
                        f"Assigned Teacher: {escape_html(actual_teacher_name)}\n"
                        f"Substitute Teacher: {escape_html(marked_teacher_name)}"
                    )
                    # Check if actual teacher is same as class teacher to avoid dupe
                    if not actual_teacher_row or (actual_teacher_row and actual_teacher_row[0] != class_group_chat_id):
                        notifications_to_send.append({"chat_id": str(class_group_chat_id), "message": msg_class})

                # Fetch substitute teacher's normally assigned subject for this class
                c.execute("SELECT DISTINCT subject FROM timetable WHERE teacher_id = ? AND UPPER(class) = UPPER(?) LIMIT 1", (teacher_id, target_class))
                sub_subject_row = c.fetchone()
                sub_teacher_subject = sub_subject_row[0] if sub_subject_row and sub_subject_row[0] else "Not assigned for this class"

                # C) Message to Principal / Admin
                c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of)='PRINCIPAL' OR UPPER(name)='PRINCIPAL' LIMIT 1")
                principal_row = c.fetchone()
                if principal_row and principal_row[0]:
                    principal_chat_id = principal_row[0]
                    msg_principal = (
                        f"🏛️ <b>PRINCIPAL LEVEL NOTIFICATION</b>\n\n"
                        f"📄 Substitute Class Report\n\n"
                        f"Date: {escape_html(today)}\n"
                        f"Class: {escape_html(target_class)}\n"
                        f"Period: {escape_html(period)}\n"
                        f"Subject: {escape_html(subject_name)}\n\n"
                        f"Assigned Teacher: {escape_html(actual_teacher_name)}\n"
                        f"Substitute Teacher: {escape_html(marked_teacher_name)}\n"
                        f"Substitute’s Subject: {escape_html(sub_teacher_subject)}"
                    )
                    notifications_to_send.append({"chat_id": str(principal_chat_id), "message": msg_principal})

        # ========== SUBSTITUTE DETECTION - END ==========

        # ---------------------------------
        # Fetch all students of the class
        # ---------------------------------
        c.execute("SELECT id, roll_no, name, parent_phone FROM students WHERE class=? ORDER BY roll_no", (target_class,))
        all_students = c.fetchall()
        if not all_students:
            conn.close()
            return f"❌ No students found in class {target_class}."

        # ---------------------------------
        # Identify currently Sick or On Leave students
        # ---------------------------------
        active_excluded_ids = set()
        for student_id, _, _, _ in all_students:
            status = get_student_current_status(c, student_id)
            if status in ('S', 'L'):
                active_excluded_ids.add(student_id)

        # ---------------------------------
        # Mark all others as Present
        # ---------------------------------
        present_names, skipped_names, updated_names = [], [], []
        parent_notifications = []

        for student_id, roll_no, student_name, parent_phone in all_students:
            if student_id in active_excluded_ids:
                skipped_names.append(f"{student_name} ({roll_no})")
                continue

            c.execute("""
                SELECT id, status FROM period_attendance
                WHERE student_id=? AND date=? AND period=? AND class=?
            """, (student_id, today, period, target_class))
            existing = c.fetchone()

            if existing:
                rec_id, status = existing
                if status != "P":
                    c.execute("UPDATE period_attendance SET status='P', teacher_id=? WHERE id=?", (teacher_id, rec_id))
                    updated_names.append(f"{student_name} ({roll_no})")
            else:
                c.execute("""
                    INSERT INTO period_attendance (date, class, period, student_id, status, teacher_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (today, target_class, period, student_id, "P", teacher_id))
                present_names.append(f"{student_name} ({roll_no})")

            # Notify parents
            if parent_phone:
                msg = (f"📚 {student_name} (Roll {roll_no}) was marked <b>Present</b> "
                       f"for {period} today ({today}) in {target_class}.")
                parent_notifications.append({"to": parent_phone, "text": msg})

        conn.commit()

        # ---------------------------------
        # Build Response Summary
        # ---------------------------------
        lines = [f"✅ <b>ALL PRESENT</b> marked for <b>{escape_html(period)}</b> in <b>{escape_html(target_class)}</b>"]

        if skipped_names:
            lines.append(f"\n🏥 <b>Skipped (Sick/Leave)</b> ({len(skipped_names)}):")
            lines.append("\n".join([f"• _{escape_html(n)}_" for n in skipped_names]))

        total_marked_present = len(present_names) + len(updated_names)
        if total_marked_present > 0:
             lines.append(f"\n✅ <b>Marked Present</b> ({total_marked_present}):")
             all_marked = present_names + updated_names
             if len(all_marked) > 50:
                  truncated = all_marked[:50]
                  lines.append("\n".join([f"• _{escape_html(n)}_" for n in truncated]))
                  lines.append(f"• ...and {len(all_marked)-50} more")
             else:
                  lines.append("\n".join([f"• _{escape_html(n)}_" for n in all_marked]))
        else:
             lines.append("\n⚠️ No new students were marked present (everyone was already present?).")

        response = "\n".join(lines)
        
        # Add substitute notification to response
        if substitute_detected:
            response += "\n\n━━━━━━━━━━━━━━━━━━━━━"
            response += "\n🔄 <b>SUBSTITUTE CLASS</b>"
            response += "\n━━━━━━━━━━━━━━━━━━━━━"
            response += "\nThis period is not assigned to you in the timetable."
            response += "\nNotifications sent to:"
            response += "\n• Scheduled teacher"
            response += "\n• Principal"
            response += "\n• Class teacher"

        # ---------------------------------
        # Notify Class Teacher
        # ---------------------------------
        c.execute("SELECT telegram_chat_id, name FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (target_class,))
        class_teacher = c.fetchone()
        if class_teacher and class_teacher[0] and class_teacher[0] != str(chat_id):
            ct_phone, ct_name = class_teacher
            msg_ct = [
                "👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>",
                "🧾 <b>CLASS ATTENDANCE UPDATE - MARKHINS BOT</b>",
                f"Class: {escape_html(target_class)}",
                f"Period: {escape_html(period)}",
                f"Date: {escape_html(today)}",
                f"Updated by: {escape_html(teacher_name)}",
                "",
                f"✅ {len(present_names) + len(updated_names)} Students Marked Present",
                f"🏥 {len(skipped_names)} Skipped (Sick/Leave)",
                "",
                "━━━━━━━━━━━━━━━━━━━━━",
                "MARKHINS Attendance System"
            ]
            send_whatsapp_message(ct_phone, "\n".join(msg_ct))

        # ---------------------------------
        # Notify Principal
        # ---------------------------------
        c.execute("""
            SELECT telegram_chat_id FROM teachers
            WHERE UPPER(class_teacher_of)='PRINCIPAL'
               OR UPPER(name)='PRINCIPAL'
            LIMIT 1
        """)
        principal_record = c.fetchone()
        if principal_record:
            principal_phone = principal_record[0]
            msg_principal = [
                "🏛️ <b>PRINCIPAL LEVEL NOTIFICATION</b>",
                "📊 <b>ALL PRESENT SUMMARY - MARKHINS BOT</b>",
                f"Class: {escape_html(target_class)}",
                f"Period: {escape_html(period)}",
                f"Date: {escape_html(today)}",
                f"Updated by: {escape_html(teacher_name)}",
                "",
                f"✅ Present: {len(present_names) + len(updated_names)}",
                f"🏥 Sick/Leave: {len(skipped_names)}",
                "",
                "━━━━━━━━━━━━━━━━━━━━━",
                "MARKHINS Attendance System"
            ]
            send_whatsapp_message(principal_phone, "\n".join(msg_principal))

        # ---------------------------------
        # Send Substitute Notifications
        # ---------------------------------
        for notification in notifications_to_send:
            send_whatsapp_message(notification.get("chat_id") or notification.get("to"), notification.get("message") or notification.get("text"))
        
        # ---------------------------------
        # Send Parent Notifications
        # ---------------------------------
        for note in parent_notifications:
            send_whatsapp_message(note.get("chat_id") or note.get("to"), note.get("message") or note.get("text"))


    # ================================
    # Sick Marking (Enhanced)
    # ================================
    elif cmd == "s":
        rolls = re.findall(r"\d+", " ".join(parts[1:]))
        sick_names = []
        notifications_to_send = []
        principal_notifications = []
        unauthorized_students = []
        principal_phone = None

        for roll in rolls:
            c.execute("SELECT id, name, class, parent_phone FROM students WHERE roll_no=?", (roll,))
            student = c.fetchone()
            if not student:
                response += f"⚠️ Student with roll {roll} not found.\n"
                continue

            student_id, student_name, student_class, parent_phone = student

            if not can_manage_health_for_class(class_teacher_of, student_class, teacher_name, teacher_id):
                unauthorized_students.append(f"{student_name} ({roll}) from {student_class}")
                continue

            # FETCH LATEST STATUS RECORD
            c.execute("""
                SELECT a.status, t.name, a.date
                FROM attendance a
                LEFT JOIN teachers t ON a.marked_by = t.id
                WHERE a.student_id = ?
                ORDER BY a.date DESC, a.id DESC
                LIMIT 1
            """, (student_id,))
            latest_record = c.fetchone()
            
            if latest_record:
                latest_status, latest_marked_by, latest_date = latest_record
                if not latest_marked_by: latest_marked_by = "Admin"
                try:
                    dt_obj = dt.strptime(latest_date, "%Y-%m-%d")
                    latest_date_display = dt_obj.strftime("%d.%m.%Y")
                except:
                    latest_date_display = latest_date
            else:
                latest_status, latest_marked_by, latest_date_display = "Normal", "System", "N/A"

            # Case A Validation Logic
            status_map = {'S': 'SICK', 'L': 'ON LEAVE', 'C': 'RECOVERED', 'R': 'RETURNED', 'Normal': 'NORMAL'}
            current_desc = status_map.get(latest_status, latest_status)

            if latest_status == 'S':
                response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                            f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                            f"👤 Marked by: {latest_marked_by}\n"
                            f"📅 Date: {latest_date_display}\n\n"
                            f"🛑 You cannot mark Sick while the student is already Sick.\n\n")
                continue

            if latest_status == 'L':
                response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                            f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                            f"👤 Marked by: {latest_marked_by}\n"
                            f"📅 Date: {latest_date_display}\n\n"
                            f"🛑 You cannot mark Sick while the student is On Leave.\n\n"
                            f"➡️ Please mark \"Return\" first before marking Sick.\n\n")
                continue

            # If Normal or C or R: Allow Sick insertion
            c.execute("INSERT INTO attendance (date, class, period, student_id, status, marked_by) VALUES (?, ?, ?, ?, ?, ?)",
                      (today, student_class, "-", student_id, "S", teacher_id))
            sick_names.append(f"{student_name} ({student_class})")

            # Notify parent
            if parent_phone:
                msg = (f"🩺 {escape_html(student_name)} (Roll: {escape_html(roll)}) marked Sick today ({escape_html(today)}) by {escape_html(teacher_name)}.")
                notifications_to_send.append({"to": parent_phone, "text": msg})

            # Notify class teacher if different
            c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (student_class,))
            class_teacher = c.fetchone()
            if class_teacher and class_teacher[0] and class_teacher[0] != sender:
                notifications_to_send.append({
                    "to": class_teacher[0],
                    "text": f"👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>\n\n🩺 {escape_html(teacher_name)} marked {escape_html(student_name)} (Roll {escape_html(roll)}) Sick in {escape_html(student_class)}."
                })

            principal_notifications.append({
                "student_name": student_name,
                "roll": roll,
                "student_class": student_class,
                "status": "Sick"
            })

        # Unauthorized feedback
        if unauthorized_students:
            if class_teacher_of:
                response += f"❌ You are class teacher of {class_teacher_of}. Cannot mark sick for: {', '.join(unauthorized_students)}\n"
            else:
                response += f"❌ You are not assigned as class teacher. Cannot mark sick for: {', '.join(unauthorized_students)}\n"

        # Notify principal (same format)
        if principal_notifications:
            c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of)='PRINCIPAL' OR UPPER(name)='PRINCIPAL'")
            principal = c.fetchone()
            if principal:
                principal_phone = principal[0]
            if principal_phone and str(principal_phone) != str(chat_id):
                msg_lines = [
                    "🏛️ <b>PRINCIPAL LEVEL NOTIFICATION</b>",
                    "🩺 HEALTH UPDATE - MARKHINS BOT",
                    f"Date: {escape_html(today)}",
                    f"Submitted by: {escape_html(teacher_name)}",
                    "",
                    "STUDENTS MARKED SICK:"
                ]
                for s in principal_notifications:
                    msg_lines.append(f"• {escape_html(s['student_name'])} ({escape_html(s['roll'])}) - Class {escape_html(s['student_class'])}")
                msg_lines.append("")
                msg_lines.append(f"Total Sick: {len(principal_notifications)}")
                msg_lines.append("━━━━━━━━━━━━━━━━━━━━━")
                msg_lines.append("MARKHINS Attendance System")
                send_whatsapp_message(principal_phone, "\n".join(msg_lines))

        # Send parent/class teacher notifications
        for n in notifications_to_send:
            send_whatsapp_message(n.get("chat_id") or n.get("to"), n.get("message") or n.get("text"))

        conn.commit()
        if sick_names:
            success_msg = f"✅ <b>Health Status Updated!</b>\n\n📋 Students Marked Sick: {', '.join(sick_names)}."
            if response.strip():
                response = success_msg + "\n\n" + "<b>Notifications/Warnings:</b>\n" + response
            else:
                response = success_msg
        elif not unauthorized_students and not response.strip():
            response = "⚠️ No valid students found to mark as sick."


    # ================================
    # Cure Marking
    # ================================
    elif cmd == "c":
        rolls = re.findall(r"\d+", " ".join(parts[1:]))
        cured_names = []
        notifications_to_send = []
        principal_notifications = []
        principal_phone = None
        unauthorized_students = []

        for roll in rolls:
            c.execute("SELECT id, name, class, parent_phone FROM students WHERE roll_no=?", (roll,))
            student = c.fetchone()
            if student:
                student_id, student_name, student_class, parent_phone = student

                if not can_manage_health_for_class(class_teacher_of, student_class, teacher_name, teacher_id):
                    unauthorized_students.append(f"{student_name} ({roll}) from {student_class}")
                    continue

                # FETCH LATEST STATUS RECORD
                c.execute("""
                    SELECT a.status, t.name, a.date
                    FROM attendance a
                    LEFT JOIN teachers t ON a.marked_by = t.id
                    WHERE a.student_id = ?
                    ORDER BY a.date DESC, a.id DESC
                    LIMIT 1
                """, (student_id,))
                latest_record = c.fetchone()
                
                if latest_record:
                    latest_status, latest_marked_by, latest_date = latest_record
                    if not latest_marked_by: latest_marked_by = "Admin"
                    try:
                        dt_obj = dt.strptime(latest_date, "%Y-%m-%d")
                        latest_date_display = dt_obj.strftime("%d.%m.%Y")
                    except:
                        latest_date_display = latest_date
                else:
                    latest_status, latest_marked_by, latest_date_display = "Normal", "System", "N/A"

                # Case C & E Logic
                status_map = {'S': 'SICK', 'L': 'ON LEAVE', 'C': 'RECOVERED', 'R': 'RETURNED', 'Normal': 'NORMAL'}
                current_desc = status_map.get(latest_status, latest_status)

                if latest_status == 'C':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Cure while the student is already marked as Recovered.\n\n")
                    continue

                if latest_status == 'L':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Cure while the student is On Leave.\n\n"
                                f"➡️ Please mark \"Return\" first.\n\n")
                    continue

                if latest_status != 'S':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Cure. Student is not currently Sick.\n\n")
                    continue
                    
                # If latest_status == 'S', Allow insertion of 'C'.
                c.execute("INSERT INTO attendance (date, class, period, student_id, status, marked_by) VALUES (?, ?, ?, ?, ?, ?)",
                          (today, student_class, "-", student_id, "C", teacher_id))
                cured_names.append(f"{student_name} ({student_class})")

                # Notify Parent
                if parent_phone:
                    notification_msg = (f" Wonderful news! <b>{escape_html(student_name)}</b> "
                                         f"(Roll: {escape_html(roll)}) has been marked as <b>recovered</b> today ({escape_html(today)}) by {escape_html(teacher_name)}. "
                                         f"So glad they are feeling better! 😊")
                    notifications_to_send.append({"chat_id": str(parent_phone), "message": notification_msg})

                # Notify Class Teacher
                c.execute("SELECT telegram_chat_id, name FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (student_class,))
                class_teacher = c.fetchone()
                if class_teacher and class_teacher[0] and class_teacher[0] != sender:
                    ct_phone, ct_name = class_teacher
                    msg_to_ct = (f"👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>\n\n"
                                 f"🧑🏻‍⚕️ {escape_html(teacher_name)} has marked <b>{escape_html(student_name)}</b> "
                                 f"(Roll: {escape_html(roll)}) as <b>cured</b> in class <b>{escape_html(student_class)}</b> today. "
                                 f"Just keeping you in the loop! 👍")
                    notifications_to_send.append({"to": ct_phone, "text": msg_to_ct})

                # For Principal
                principal_notifications.append({
                    "student_name": student_name,
                    "roll": roll,
                    "student_class": student_class,
                    "status": "cured"
                })

            else:
                response += f"⚠️ Student with roll {roll} not found. 😊\n"

        # Unauthorized feedback
        if unauthorized_students:
            if class_teacher_of:
                response += f"❌ You are class teacher of {class_teacher_of} only. You cannot mark cured for: {', '.join(unauthorized_students)}\n"
            else:
                response += f"❌ You are not assigned as a class teacher. You cannot mark cured for: {', '.join(unauthorized_students)}\n"

        # Send Principal summary
        if principal_notifications:
            if not principal_phone:
                c.execute("SELECT telegram_chat_id FROM teachers WHERE UPPER(class_teacher_of)='PRINCIPAL' OR UPPER(name)='PRINCIPAL'")
                principal_record = c.fetchone()
                if principal_record:
                    principal_phone = principal_record[0]
            if principal_phone and str(principal_phone) != str(chat_id):
                principal_msg_lines = [f"🏛️ <b>PRINCIPAL LEVEL NOTIFICATION</b>"]
                principal_msg_lines.append(f"✅ RECOVERY UPDATE - MARKHINS BOT")
                principal_msg_lines.append(f"Date: {escape_html(today)}")
                principal_msg_lines.append(f"Submitted by: {escape_html(teacher_name)}")
                principal_msg_lines.append(f"")
                principal_msg_lines.append(f"STUDENTS RECOVERED:")
                for item in principal_notifications:
                    principal_msg_lines.append(f"• {escape_html(item['student_name'])} (Roll: {escape_html(item['roll'])}) - Class {escape_html(item['student_class'])}")
                principal_msg_lines.append(f"")
                principal_msg_lines.append(f"Total Students Recovered: {len(principal_notifications)}")
                principal_msg_lines.append(f"Students are now healthy and cleared to attend classes.")
                principal_msg_lines.append(f"━━━━━━━━━━━━━━━━━━━━━")
                principal_msg_lines.append(f"MARKHINS Attendance System")
                send_whatsapp_message(principal_phone, "\n".join(principal_msg_lines))

        # Send other notifications
        for notification in notifications_to_send:
            send_whatsapp_message(notification.get("chat_id") or notification.get("to"), notification.get("message") or notification.get("text"))

        # Commit the cure records to database
        conn.commit()

        if cured_names:
            success_msg = f"✅ <b>Health Status Updated!</b>\n\n📋 Students Marked Recovered: {', '.join(cured_names)}."
            if response.strip():
                response = success_msg + "\n\n" + "<b>Notifications/Warnings:</b>\n" + response
            else:
                response = success_msg
        elif not unauthorized_students and not response.strip():
            response = "⚠️ No valid students found to mark as cured."
    # ===============================
    # LEAVE MARKING
    # ===============================
    elif cmd == "l":
        rolls = re.findall(r"\d+", " ".join(parts[1:]))

        leave_names = []
        unauthorized_students = []
        notifications_to_send = []
        principal_notifications = []
        principal_phone = None

        for roll in rolls:
            c.execute("SELECT id, name, class, parent_phone FROM students WHERE roll_no=?", (roll,))
            student = c.fetchone()
            if student:
                student_id, student_name, student_class, parent_phone = student

                if not can_manage_health_for_class(class_teacher_of, student_class, teacher_name, teacher_id):
                    unauthorized_students.append(f"{student_name} ({roll}) from {student_class}")
                    continue

                # FETCH LATEST STATUS RECORD
                c.execute("""
                    SELECT a.status, t.name, a.date
                    FROM attendance a
                    LEFT JOIN teachers t ON a.marked_by = t.id
                    WHERE a.student_id = ?
                    ORDER BY a.date DESC, a.id DESC
                    LIMIT 1
                """, (student_id,))
                latest_record = c.fetchone()
                
                if latest_record:
                    latest_status, latest_marked_by, latest_date = latest_record
                    if not latest_marked_by: latest_marked_by = "Admin"
                    try:
                        dt_obj = dt.strptime(latest_date, "%Y-%m-%d")
                        latest_date_display = dt_obj.strftime("%d.%m.%Y")
                    except:
                        latest_date_display = latest_date
                else:
                    latest_status, latest_marked_by, latest_date_display = "Normal", "System", "N/A"

                # Case B Logic
                status_map = {'S': 'SICK', 'L': 'ON LEAVE', 'C': 'RECOVERED', 'R': 'RETURNED', 'Normal': 'NORMAL'}
                current_desc = status_map.get(latest_status, latest_status)

                if latest_status == 'L':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Leave while the student is already On Leave.\n\n")
                    continue

                if latest_status == 'S':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Leave while the student is Sick.\n\n"
                                f"➡️ Please mark \"Cure\" first before marking Leave.\n\n")
                    continue

                # If Normal or C or R: Allow Leave insertion
                c.execute("""INSERT INTO attendance (date, class, period, student_id, status, marked_by) 
                             VALUES (?, ?, ?, ?, ?, ?)""",
                          (today, student_class, "-", student_id, "L", teacher_id))
                leave_names.append(f"{student_name} ({student_class})")

                # Parent notification
                if parent_phone:
                    msg = (f"🏠 {escape_html(student_name)} (Roll {escape_html(roll)}) marked <b>On Leave</b> today ({escape_html(today)}) "
                           f"by {escape_html(teacher_name)}. Please confirm return when back to class.")
                    notifications_to_send.append({"to": parent_phone, "text": msg})

                # Notify class teacher
                c.execute("SELECT telegram_chat_id, name FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (student_class,))
                class_teacher = c.fetchone()
                if class_teacher and class_teacher[0] and class_teacher[0] != sender:
                    ct_phone, ct_name = class_teacher
                    msg_to_ct = (f"👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>\n\n"
                                 f"🏠 {escape_html(teacher_name)} marked <b>{escape_html(student_name)}</b> (Roll {escape_html(roll)}) "
                                 f"as <b>On Leave</b> in your class {escape_html(student_class)}.")
                    notifications_to_send.append({"to": ct_phone, "text": msg_to_ct})

                principal_notifications.append(
                    {"student_name": student_name, "roll": roll, "student_class": student_class}
                )

            else:
                response += f"⚠️ Student with roll {roll} not found.\n"

        # Unauthorized feedback
        if unauthorized_students:
            if class_teacher_of:
                response += f"❌ You are class teacher of {class_teacher_of}. Cannot mark leave for: {', '.join(unauthorized_students)}\n"
            else:
                response += f"❌ You are not assigned as a class teacher. Cannot mark leave for: {', '.join(unauthorized_students)}\n"

        # Send Principal summary
        if principal_notifications:
            if not principal_phone:
                # Try multiple possible field names / case variants for principal
                c.execute("""
                    SELECT telegram_chat_id 
                    FROM teachers 
                    WHERE UPPER(class_teacher_of)='PRINCIPAL' 
                    OR UPPER(name)='PRINCIPAL'
                    LIMIT 1
                """)
                principal_record = c.fetchone()
                if principal_record:
                    principal_phone = principal_record[0]

            if principal_phone and str(principal_phone) != str(chat_id):
                principal_msg_lines = [f"�️ <b>PRINCIPAL LEVEL NOTIFICATION</b>"]
                principal_msg_lines.append(f"🏠 LEAVE UPDATE - MARKHINS BOT")
                principal_msg_lines.append(f"Date: {escape_html(today)}")
                principal_msg_lines.append(f"Submitted by: {escape_html(teacher_name)}")
                principal_msg_lines.append(f"")
                principal_msg_lines.append(f"STUDENTS MARKED ON LEAVE:")
                for item in principal_notifications:
                    principal_msg_lines.append(f"• {escape_html(item['student_name'])} (Roll: {escape_html(item['roll'])}) - Class {escape_html(item['student_class'])}")
                principal_msg_lines.append(f"")
                principal_msg_lines.append(f"Total Leave Students: {len(principal_notifications)}")
                principal_msg_lines.append(f"━━━━━━━━━━━━━━━━━━━━━")
                principal_msg_lines.append(f"MARKHINS Attendance System")
                send_whatsapp_message(principal_phone, "\n".join(principal_msg_lines))

        # Send other notifications
        for notification in notifications_to_send:
            send_whatsapp_message(notification.get("chat_id") or notification.get("to"), notification.get("message") or notification.get("text"))

        # Commit leave records to database
        conn.commit()

        if leave_names:
            success_msg = f"✅ <b>Health Status Updated!</b>\n\n📋 Students Marked On Leave: {', '.join(leave_names)}."
            if response.strip():
                response = success_msg + "\n\n" + "<b>Notifications/Warnings:</b>\n" + response
            else:
                response = success_msg
        elif not unauthorized_students and not response.strip():
            response = "⚠️ No valid students found to mark as on leave."

    # ===============================
    # RETURN MARKING (from Leave)
    # ===============================
    elif cmd == "r":
        rolls = re.findall(r"\d+", " ".join(parts[1:]))
        returned_names = []
        notifications_to_send = []
        principal_notifications = []
        principal_phone = None
        unauthorized_students = []
        
        for roll in rolls:
            c.execute("SELECT id, name, class, parent_phone FROM students WHERE roll_no=?", (roll,))
            student = c.fetchone()
            if student:
                student_id, student_name, student_class, parent_phone = student
                
                if not can_manage_health_for_class(class_teacher_of, student_class, teacher_name, teacher_id):
                    unauthorized_students.append(f"{student_name} ({roll}) from {student_class}")
                    continue

                # FETCH LATEST STATUS RECORD
                c.execute("""
                    SELECT a.status, t.name, a.date
                    FROM attendance a
                    LEFT JOIN teachers t ON a.marked_by = t.id
                    WHERE a.student_id = ?
                    ORDER BY a.date DESC, a.id DESC
                    LIMIT 1
                """, (student_id,))
                latest_record = c.fetchone()
                
                if latest_record:
                    latest_status, latest_marked_by, latest_date = latest_record
                    if not latest_marked_by: latest_marked_by = "Admin"
                    try:
                        dt_obj = dt.strptime(latest_date, "%Y-%m-%d")
                        latest_date_display = dt_obj.strftime("%d.%m.%Y")
                    except:
                        latest_date_display = latest_date
                else:
                    latest_status, latest_marked_by, latest_date_display = "Normal", "System", "N/A"

                # Case D & E Logic
                status_map = {'S': 'SICK', 'L': 'ON LEAVE', 'C': 'RECOVERED', 'R': 'RETURNED', 'Normal': 'NORMAL'}
                current_desc = status_map.get(latest_status, latest_status)

                if latest_status == 'R':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Return while the student is already marked as Returned.\n\n")
                    continue

                if latest_status == 'S':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Return while the student is Sick.\n\n"
                                f"➡️ Please mark \"Cure\" first.\n\n")
                    continue

                if latest_status != 'L':
                    response += (f"🚫❌ ACTION BLOCKED ❌🚫\n\n"
                                f"🔴 {student_name} ({roll}) is currently marked as {current_desc}\n"
                                f"👤 Marked by: {latest_marked_by}\n"
                                f"📅 Date: {latest_date_display}\n\n"
                                f"🛑 You cannot mark Return for {student_name} ({roll}). Student is not currently On Leave.\n\n")
                    continue
                    
                # If latest_status == 'L', Allow insertion of 'R'.
                c.execute("""INSERT INTO attendance (date, class, period, student_id, status, marked_by) 
                             VALUES (?, ?, ?, ?, ?, ?)""",
                          (today, student_class, "-", student_id, "R", teacher_id))
                returned_names.append(f"{student_name} ({student_class})")
                
                # Notify Parent
                if parent_phone:
                    notification_msg = (f"🎉 Great news! <b>{escape_html(student_name)}</b> "
                                        f"(Roll: {escape_html(roll)}) has been marked as <b>returned</b> today ({escape_html(today)}) by {escape_html(teacher_name)}. "
                                        f"Welcome back! 😊")
                    notifications_to_send.append({"chat_id": str(parent_phone), "message": notification_msg})

                # Notify Class Teacher
                c.execute("SELECT telegram_chat_id, name FROM teachers WHERE UPPER(class_teacher_of) = UPPER(?)", (student_class,))
                class_teacher = c.fetchone()
                if class_teacher and class_teacher[0] and class_teacher[0] != sender:
                    ct_phone, ct_name = class_teacher
                    msg_to_ct = (f"👨‍🏫 <b>CLASS TEACHER LEVEL NOTIFICATION</b>\n\n"
                                 f"🎉 {escape_html(teacher_name)} has marked <b>{escape_html(student_name)}</b> "
                                 f"(Roll: {escape_html(roll)}) as <b>returned</b> in your class "
                                 f"<b>{escape_html(student_class)}</b> today. "
                                 f"Just keeping you in the loop! 👍")
                    notifications_to_send.append({"to": ct_phone, "text": msg_to_ct})

                # For Principal
                principal_notifications.append({
                    "student_name": student_name,
                    "roll": roll,
                    "student_class": student_class,
                    "status": "returned"
                })
            else:
                response += f"⚠️ Student with roll {roll} not found.\n"

        # Unauthorized feedback
        if unauthorized_students:
            if class_teacher_of:
                response += f"❌ You are class teacher of {class_teacher_of}. Cannot mark returned for: {', '.join(unauthorized_students)}\n"
            else:
                response += f"❌ You are not assigned as a class teacher. Cannot mark returned for: {', '.join(unauthorized_students)}\n"

        # Send Principal summary
        if principal_notifications:
            if not principal_phone:
                c.execute("""
                    SELECT telegram_chat_id 
                    FROM teachers 
                    WHERE UPPER(class_teacher_of)='PRINCIPAL' 
                    OR UPPER(name)='PRINCIPAL'
                    LIMIT 1
                """)
                principal_record = c.fetchone()
                if principal_record:
                    principal_phone = principal_record[0]
            if principal_phone and str(principal_phone) != str(chat_id):
                principal_msg_lines = [f"�️ <b>PRINCIPAL LEVEL NOTIFICATION</b>"]
                principal_msg_lines.append(f"🎉 RETURN UPDATE - MARKHINS BOT")
                principal_msg_lines.append(f"Date: {escape_html(today)}")
                principal_msg_lines.append(f"Submitted by: {escape_html(teacher_name)}")
                principal_msg_lines.append(f"")
                principal_msg_lines.append(f"STUDENTS RETURNED:")
                for item in principal_notifications:
                    principal_msg_lines.append(f"• {escape_html(item['student_name'])} (Roll: {escape_html(item['roll'])}) - Class {escape_html(item['student_class'])}")
                principal_msg_lines.append(f"")
                principal_msg_lines.append(f"Total Students Returned: {len(principal_notifications)}")
                principal_msg_lines.append(f"Students are back and ready to learn!")
                principal_msg_lines.append(f"━━━━━━━━━━━━━━━━━━━━━")
                principal_msg_lines.append(f"MARKHINS Attendance System")
                send_whatsapp_message(principal_phone, "\n".join(principal_msg_lines))

        # Send other notifications
        for notification in notifications_to_send:
            send_whatsapp_message(notification.get("chat_id") or notification.get("to"), notification.get("message") or notification.get("text"))

        # Commit and notify
        conn.commit()

        if returned_names:
            success_msg = f"✅ <b>Health Status Updated!</b>\n\n📋 Students Marked Returned: {', '.join(returned_names)}."
            if response.strip():
                response = success_msg + "\n\n" + "<b>Notifications/Warnings:</b>\n" + response
            else:
                response = success_msg
        elif not unauthorized_students and not response.strip():
            response = "⚠️ No valid students found to mark as returned."

            # === Notify Principal ===
            c.execute("""
                SELECT telegram_chat_id 
                FROM teachers 
                WHERE UPPER(class_teacher_of)='PRINCIPAL' 
                   OR UPPER(name)='PRINCIPAL' 
                LIMIT 1
            """)
            principal_record = c.fetchone()
            if principal_record:
                principal_phone = principal_record[0]
                principal_msg = [
                    "🏫 RETURN UPDATE - MARKHINS BOT",
                    f"Date: {today}",
                    f"Submitted by: {teacher_name}",
                    "",
                    f"STUDENTS MARKED RETURNED:",
                ]
                for name in returned_names:
                    principal_msg.append(f"• {name}")
                principal_msg.append("")
                principal_msg.append(f"Total Returned: {len(returned_names)}")
                principal_msg.append("━━━━━━━━━━━━━━━━━━━━━")
                principal_msg.append("MARKHINS Attendance System")

                send_whatsapp_message(principal_phone, "\n".join(principal_msg))
        elif not response.strip():
            response = "⚠️ No valid students found to mark as returned."

    # ================================
    # Confirm Attendance (Y) - Enhanced
    # ================================
    elif cmd == "y" or cmd == "Y":
        response = "✅ Attendance confirmed."

        # Find last period marked by this teacher (any status - A or P)
        c.execute("""SELECT pa.class, pa.period
                     FROM period_attendance pa
                     WHERE pa.teacher_id=? AND pa.date=?
                     ORDER BY pa.id DESC LIMIT 1""", (teacher_id, today))
        last_marked = c.fetchone()

        if last_marked:
            summary_class, summary_period = last_marked
            summary_msg = get_period_status_summary(c, summary_class, summary_period, today, teacher_name)
            send_whatsapp_message(sender, summary_msg)
        # Else: Just confirm, no period to summarize

    # ================================
    # Cancel Last Marking (B)
    # ================================
    elif cmd == "b" or cmd == "B":
        # Delete period_attendance records for today by this teacher
        c.execute("DELETE FROM period_attendance WHERE teacher_id=? AND date=?", (teacher_id, today))
        # Delete attendance records for S/L/R/C by this teacher
        c.execute("DELETE FROM attendance WHERE student_id IN (SELECT id FROM students WHERE class IN (SELECT class_teacher_of FROM teachers WHERE id=?)) AND date=?",
                  (teacher_id, today))
        # Also delete any direct matches (in case teacher marked outside class_teacher_of)
        c.execute("DELETE FROM attendance WHERE teacher_id=? AND date=?", (teacher_id, today))
        conn.commit()
        response = "⏪ Last marking cancelled."

    # ===============================
    # HELPER COMMANDS FOR DYNAMIC MENUS
    # ===============================
    elif cmd == ".get_dates":
        # Get distinct dates from period_attendance in last 30 days
        c.execute("""
            SELECT DISTINCT date FROM period_attendance 
            WHERE date >= date('now', '-30 days') 
            ORDER BY date DESC
        """)
        dates = [row[0] for row in c.fetchall()]
        response = json.dumps(dates)

    elif cmd == ".get_classes":
        if len(parts) < 2:
            response = "[]"
        else:
            q_date = parts[1]
            c.execute("""
                SELECT DISTINCT class FROM period_attendance 
                WHERE date = ? 
                ORDER BY class
            """, (q_date,))
            classes = [row[0] for row in c.fetchall()]
            response = json.dumps(classes)

    elif cmd == ".get_periods":
        if len(parts) < 3:
            response = "[]"
        else:
            q_date = parts[1]
            q_class = parts[2]
            c.execute("""
                SELECT DISTINCT period FROM period_attendance 
                WHERE date = ? AND class = ?
                ORDER BY period
            """, (q_date, q_class))
            periods = [row[0] for row in c.fetchall()]
            def period_sort_key(p):
                try:
                    return int(p[1:])
                except:
                    return 99
            periods.sort(key=period_sort_key)
            response = json.dumps(periods)

    elif cmd == ".get_subjects":
        if len(parts) < 2:
            response = "[]"
        else:
            q_class = parts[1]
            try:
                # FIXED: Fetch ONLY subjects that THIS teacher teaches from the timetable
                # This removes old test subjects and subjects from other teachers
                
                # Get all subjects this teacher teaches (from timetable, across all classes)
                c.execute("""
                    SELECT DISTINCT subject 
                    FROM timetable 
                    WHERE teacher_id = ? AND subject != '' AND subject IS NOT NULL
                    ORDER BY subject
                """, (teacher_id,))
                subjects = [row[0] for row in c.fetchall()]
                
                # Return the clean list (or empty list if teacher has no subjects in timetable)
                response = json.dumps(subjects)
            except sqlite3.OperationalError:
                # If table doesn't exist yet
                response = "[]"

    # ===============================
    # .PERIOD_REPORT COMMAND
    # Usage: .period_report <DATE> <CLASS> <PERIOD>
    # ===============================
    elif cmd == ".period_report":
        if len(parts) < 4:
            response = "⚠️ Usage: .period_report <DATE> <CLASS> <PERIOD>"
        else:
            report_date = parts[1]
            report_class = parts[2]
            report_period = parts[3]
            
            # Verify date format
            try:
                dt.strptime(report_date, "%Y-%m-%d")
            except ValueError:
                conn.close()
                return "❌ Invalid date format. Use YYYY-MM-DD."

            # Find who marked it
            c.execute("""
                SELECT t.name 
                FROM period_attendance pa
                JOIN teachers t ON pa.teacher_id = t.id
                WHERE pa.date=? AND pa.class=? AND pa.period=?
                LIMIT 1
            """, (report_date, report_class, report_period))
            marker = c.fetchone()
            marker_name = marker[0] if marker else "Unknown/System"
            
            # Use the helper function
            response = get_period_status_summary(c, report_class, report_period, report_date, marker_name)
            
            if "No students found" in response:
                 response = f"⚠️ No data found for {report_class} - {report_period} on {report_date}."

    # ================================
    # Query Commands
    # ================================
    # ================================
    # Query Commands - Enhanced Period Status (Features 1 & 2)
    # ================================
    elif cmd == ".list":
        if len(parts) < 3:
            conn.close()
            return "⚠️ Format: .list p1 BS2"
        period = parts[1].upper()
        target_class = parts[2].upper()
        
        # 1. Check if record exists
        c.execute("""
            SELECT t.name
            FROM period_attendance pa
            JOIN teachers t ON pa.teacher_id = t.id
            WHERE pa.date=? AND pa.class=? AND pa.period=?
            LIMIT 1
        """, (today, target_class, period))
        att_record = c.fetchone()
        
        if att_record:
            marker_name = att_record[0]
            
            # Fetch stored statuses from period_attendance
            c.execute("""
                SELECT s.name, s.roll_no, pa.status
                FROM period_attendance pa
                JOIN students s ON pa.student_id = s.id
                WHERE pa.date=? AND pa.class=? AND pa.period=? AND pa.status != 'P'
                ORDER BY s.roll_no
            """, (today, target_class, period))
            non_present = c.fetchall()
            
            absent_list = [f"{escape_html(r[0])} ({r[1]})" for r in non_present if r[2] == 'A']
            sick_list = [f"{escape_html(r[0])} ({r[1]})" for r in non_present if r[2] == 'S']
            leave_list = [f"{escape_html(r[0])} ({r[1]})" for r in non_present if r[2] == 'L']

            # Build Formatted Response (Read-only Report)
            res = [f"📘 <b>Class {escape_html(target_class)} — Period {escape_html(period)}</b>\n"]
            res.append("Status: Attendance Recorded")
            res.append(f"Marked by: {escape_html(marker_name)}\n")
            
            res.append(f"❌ <b>Absent</b> ({len(absent_list)})")
            res.append("\n".join([f"• {n}" for n in absent_list]) if absent_list else "None")
            res.append("")
            
            res.append(f"💊 <b>Sick</b>")
            res.append("\n".join([f"• {n}" for n in sick_list]) if sick_list else "None")
            res.append("")
            
            res.append(f"🏠 <b>Leave</b>")
            res.append("\n".join([f"• {n}" for n in leave_list]) if leave_list else "None")
            
            response = "\n".join(res)
        else:
            # Check timetable for "Free Class"
            current_date_obj = dt.strptime(today, "%Y-%m-%d")
            weekday = current_date_obj.weekday()
            c.execute("SELECT 1 FROM timetable WHERE class=? AND weekday=? AND period_label=? LIMIT 1", (target_class, weekday, period))
            if c.fetchone():
                response = f"📘 <b>{target_class} — Period {period}</b>\n\nStatus: ⚪ Not Marked Yet"
            else:
                response = f"📘 <b>{target_class} — Period {period}</b>\n\nStatus: 🆓 Free Period"

    # ===============================
    # .DAILY_AGGREGATE (Feature 4)
    # ===============================
    elif cmd == ".daily_aggregate":
        response = generate_daily_aggregate_report(c, today)

    # ===============================
    # .TODAY REPORT
    # ===============================
    # ===============================
    # .DAILY STATUS REPORT (Replaces .today)
    # Usage: .daily_status <CLASS>
    # ===============================
    elif cmd == ".daily_status":
        if len(parts) < 2:
            response = "⚠️ Usage: .daily_status <CLASS>"
        else:
            target_class = parts[1].upper()
            
            # 1. Get Timetable for Today
            # We need to know what was SCHEDULED
            current_date_obj = dt.strptime(today, "%Y-%m-%d")
            weekday = current_date_obj.weekday()
            
            c.execute("""
                SELECT period_label, tt.subject, t.name, t.id 
                FROM timetable tt 
                JOIN teachers t ON tt.teacher_id = t.id 
                WHERE tt.class = ? AND tt.weekday = ?
            """, (target_class, weekday))
            
            tt_rows = c.fetchall()
            # Map: P1 -> {subject: 'Math', teacher: 'Mr. X', tid: 1}
            tt_map = {}
            for row in tt_rows:
                tt_map[row[0]] = {'subject': row[1], 'teacher': row[2], 'tid': row[3]}
                
            # 2. Get Actual Attendance Status
            # We check if ANY attendance was marked for this class/period/date
            # We group by period to get the teacher who marked it
            c.execute("""
                SELECT period, teacher_id 
                FROM period_attendance 
                WHERE class = ? AND date = ? 
                GROUP BY period
            """, (target_class, today))
            
            att_rows = c.fetchall()

            att_map = {}
            for period, tid in att_rows:
                # Fetch teacher name who actually took the class
                c.execute("SELECT name FROM teachers WHERE id=?", (tid,))
                t_row = c.fetchone()
                taken_by_name = t_row[0] if t_row else "Unknown"
                att_map[period] = {'tid': tid, 'name': taken_by_name}
            
            # 3. Build Report
            lines = [f"📅 <b>Daily Class Status: {escape_html(target_class)}</b>", f"Date: {escape_html(today)}\n"]
            
            # Standard periods P1 to P8
            # You can adjust this list based on your school's standard periods
            all_periods = [f"P{i}" for i in range(1, 9)] 
            
            has_data = False
            
            for p in all_periods:
                tt_info = tt_map.get(p)
                att_info = att_map.get(p)
                
                # Logic:
                # 1. If NO Timetable AND NO Attendance -> Free Period (or skip if we want compact)
                #    But requirement says "Free Period".
                
                if not tt_info and not att_info:
                    # Only show Free Period if it's 'sandwiched' or we want to show full P1-P8?
                    # The user said "Period 1 -> Period N... Free Period".
                    # Let's show it to be explicit.
                    lines.append(f"<b>{p}:</b> 🆓 Free Period")
                    lines.append("") # Spacer
                    continue
                
                has_data = True
                
                # Subject and Assigned Teacher (from Timetable)
                if tt_info:
                    subject = tt_info['subject']
                    assigned = tt_info['teacher']
                    assigned_tid = str(tt_info['tid'])
                    
                    if att_info:
                        # ✅ Class Taken
                        actual_name = att_info['name']
                        actual_tid = str(att_info['tid'])
                        
                        status_line = "✅ <b>Class Taken</b>"
                        details_line = f"📘 {escape_html(subject)} | 👨‍🏫 {escape_html(assigned)}"
                        
                        # Check Substitute
                        if actual_tid != assigned_tid:
                            details_line += f"\n🔄 <i>Substituted by {escape_html(actual_name)}</i>"
                        
                        lines.append(f"<b>{p}:</b> {status_line}")
                        lines.append(details_line)
                        
                    else:
                        # ❌ Class Not Taken
                        lines.append(f"<b>{p}:</b> ❌ <b>Class Not Taken</b>")
                        lines.append(f"📘 {escape_html(subject)} | 👨‍🏫 {escape_html(assigned)}")
                
                else:
                    # No Timetable but Attendance Exists -> Extra Class?
                    # Status: Taken
                    if att_info:
                         actual_name = att_info['name']
                         lines.append(f"<b>{p}:</b> ✅ <b>Extra Class Taken</b>")
                         lines.append(f"📘 Extra | 👨‍🏫 {escape_html(actual_name)}")

                lines.append("") # Spacer

            # Footer
            lines.append("────────────────")
            lines.append("✅ = Marked | ❌ = Not Marked")
            
            response = "\n".join(lines)

    # ===============================
    # .GET ALL STUDENTS (for Node.js class loading)
    # ===============================
    elif cmd == ".get_all_students":
        c.execute("""
            SELECT roll_no, name, class 
            FROM students 
            ORDER BY class, roll_no
        """)
        students = c.fetchall()
        
        student_list = []
        for row in students:
            student_list.append({
                'roll_no': row[0],
                'name': row[1], 
                'class': row[2]
            })
        
        # Return proper JSON format for Node.js
        response = json.dumps({
            'reply': json.dumps(student_list),
            'notifications': []
        })

    # ===============================
    # .GET STUDENTS FOR MARKING (includes S/L status)
    # ===============================
    elif cmd == ".get_students_for_marking":
        if len(parts) < 3:
            response = json.dumps({'reply': '[]', 'notifications': []})
        else:
            target_class = parts[1].upper()
            target_period = parts[2].upper()
            
            c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (target_class,))
            all_students = c.fetchall()
            
            student_list_with_status = []
            for student_id, roll_no, name in all_students:
                status = 'P' # Default
                
                # Check for active Sick/Leave status
                status = get_student_current_status(c, student_id) or 'P'
                
                student_list_with_status.append({
                    'roll': str(roll_no),
                    'name': name,
                    'status': status
                })
                
            response = json.dumps({
                'reply': json.dumps(student_list_with_status),
                'notifications': []
            })

    # ===============================
    # .GET ALL TEACHERS (for Node.js auth check)
    # ===============================
    elif cmd == ".get_all_teachers":
        c.execute("SELECT telegram_username, telegram_chat_id FROM teachers")
        teachers = []
        for row in c.fetchall():
            if row[0]: teachers.append(row[0].lower())
            if row[1]: teachers.append(str(row[1]))
        response = json.dumps({
            'reply': json.dumps(teachers),
            'notifications': []
        })

    # ===============================
    # .STUDENT REPORT
    # ===============================
    elif cmd == ".student":
        if len(parts) < 2:
            response = "⚠️ Usage: .student <ROLL_NO>\nExample: .student 1201"
        else:
            roll = parts[1]
            response = get_student_history(c, roll)

    # ===============================
    # .CLASS REPORT
    # ===============================
    elif cmd == ".class":
        if len(parts) < 2:
            response = "⚠️ Usage: .class <CLASS_NAME>\nExample: .class 10A"
        else:
            class_name = parts[1].upper()
            # Get all students in class ordered by roll
            c.execute(
                """
                SELECT id, name, roll_no
                FROM students
                WHERE class = ?
                ORDER BY roll_no
                """,
                (class_name,)
            )
            students_rows = c.fetchall()

            if not students_rows:
                response = f"⚠️ No records found for class {escape_html(class_name)}."
            else:
                lines = [f"🏫 <b>CLASS REPORT - {escape_html(class_name)}</b>"]
                for sid, name, roll in students_rows:
                    status_symbol = get_student_current_status(c, sid) or '-'

                    lines.append(f"• {escape_html(roll)} {escape_html(name)} — {escape_html(status_symbol)}")
                response = "\n".join(lines)

    # ===============================
    # .CLASS_DETAILS REPORT (NEW)
    # ===============================
    elif cmd == ".class_details":
        if len(parts) < 2:
            response = "⚠️ Usage: .class_details <CLASS_NAME>"
        else:
            class_name = parts[1].upper()
            c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (class_name,))
            students = c.fetchall()
            
            if not students:
                response = f"⚠️ No students found for class {escape_html(class_name)}."
            else:
                lines = [
                    f"📘 <b>تفاصيل الصف — {escape_html(class_name)}</b>", 
                    f"عدد الطلاب: {len(students)}", 
                    ""
                ]
                
                for sid, roll, name in students:
                    # Use standard system logic to get active S/L emoji
                    emoji = get_active_sl_emoji(c, sid, today)
                    lines.append(f"{escape_html(str(roll))}  {escape_html(name)}{emoji}")
                
                lines.append("")
                lines.append("──────────────")
                lines.append("💊 مريض")
                lines.append("🛖 إجازة")
                
                response = "\n".join(lines)

    # ===============================
    # .BATCH_REPORT (NEW)
    # ===============================
    elif cmd == ".batch_report":
        if len(parts) < 2:
            response = "⚠️ Usage: .batch_report <CLASS_NAME>"
        else:
            class_name = parts[1].upper()
            c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (class_name,))
            students = c.fetchall()
            
            if not students:
                response = f"⚠️ No students found for class {escape_html(class_name)}."
            else:
                lines = [f"<b>━━━━━━━━━━ {escape_html(class_name)} ━━━━━━━━━━</b>", ""]
                for i, (sid, roll, name) in enumerate(students, 1):
                    # Reuse the same logic as Student-wise report
                    total, attended, percent, _ = get_student_stats(c, sid, name, class_name, roll)
                    
                    lines.append(f"{i}️⃣ 🍥 <b>STUDENT REPORT</b>")
                    lines.append(f"Name: {escape_html(name)}")
                    lines.append(f"Class: {escape_html(class_name)}")
                    lines.append(f"Roll No: {escape_html(str(roll))}")
                    lines.append(f"Total Classes (Inc. Extra): {total}")
                    lines.append(f"Attended: {attended}")
                    lines.append(f"Not Attended: {total - attended}")
                    lines.append(f"Attendance 📊: {percent}%")
                    lines.append("") # Blank line between students
                
                response = "\n".join(lines)

    # ===============================
    # EXTRA CLASS REPORTS (NEW)
    # ===============================
    elif cmd == ".get_extra_dates":
        c.execute("SELECT DISTINCT date FROM extra_classes ORDER BY date DESC LIMIT 30")
        dates = [row[0] for row in c.fetchall()]
        response = json.dumps(dates)

    elif cmd == ".get_extra_list":
        if len(parts) < 2:
            response = "[]"
        else:
            date_arg = parts[1]
            c.execute("""
                SELECT id, class, teacher, subject, period, time 
                FROM extra_classes 
                WHERE date=? 
                ORDER BY time DESC, id DESC
            """, (date_arg,))
            rows = c.fetchall()
            result = []
            for r in rows:
                result.append({
                    "id": r[0],
                    "class": r[1],
                    "teacher": r[2],
                    "subject": r[3],
                    "period": r[4] or "Extra",
                    "time": r[5]
                })
            response = json.dumps(result)

    elif cmd == ".report_extra":
        if len(parts) < 2:
            response = "❌ Usage error."
        else:
            try:
                ec_id = int(parts[1])
                c.execute("SELECT date, class, subject, teacher, time, absent_rolls, period FROM extra_classes WHERE id=?", (ec_id,))
                record = c.fetchone()
                
                if not record:
                    response = "❌ Extra class record not found."
                else:
                    ec_date, ec_class, ec_subj, ec_teacher, ec_time, ec_absent_str, ec_period = record
                    
                    # Fetch all students in class
                    c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (ec_class,))
                    all_students = c.fetchall()
                    total_count = len(all_students)
                    
                    # Parse Absentees
                    absent_rolls_set = set()
                    if ec_absent_str:
                        # Handle potential whitespace/empty strings
                        raw_rolls = [r.strip() for r in ec_absent_str.split(',') if r.strip()]
                        absent_rolls_set = set(raw_rolls)
                        
                    # Calculate Active Sick / Leave
                    active_sick = []
                    active_leave = []
                    absent_list = []
                    present_count = 0
                    
                    for sid, roll, name in all_students:
                        str_roll = str(roll)
                        
                        # Check S/L status logic
                        sl_type = get_student_current_status(c, sid)
                        is_active_sl = sl_type is not None
                        
                        # Classify
                        if is_active_sl:
                            if sl_type == 'S':
                                active_sick.append(f"{name} ({roll})")
                            elif sl_type == 'L':
                                active_leave.append(f"{name} ({roll})")
                        elif str_roll in absent_rolls_set:
                            absent_list.append(f"{name} ({roll})")
                        else:
                            present_count += 1
                            
                    # Construct Report
                    lines = [
                        f"📘 <b>EXTRA CLASS REPORT</b>",
                        f"📅 Date: {escape_html(ec_date)}",
                        f"🏫 Class: {escape_html(ec_class)}",
                        f"⏰ Period: {escape_html(ec_period or 'Extra')}",
                        f"👨‍🏫 Teacher: {escape_html(ec_teacher)}",
                        f"📘 Subject: {escape_html(ec_subj)}",
                        "",
                        f"👥 Total Students: {total_count}",
                        f"✅ Present: {present_count}",
                        ""
                    ]
                    
                    if absent_list:
                        lines.append(f"❌ <b>Absent ({len(absent_list)}):</b>")
                        for s in absent_list: lines.append(f"• {escape_html(s)}")
                        lines.append("")
                        
                    if active_sick:
                        lines.append(f"🩺 <b>Sick ({len(active_sick)}):</b>")
                        for s in active_sick: lines.append(f"• {escape_html(s)}")
                        lines.append("")
                        
                    if active_leave:
                        lines.append(f"🏠 <b>On Leave ({len(active_leave)}):</b>")
                        for s in active_leave: lines.append(f"• {escape_html(s)}")
                    
                    response = "\n".join(lines)
            except Exception as e:
                response = f"❌ Error generating report: {str(e)}"

    # ===============================
    # .WEEK REPORT
    # ===============================
    elif cmd == ".week":
        today_date = datetime.datetime.strptime(today, "%Y-%m-%d")
        week_start = (today_date - datetime.timedelta(days=6)).strftime("%Y-%m-%d")

        # 1. Normal Attendance
        c.execute("""
            SELECT s.name, s.roll_no, s.class, a.date, a.status, a.period
            FROM attendance a 
            JOIN students s ON a.student_id = s.id
            WHERE a.date BETWEEN ? AND ?
            ORDER BY a.date ASC, s.class, s.roll_no
        """, (week_start, today))
        data = c.fetchall()

        # 2. Extra Classes
        c.execute("""
            SELECT class, subject, teacher, absent_rolls, period, date
            FROM extra_classes
            WHERE date BETWEEN ? AND ?
            ORDER BY date ASC
        """, (week_start, today))
        extra_data = c.fetchall()

        if not data and not extra_data:
            response = f"📆 No attendance data in the last 7 days ({week_start} to {today})."
        else:
            lines = [f"📆 <b>WEEKLY ATTENDANCE ({week_start} ➜ {today})</b>"]
            
            # Group by date
            records_by_date = {}
            
            for name, roll, cls, date, status, period in data:
                records_by_date.setdefault(date, {"normal": [], "extra": []})
                records_by_date[date]["normal"].append(f"• {escape_html(roll)} {escape_html(name)} ({escape_html(cls)}) - {escape_html(status)} ({escape_html(period)})")
            
            for cls, sub, teacher, absent_rolls, period, date in extra_data:
                records_by_date.setdefault(date, {"normal": [], "extra": []})
                # Add extra class info
                records_by_date[date]["extra"].append(f"📘 EXTRA: {escape_html(cls)} — {escape_html(sub)} — {escape_html(teacher)} ({escape_html(period)})")
                # If there were absentees, they are already captured in normal report if they were marked in `attendance` table?
                # No, extra class absentees are ONLY in `extra_classes` table.
                if absent_rolls:
                    rolls = [r.strip() for r in absent_rolls.split(',') if r.strip()]
                    for r in rolls:
                        c.execute("SELECT name FROM students WHERE roll_no = ? AND class = ?", (r, cls))
                        st_name_row = c.fetchone()
                        st_name = st_name_row[0] if st_name_row else "Unknown"
                        records_by_date[date]["normal"].append(f"• {escape_html(r)} {escape_html(st_name)} ({escape_html(cls)}) - ABSENT ({escape_html(period)} Extra)")

            for date in sorted(records_by_date.keys()):
                lines.append(f"\n📅 {escape_html(date)}:")
                if records_by_date[date]["extra"]:
                    lines.extend(records_by_date[date]["extra"])
                if records_by_date[date]["normal"]:
                    # De-duplicate
                    unique_normal = sorted(list(set(records_by_date[date]["normal"])))
                    lines.extend(unique_normal)
                else:
                    lines.append("• No student attendance records.")

            response = "\n".join(lines)

    # ===============================
    # .SICK REPORT (only active, not cured yet)
    # ===============================
    elif cmd == ".sick":
        # Find latest Sick record per student
        c.execute(
            """
            SELECT s.id, s.name, s.roll_no, s.class, a.id as sick_id, a.date as sick_date, a.created_at
            FROM students s
            JOIN attendance a ON a.student_id = s.id AND a.status = 'S'
            WHERE a.id = (
                SELECT id FROM attendance
                WHERE student_id = s.id AND status = 'S'
                ORDER BY date DESC, id DESC LIMIT 1
            )
            ORDER BY s.class, s.roll_no
            """
        )
        latest_sick_rows = c.fetchall()

        active_sick = []
        for sid, name, roll, cls, sick_id, sick_date, created_at in latest_sick_rows:
            # Check if a Cure exists after this Sick
            c.execute(
                """
                SELECT 1 FROM attendance
                WHERE student_id=? AND status='C'
                  AND (date > ? OR (date = ? AND id > ?))
                LIMIT 1
                """,
                (sid, sick_date, sick_date, sick_id),
            )
            cured_after = c.fetchone()
            if not cured_after:
                # Format 12h time if available
                time_str = ""
                if created_at:
                    try:
                        time_str = dt.strptime(created_at, "%Y-%m-%d %H:%M:%S").strftime(" %I:%M %p")
                    except Exception:
                        time_str = ""
                active_sick.append((name, roll, cls, sick_date, time_str, created_at))

        if not active_sick:
            response = "✅ <b>No students are currently marked as sick.</b>"
        else:
            # Emoji number helper
            def get_emoji_num(n):
                num_map = {'0': '0️⃣', '1': '1️⃣', '2': '2️⃣', '3': '3️⃣', '4': '4️⃣', '5': '5️⃣', '6': '6️⃣', '7': '7️⃣', '8': '8️⃣', '9': '9️⃣'}
                return "".join(num_map.get(d, d) for d in str(n))

            current_time = ist_now.strftime("%I:%M %p")
            lines = [
                "🩺 <b>Sick Students Report</b>",
                "━━━━━━━━━━━━━━━━━━",
                f"📅 Date       : {today_display}",
                f"👥 Total Sick : {len(active_sick)} Students",
                "━━━━━━━━━━━━━━━━━━",
                ""
            ]
            
            for i, (name, roll, cls, date, time_str, created_raw) in enumerate(active_sick, 1):
                # Calculate duration
                try:
                    start_date = dt.strptime(date, "%Y-%m-%d").date()
                    current_date = ist_now.date()
                    duration_days = (current_date - start_date).days
                except:
                    duration_days = 0
                
                # Format "Since" date (Short: DD Mon, HH:MM AM/PM)
                since_fmt = f"{date}{time_str}" # Fallback
                if created_raw:
                    try:
                        since_dt = dt.strptime(created_raw, "%Y-%m-%d %H:%M:%S")
                        since_fmt = since_dt.strftime("%d %b, %I:%M %p")
                    except:
                        pass

                lines.append(f"{get_emoji_num(i)} <b>{escape_html(name)}</b>")
                lines.append(f"   🎓 ID       : {escape_html(roll)}")
                lines.append(f"   🏫 Class    : {escape_html(cls)}")
                lines.append(f"   🕒 Since    : {escape_html(since_fmt)}")
                lines.append(f"   ⏳ Duration : {duration_days} day(s)")
                lines.append("")
                
            lines.append("━━━━━━━━━━━━━━━━━━")
            lines.append(f"🔄 Last Updated: {current_time}")
            response = "\n".join(lines)

    # ===============================
    # .LEAVE REPORT (only active, not returned yet)
    # ===============================
    elif cmd == ".leave":
        # Find latest Leave record per student
        c.execute(
            """
            SELECT s.id, s.name, s.roll_no, s.class, a.id as leave_id, a.date as leave_date, a.created_at
            FROM students s
            JOIN attendance a ON a.student_id = s.id AND a.status = 'L'
            WHERE a.id = (
                SELECT id FROM attendance
                WHERE student_id = s.id AND status = 'L'
                ORDER BY date DESC, id DESC LIMIT 1
            )
            ORDER BY s.class, s.roll_no
            """
        )
        latest_leave_rows = c.fetchall()

        active_leave = []
        for sid, name, roll, cls, leave_id, leave_date, created_at in latest_leave_rows:
            # Check if a Return exists after this Leave
            c.execute(
                """
                SELECT 1 FROM attendance
                WHERE student_id=? AND status='R'
                  AND (date > ? OR (date = ? AND id > ?))
                LIMIT 1
                """,
                (sid, leave_date, leave_date, leave_id),
            )
            returned_after = c.fetchone()
            if not returned_after:
                time_str = ""
                if created_at:
                    try:
                        time_str = dt.strptime(created_at, "%Y-%m-%d %H:%M:%S").strftime(" %I:%M %p")
                    except Exception:
                        time_str = ""
                active_leave.append((name, roll, cls, leave_date, time_str, created_at))

        if not active_leave:
            response = "✅ <b>No students are currently on leave.</b>"
        else:
            # Emoji number helper (locally defined if not already)
            def get_emoji_num(n):
                num_map = {'0': '0️⃣', '1': '1️⃣', '2': '2️⃣', '3': '3️⃣', '4': '4️⃣', '5': '5️⃣', '6': '6️⃣', '7': '7️⃣', '8': '8️⃣', '9': '9️⃣'}
                return "".join(num_map.get(d, d) for d in str(n))

            current_time = ist_now.strftime("%I:%M %p")
            lines = [
                "📄 <b>Students on Leave</b>",
                "━━━━━━━━━━━━━━━━━━",
                f"📅 Date        : {today_display}",
                f"👥 Total Leave : {len(active_leave)} Students",
                "━━━━━━━━━━━━━━━━━━",
                ""
            ]
            
            for i, (name, roll, cls, date, time_str, created_raw) in enumerate(active_leave, 1):
                # Format To date (always Ongoing for now as End Date isn't tracked in schema)
                # Format From date
                from_date = date
                try:
                    from_dt = dt.strptime(date, "%Y-%m-%d")
                    from_date = from_dt.strftime("%d %b %Y")
                except:
                    pass

                lines.append(f"{get_emoji_num(i)} <b>{escape_html(name)}</b>")
                lines.append(f"   🎓 ID       : {escape_html(roll)}")
                lines.append(f"   🏫 Class    : {escape_html(cls)}")
                lines.append(f"   🗂️ Type     : Official Leave")
                lines.append(f"   📆 From     : {escape_html(from_date)}")
                lines.append(f"   📆 To       : Ongoing")
                lines.append("")

            lines.append("━━━━━━━━━━━━━━━━━━")
            lines.append(f"🔄 Last Updated: {current_time}")
            response = "\n".join(lines)

    # ===============================
    # .TEACHER REPORT
    # ===============================
    elif cmd == ".teacher":
        c.execute("""
            SELECT name, class_teacher_of, telegram_username, phone 
            FROM teachers 
            ORDER BY name
        """)
        teachers = c.fetchall()

        if not teachers:
            response = "⚠️ No teacher records found."
        else:
            lines = ["👩‍🏫 <b>TEACHERS LIST</b>", "", "━━━━━━━━━━━━━━━━━━", ""]
            for name, cls, tg_username, phone in teachers:
                cls_text = cls if cls else "Not Assigned"
                username_text = f"@{tg_username}" if tg_username else "Not Set"
                phone_text = phone if phone else "Not Set"
                
                lines.append(f"🧑‍🏫 <b>{escape_html(name)}</b>")
                lines.append(f"🏫 Class: {escape_html(cls_text)}")
                lines.append(f"👤 Username: {escape_html(username_text)}")
                lines.append(f"📞 Phone: {escape_html(phone_text)}")
                lines.append("")
            
            lines.append("━━━━━━━━━━━━━━━━━━")
            response = "\n".join(lines)


    # --- NEW COMMAND: .me ---
    elif cmd == ".me":
        try:
            # The teacher is already looked up at the start of handle_message
            # We can use the teacher_id, teacher_name, class_teacher_of variables
            c.execute("SELECT name, phone, class_teacher_of, telegram_username FROM teachers WHERE id=?", (teacher_id,))
            teacher_data = c.fetchone()
            if not teacher_data:
                response = f"❌ Teacher data not found."
            else:
                name, phone, class_teacher_of_val, tg_username = teacher_data
                class_info = class_teacher_of_val if class_teacher_of_val else "None"
                username_info = f"@{tg_username}" if tg_username else "Not Set"
                # Use a multi-line f-string for clarity
                response = (f"👤 Your Details\n"
                            f"-------------------------\n"
                            f"Name: {escape_html(name)}\n"
                            f"Phone: {escape_html(phone)}\n"
                            f"Telegram Username: {escape_html(username_info)}\n"
                            f"Class Incharge: {escape_html(class_info)}\n"
                            f" ------ MARKHINS BOT® ------ ")
        except sqlite3.Error as e:
            response = f"❌ Error fetching your details: {e}"

    # ===============================
    # .TIMETABLE COMMAND
    # ===============================
    elif cmd == ".timetable":
        subcmd = parts[1].lower() if len(parts) > 1 else "my"
        
        # Get current weekday (0=Monday, 6=Sunday)
        weekday = get_ist_now().weekday()
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        today_name = days[weekday]
        
        if subcmd == "my":
            # 1️⃣ My Classes Today
            c.execute("""
                SELECT period_label, class, subject 
                FROM timetable 
                WHERE teacher_id = ? AND weekday = ?
                ORDER BY period_label
            """, (teacher_id, weekday))
            rows = c.fetchall()
            
            if not rows:
                response = f"📘 <b>YOUR CLASSES TODAY ({escape_html(today_name)})</b>\n\nNo classes scheduled for today."
            else:
                lines = [f"📘 <b>YOUR CLASSES TODAY ({escape_html(today_name)})</b>", ""]
                for period, cls, subject in rows:
                    lines.append(f"⏰ Period {escape_html(period)} — {escape_html(cls)} — {escape_html(subject)}")
                response = "\n".join(lines)
                
        elif subcmd == "all":
            # 2️⃣ All Classes Today
            c.execute("""
                SELECT t.class, t.period_label, t.subject, tch.name
                FROM timetable t
                LEFT JOIN teachers tch ON t.teacher_id = tch.id
                WHERE t.weekday = ?
                ORDER BY t.class, t.period_label
            """, (weekday,))
            rows = c.fetchall()
            
            if not rows:
                response = f"🏫 TODAY’S FULL TIMETABLE ({today_name})\n\nNo classes scheduled for today."
            else:
                # Group by class
                class_schedule = {}
                for cls, period, subject, teacher_name in rows:
                    if cls not in class_schedule:
                        class_schedule[cls] = []
                    
                    # Store full name and subject (removing initials logic)
                    name = teacher_name if teacher_name else "Unknown"
                    subj = subject if subject else "General"
                    class_schedule[cls].append((period, name, subj))
                
                lines = [f"📘 TODAY’S FULL TIMETABLE ({escape_html(today_name)})", ""]
                lines.append("=============")
                lines.append("")
                
                # Emoji number mapping for periods
                emoji_nums = {
                    "P1": "1️⃣", "P2": "2️⃣", "P3": "3️⃣", "P4": "4️⃣", 
                    "P5": "5️⃣", "P6": "6️⃣", "P7": "7️⃣", "P8": "8️⃣", "P9": "9️⃣"
                }

                for cls in sorted(class_schedule.keys()):
                    lines.append(f"<b>━━━━ 🏫 {escape_html(cls)} ━━━━</b>")
                    for period, teacher, subj in class_schedule[cls]:
                        p_emoji = emoji_nums.get(period.upper(), period)
                        lines.append(f"{p_emoji} {escape_html(teacher)} — {escape_html(subj)}")
                    lines.append("")
                    lines.append("=============")
                    lines.append("")
                
                response = "\n".join(lines)

    # ================================
    # VIEW ATTENDANCE COMMAND
    # Usage:
    #   .view DD.MM.YYYY <class>
    #   .view DD.MM.YYYY <period> <class>
    # ================================
    elif cmd == ".view":
        if len(parts) < 3:
            conn.close()
            return (
                "⚠️ Usage:\n"
                ".view DD.MM.YYYY <class>\n"
                ".view DD.MM.YYYY <period> <class>\n"
                "Example: .view 12.09.2025 BS3 or .view 12.09.2025 P1 BS3"
            )

        date_str = parts[1].replace(",", ".").replace("-", ".")
        try:


            # later in code:
            view_date = dt.strptime(date_str, "%d.%m.%Y").strftime("%d,%m,%y")

        except ValueError:
            conn.close()
            return "❌ Invalid date format. Use DD.MM.YYYY (e.g., 12.09.2025)"

        if len(parts) >= 4 and parts[2].lower().startswith("p"):
            period = parts[2].upper()
            class_ = parts[3].upper()
        else:
            period = None
            class_ = parts[2].upper()

        # ---------------------------------
        # Fetch records from period_attendance
        # ---------------------------------
        c.execute("""
            SELECT s.roll_no, s.name, pa.period, pa.status
            FROM period_attendance pa
            JOIN students s ON pa.student_id = s.id
            WHERE pa.date = ? AND pa.class = ?
            {}
            GROUP BY pa.student_id, pa.period
            ORDER BY s.roll_no
        """.format("AND pa.period = ?" if period else ""), (view_date, class_, period) if period else (view_date, class_))

        records = [list(r) for r in c.fetchall()]

        # ---------------------------------
        # Fetch records from extra_classes
        # ---------------------------------
        # extra_classes date is YYYY-MM-DD
        extra_date_query = dt.strptime(date_str, "%d.%m.%Y").strftime("%Y-%m-%d")
        
        if period:
            # If a specific period was requested, check if it matches an extra class period (e.g. 'Extra' or 'P1')
            c.execute("SELECT absent_rolls, subject, teacher FROM extra_classes WHERE date=? AND class=? AND period=?", (extra_date_query, class_, period))
        else:
            c.execute("SELECT absent_rolls, subject, teacher, period FROM extra_classes WHERE date=? AND class=?", (extra_date_query, class_))
        
        extra_rows = c.fetchall()
        for row in extra_rows:
            absent_rolls = row[0]
            sub = row[1]
            teacher = row[2]
            p_label = row[3] if len(row) > 3 else period
            
            # For each student in the class, determine their status for this extra class
            # Since we only store absentees in extra_classes, everyone else is present
            c.execute("SELECT roll_no, name FROM students WHERE class=? ORDER BY roll_no", (class_,))
            all_students = c.fetchall()
            
            absent_list = [r.strip() for r in absent_rolls.split(',') if r.strip()] if absent_rolls else []
            
            for roll, name in all_students:
                status = "A" if str(roll) in absent_list else "P"
                records.append([roll, name, f"{p_label} (Extra)", status])

        if not records:
            conn.close()
            return f"⚠️ No attendance records found for {class_} on {date_str}."

        # ---------------------------------
        # Generate formatted response
        # ---------------------------------
        lines = [
            f"📘 <b>ATTENDANCE VIEW</b>",
            f"Date: {escape_html(date_str)}",
            f"Class: {escape_html(class_)}",
        ]
        if period:
            lines.append(f"Period: {escape_html(period)}")
        lines.append("━━━━━━━━━━━━━━━━━━━━━")

        # Use status from records. records is list of [roll, name, period, status]
        present = [r for r in records if r[3] == "P"]
        absent = [r for r in records if r[3] == "A"]
        sick = [r for r in records if r[3] == "S"]
        leave = [r for r in records if r[3] == "L"]

        lines.append(f"✅ Present: {len(present)}")
        lines.append(f"❌ Absent: {len(absent)}")
        if sick: lines.append(f"💊 Sick: {len(sick)}")
        if leave: lines.append(f"🏝️ Leave: {len(leave)}")
        lines.append("━━━━━━━━━━━━━━━━━━━━━")
        lines.append("🧾 Student-wise List:")

        # Sort by roll and then period to keep it organized
        for roll, name, p, status in sorted(records, key=lambda x: (x[0], x[2] or "")):
            p_str = f"({escape_html(p)})" if p else ""
            lines.append(f"{escape_html(roll)}. {escape_html(name)} {p_str} → {escape_html(status)}")

        response = "\n".join(lines)

        # ---------------------------------
        # Optional Notifications
        # ---------------------------------
        # Notify Principal that attendance was viewed
        c.execute("""
            SELECT telegram_chat_id FROM teachers
            WHERE UPPER(class_teacher_of)='PRINCIPAL'
               OR UPPER(name)='PRINCIPAL'
            LIMIT 1
        """)
        principal = c.fetchone()
        if principal:
            principal_phone = principal[0]
            msg = (
                f"🏛️ <b>PRINCIPAL LEVEL NOTIFICATION</b>\n"
                f"👀 <b>Attendance Viewed</b>\n"
                f"Class: {escape_html(class_)}\n"
                f"Date: {escape_html(date_str)}\n"
                f"{'Period: ' + escape_html(period) if period else ''}\n"
                f"By: {escape_html(teacher_name)}"
            )
            send_whatsapp_message(principal_phone, msg)

        conn.close()
        return response

    # ================================
    # ADMIN COMMANDS
    # ================================
    elif cmd.startswith(".admin_") or cmd == ".is_admin":
        # Bootstrap: Automatically add the first user who tries an admin command
        if str(chat_id) != "0" and cmd != ".admin_list_ids":
            c.execute("SELECT COUNT(*) FROM admins")
            if c.fetchone()[0] == 0:
                try:
                    admin_name = telegram_username or f"Admin_{chat_id}"
                    c.execute("INSERT INTO admins (telegram_id, name) VALUES (?, ?)", (str(chat_id), admin_name))
                    conn.commit()
                except: pass

        if cmd == ".is_admin":
            target = parts[1] if len(parts) > 1 else telegram_username
            if is_admin(target):
                conn.close()
                return "YES"
            conn.close()
            return "NO"

        elif cmd == ".admin_list_ids":
            conn.close()
            return ",".join(ADMIN_USERNAMES)

        elif cmd == ".admin_summary":
            if not is_admin(telegram_username): return "❌ Unauthorized"
            # Today's stats
            c.execute("SELECT COUNT(DISTINCT class) FROM timetable WHERE weekday=?", (ist_now.weekday(),))
            total_scheduled = c.fetchone()[0] * 8 # Approximation
            
            c.execute("SELECT COUNT(DISTINCT class || period) FROM period_attendance WHERE date=?", (today,))
            marked_count = c.fetchone()[0]
            
            c.execute("SELECT COUNT(*) FROM period_attendance WHERE date=? AND status='A'", (today,))
            absentees = c.fetchone()[0]
            
            c.execute("SELECT COUNT(*) FROM substitute_log WHERE date=?", (today,))
            subs = c.fetchone()[0]
            
            lines = [
                "📅 <b>Today's Attendance Summary</b>",
                f"Date: {escape_html(today_display)}",
                "━━━━━━━━━━━━━━━━━━━━━",
                f"✅ Marked Classes: {marked_count}",
                f"❌ Total Absentees: {absentees}",
                f"🔄 Substitutions: {subs}",
                "━━━━━━━━━━━━━━━━━━━━━",
                "MARKHINS Administration 🌟"
            ]
            conn.close()
            return "\n".join(lines)

        elif cmd == ".admin_pending":
            # Classes that are scheduled but not marked
            weekday = ist_now.weekday()
            c.execute("SELECT class, period_label FROM timetable WHERE weekday=? ORDER BY class, period_label", (weekday,))
            scheduled = c.fetchall()
            
            c.execute("SELECT DISTINCT class, period FROM period_attendance WHERE date=?", (today,))
            marked = {(r[0], r[1]) for r in c.fetchall()}
            
            pending = []
            for cls, p in scheduled:
                if (cls, p) not in marked:
                    pending.append(f"• {cls} - {p}")
            
            if not pending:
                response = "✅ All scheduled classes have been marked for today!"
            else:
                response = "⏳ <b>Pending Attendances Today</b>\n\n" + "\n".join([escape_html(p) for p in pending[:50]])
                if len(pending) > 50:
                    response += f"\n...and {len(pending)-50} more."
            
            conn.close()
            return response

        elif cmd == ".admin_sub_log":
            # Today's substitution log
            c.execute("SELECT period, actual_teacher, substitute_teacher, class FROM substitute_log WHERE date=? ORDER BY period", (today,))
            rows = c.fetchall()
            
            if not rows:
                response = "ℹ️ No substitutions recorded today."
            else:
                lines = ["🔄 <b>Today's Substitutions</b>"]
                for r in rows:
                    lines.append(f"• {escape_html(r[0])} ({escape_html(r[3])}): {escape_html(r[1])} ➡️ {escape_html(r[2])}")
                response = "\n".join(lines)
            
            conn.close()
            return response

        elif cmd == ".admin_test_principal":
            c.execute("""
                SELECT telegram_chat_id 
                FROM teachers 
                WHERE UPPER(class_teacher_of)='PRINCIPAL' 
                OR UPPER(name)='PRINCIPAL' 
                LIMIT 1
            """)
            row = c.fetchone()

            if row and row[0]:
                send_whatsapp_message(
                    row[0],
                    "📣 <b>Notification Test</b>\nThis is a test notification from the Admin Panel. Principal-level access confirmed."
                )
                response = "✅ Test notification sent to Principal."
            else:
                response = "❌ Principal not found in database or no Chat ID linked."

            conn.close()
            return response


        elif cmd == ".admin_test_teacher":
            if not is_admin(telegram_username): return "❌ Unauthorized"
            # Send test to self
            send_whatsapp_message(chat_id, "📣 <b>Notification Test</b>\nThis is a test notification from the Admin Panel. Teacher-level access confirmed.")
            response = "✅ Test notification sent to you."
            conn.close()
            return response

        elif cmd == ".admin_list":
            if not is_admin(telegram_username): return "❌ Unauthorized"
            response = f"📋 <b>Authorized Administrators</b>\n"
            response += "\n".join(sorted(ADMIN_USERNAMES))
            conn.close()
            return response

        elif cmd == ".admin_add":
            conn.close()
            return "❌ Admin users are hardcoded. Cannot add new admins via command."

        elif cmd == ".admin_remove":
            conn.close()
            return "❌ Admin users are hardcoded. Cannot remove admins via command."

    # Fallback for any other commands: ensure we return a string, not None
    if not response:
        response = "❓ Unknown command."

    conn.close()
    return response


def calculate_syllabus_analytics(c, config_id, start_page, end_page, current_page, created_at):
    total_pages = end_page - start_page + 1
    
    if current_page is None:
        completed_pages = 0
        remaining_pages = total_pages
        completion_percent = 0.0
        current_page_display = "-"
    else:
        completed_pages = max(0, current_page - start_page + 1)
        remaining_pages = max(0, end_page - current_page)
        completion_percent = round((completed_pages / total_pages) * 100, 1)
        current_page_display = current_page

    # Get targets
    c.execute("SELECT month, target_end_page FROM syllabus_monthly_targets WHERE syllabus_config_id=?", (config_id,))
    targets_rows = c.fetchall()
    targets = {row[0].strip().lower(): row[1] for row in targets_rows}
    
    # Get current month target
    now_ist = get_ist_now()
    curr_month = now_ist.strftime("%B").lower()
    target_page = targets.get(curr_month, None)
    
    days_left = get_remaining_days_excluding_friday()
    status = "On Track"
    status_msg = f"On Schedule ({days_left} days left)"
    status_color = "Yellow" # Green = Ahead, Yellow = On Track, Red = Behind
    diff = 0
    
    if target_page is not None and current_page is not None:
        diff = current_page - target_page
        if diff > 0:
            status = "Ahead"
            status_msg = f"Ahead of Schedule by {diff} pages ({days_left} days left)"
            status_color = "Green"
        elif diff < 0:
            if abs(diff) <= 5:
                status = "Slightly Behind"
                status_msg = f"Behind Schedule by {abs(diff)} pages ({days_left} days left)"
                status_color = "Yellow"
            else:
                status = "Behind"
                status_msg = f"Behind Schedule by {abs(diff)} pages ({days_left} days left)"
                status_color = "Red"
            status_color = "Yellow" if abs(diff) <= 5 else "Red"
        else:
            status = "On Track"
            status_msg = f"On Schedule ({days_left} days left)"
            status_color = "Yellow"
    elif current_page is not None:
        status = "On Track"
        status_msg = f"On Schedule ({days_left} days left)"
        status_color = "Yellow"
    else:
        status = "Behind"
        status_msg = f"No Progress Recorded ({days_left} days left)"
        status_color = "Red"

    # Calculate averages
    # Get history of updates
    c.execute("SELECT current_page, updated_at FROM syllabus_progress WHERE syllabus_config_id=? ORDER BY updated_at ASC", (config_id,))
    history = c.fetchall()
    
    avg_per_week = 0
    avg_per_month = 0
    est_completion_date = "N/A"
    est_month_target_completion_date = "N/A"
    
    if len(history) >= 1:
        first_page = start_page
        first_date_str = created_at.split(" ")[0] # YYYY-MM-DD
        
        last_page = history[-1][0]
        last_date_str = history[-1][1].split(" ")[0]
        
        try:
            start_d = dt.strptime(first_date_str, "%Y-%m-%d")
            end_d = dt.strptime(last_date_str, "%Y-%m-%d")
            days_elapsed = (end_d - start_d).days
            if days_elapsed <= 0:
                days_elapsed = 1
                
            pages_covered = max(0, last_page - start_page)
            pages_per_day = pages_covered / days_elapsed
            
            avg_per_week = round(pages_per_day * 7, 1)
            avg_per_month = round(pages_per_day * 30.4, 1)
            
            if pages_per_day > 0 and last_page < end_page:
                rem_pages = end_page - last_page
                days_to_complete = rem_pages / pages_per_day
                comp_date = end_d + datetime.timedelta(days=days_to_complete)
                est_completion_date = comp_date.strftime("%b %d, %Y")
            elif last_page >= end_page:
                est_completion_date = "Completed"

            if target_page is not None:
                if last_page >= target_page:
                    est_month_target_completion_date = "Completed"
                elif pages_per_day > 0:
                    rem_month_pages = target_page - last_page
                    days_to_complete_month = rem_month_pages / pages_per_day
                    comp_month_date = end_d + datetime.timedelta(days=days_to_complete_month)
                    est_month_target_completion_date = comp_month_date.strftime("%b %d, %Y")
        except Exception as e:
            pass

    return {
        "startPage": start_page,
        "endPage": end_page,
        "totalPages": total_pages,
        "currentPage": current_page_display,
        "completedPages": completed_pages,
        "remainingPages": remaining_pages,
        "completionPercentage": completion_percent,
        "status": status,
        "statusMessage": status_msg,
        "statusColor": status_color,
        "targetPage": target_page or "-",
        "averagePagesPerWeek": avg_per_week,
        "averagePagesPerMonth": avg_per_month,
        "estimatedCompletionDate": est_completion_date,
        "estimatedMonthTargetCompletionDate": est_month_target_completion_date,
        "targets": [{"month": r[0], "targetPage": r[1]} for r in targets_rows]
    }


def _is_permission_manager_role(role):
    return role in ("Class Teacher", "Principal", "Vice Principal", "admin")


def _is_return_manager_role(role):
    return role in ("Principal", "Vice Principal", "admin")


def _permission_attendance_code(attendance_status):
    return "SL" if attendance_status == "Special Leave" else "A"


def _permission_date_span(permission_type, created_date, expected_return_date):
    if permission_type != "Leave Card" or not expected_return_date:
        return [created_date]
    try:
        return _date_range_days(created_date, expected_return_date)
    except Exception:
        return [created_date]


def sync_permission_attendance(c, permission_id, marker_id):
    c.execute("""
        SELECT student_id, class, permission_type, attendance_status, created_date, expected_return_date
        FROM permissions
        WHERE id=? AND status IN ('Approved', 'Pending Return Approval')
    """, (permission_id,))
    row = c.fetchone()
    if not row:
        return 0

    student_id, class_name, permission_type, attendance_status, created_date, expected_return_date = row
    status_code = _permission_attendance_code(attendance_status)
    dates = _permission_date_span(permission_type, created_date, expected_return_date)
    inserted_or_updated = 0

    for date_str in dates:
        try:
            weekday = dt.strptime(date_str, "%Y-%m-%d").weekday()
        except Exception:
            continue
        c.execute("""
            SELECT period_label
            FROM timetable
            WHERE class=? AND weekday=?
            ORDER BY period_label
        """, (class_name, weekday))
        periods = [r[0] for r in c.fetchall()] or ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]
        for period in periods:
            c.execute("""
                SELECT id
                FROM period_attendance
                WHERE date=? AND class=? AND period=? AND student_id=?
                ORDER BY id DESC
                LIMIT 1
            """, (date_str, class_name, period, student_id))
            existing = c.fetchone()
            if existing:
                c.execute("UPDATE period_attendance SET status=?, teacher_id=? WHERE id=?", (status_code, marker_id, existing[0]))
            else:
                c.execute("""
                    INSERT INTO period_attendance (date, class, period, student_id, status, teacher_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (date_str, class_name, period, student_id, status_code, marker_id))
            inserted_or_updated += 1
    return inserted_or_updated


def handle_get_permission_students(c, data):
    role = str(data.get("user_role") or "")
    teacher_id = data.get("teacher_id")
    class_teacher_of = str(data.get("class_teacher_of") or "").strip()
    for_history = data.get("for_history")

    if not _is_permission_manager_role(role):
        return {"success": False, "message": "Permission Manager is not available for this role."}

    params = []
    where = "WHERE class IS NOT NULL AND class != ''"
    if role == "Class Teacher" and not for_history:
        if not class_teacher_of:
            c.execute("SELECT class_teacher_of FROM teachers WHERE id=?", (teacher_id,))
            row = c.fetchone()
            class_teacher_of = str(row[0] or "").strip() if row else ""
        if not class_teacher_of:
            return {"success": True, "data": []}
        where += " AND class=?"
        params.append(class_teacher_of)

    c.execute(f"""
        SELECT id, roll_no, name, class, register_no
        FROM students
        {where}
        ORDER BY class, CAST(roll_no AS INTEGER), roll_no, name
    """, params)
    students = [
        {"id": r[0], "rollNo": r[1], "name": r[2], "class": r[3], "registerNo": r[4]}
        for r in c.fetchall()
    ]
    return {"success": True, "data": students}


def handle_create_permission(c, data):
    role = str(data.get("user_role") or "")
    teacher_id = data.get("teacher_id")
    teacher_name = str(data.get("teacher_name") or "").strip()
    class_teacher_of = str(data.get("class_teacher_of") or "").strip()

    if not _is_permission_manager_role(role):
        return {"success": False, "message": "Permission Manager is not available for this role."}

    student_id = data.get("student_id")
    c.execute("SELECT id, name, class FROM students WHERE id=?", (student_id,))
    student = c.fetchone()
    if not student:
        return {"success": False, "message": "Student not found."}

    sid, student_name, student_class = student
    if role == "Class Teacher":
        if not class_teacher_of:
            c.execute("SELECT class_teacher_of FROM teachers WHERE id=?", (teacher_id,))
            row = c.fetchone()
            class_teacher_of = str(row[0] or "").strip() if row else ""
        if student_class != class_teacher_of:
            return {"success": False, "message": "Class teachers can create permissions only for their own class."}

    permission_type = str(data.get("permission_type") or "").strip()
    reason = str(data.get("reason") or "").strip()
    destination = str(data.get("destination") or "").strip()
    attendance_status = str(data.get("attendance_status") or "").strip()
    remarks = str(data.get("remarks") or "").strip()
    leaving_time = str(data.get("leaving_time") or "").strip()
    leaving_date = str(data.get("leaving_date") or "").strip()
    expected_return_time = str(data.get("expected_return_time") or "").strip()
    expected_return_date = str(data.get("expected_return_date") or "").strip()

    # Helper function to format 24h to 12h in backend
    def format_time_12hr(time_str):
        if not time_str:
            return ""
        try:
            from datetime import datetime as dt_class
            return dt_class.strptime(time_str, "%H:%M").strftime("%I:%M %p").lstrip('0')
        except Exception:
            return time_str

    # Overlap validation logic
    c.execute("""
        SELECT permission_type, status, leaving_date, leaving_time, expected_return_time
        FROM permissions
        WHERE student_id=? AND status IN ('Approved', 'Pending Principal Approval', 'Pending Return Approval')
    """, (sid,))
    active_perms = c.fetchall()
    for ptype, pstatus, pldate, pltime, pertime in active_perms:
        if ptype == "Leave Card":
            return {"success": False, "message": f"Student is already on Leave starting from {pldate}."}
        elif ptype == "Outpass":
            target_date = leaving_date or get_ist_now().strftime("%Y-%m-%d")
            if pldate == target_date:
                return {"success": False, "message": f"Student is already on Outpass today. Expected return time is {format_time_12hr(pertime)}."}

    if permission_type not in ("Outpass", "Leave Card"):
        return {"success": False, "message": "Invalid permission type."}
    if attendance_status not in ("Absent", "Special Leave"):
        return {"success": False, "message": "Invalid attendance status."}
    if not reason or not destination:
        return {"success": False, "message": "Reason and destination are required."}
    now = get_ist_now()
    created_at = now.strftime("%Y-%m-%d %H:%M:%S")
    created_date = leaving_date or now.strftime("%Y-%m-%d")
    leaving_time = leaving_time or now.strftime("%H:%M")
    try:
        created_day = dt.strptime(created_date, "%Y-%m-%d").strftime("%A")
    except Exception:
        created_day = now.strftime("%A")
    c.execute("SELECT COUNT(*) FROM permissions WHERE created_date=?", (created_date,))
    sequence = (c.fetchone()[0] or 0) + 1
    permission_number = f"PM-{now.strftime('%Y%m%d')}-{sequence:04d}"

    approval_required = 1 if role == "Class Teacher" else 0
    status = "Pending Principal Approval" if approval_required else "Approved"
    approved_by = None if approval_required else teacher_id
    approved_role = None if approval_required else role
    approved_time = None if approval_required else created_at
    approved_date = None if approval_required else created_date

    c.execute("""
        INSERT INTO permissions (
            permission_number, student_id, student_name, class, permission_type,
            reason, destination, attendance_status, remarks, leaving_time, leaving_date, expected_return_time,
            expected_return_date, created_by, created_by_role, created_at, status,
            approval_required, approved_by, approved_role, approved_time, approved_date,
            created_day, created_date
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        permission_number, sid, student_name, student_class, permission_type,
        reason, destination, attendance_status, remarks, leaving_time or None, leaving_date or created_date, expected_return_time or None,
        expected_return_date or None, teacher_id, role, created_at, status,
        approval_required, approved_by, approved_role, approved_time, approved_date,
        created_day, created_date
    ))
    permission_id = c.lastrowid
    if status == "Approved":
        sync_permission_attendance(c, permission_id, teacher_id)

    return {
        "success": True,
        "message": "Permission request created successfully.",
        "data": {
            "id": permission_id,
            "permissionNumber": permission_number,
            "status": status,
            "createdBy": teacher_name,
        }
    }


def handle_get_permissions(c, data):
    role = str(data.get("user_role") or "")
    teacher_id = data.get("teacher_id")
    class_teacher_of = str(data.get("class_teacher_of") or "").strip()
    view = str(data.get("view") or "history").strip()
    filters = data.get("filters") or {}

    if not _is_permission_manager_role(role):
        return {"success": False, "message": "Permission Manager is not available for this role."}
    if view == "pending" and role not in ("Principal", "Vice Principal", "admin"):
        return {"success": False, "message": "Only Principal and Vice Principal can access pending approvals."}

    where = []
    params = []
    if role == "Class Teacher":
        if not class_teacher_of:
            c.execute("SELECT class_teacher_of FROM teachers WHERE id=?", (teacher_id,))
            row = c.fetchone()
            class_teacher_of = str(row[0] or "").strip() if row else ""
        where.append("class=?")
        params.append(class_teacher_of)
    if view == "pending":
        where.append("status='Pending Principal Approval'")
    elif view == "active_leave":
        where.append("permission_type='Leave Card'")
        where.append("status IN ('Approved', 'Pending Return Approval')")
    elif view == "history":
        student = str(filters.get("student") or "").strip()
        class_filter = str(filters.get("class") or "").strip()
        date_filter = str(filters.get("date") or "").strip()
        from_date_filter = str(filters.get("from_date") or "").strip()
        to_date_filter = str(filters.get("to_date") or "").strip()
        permission_type_filter = str(filters.get("permission_type") or "").strip()
        permission_number_filter = str(filters.get("permission_number") or "").strip()
        attendance_status_filter = str(filters.get("attendance_status") or "").strip()
        created_by_filter = str(filters.get("created_by") or "").strip()
        approved_by_filter = str(filters.get("approved_by") or "").strip()
        reason_filter = str(filters.get("reason") or "").strip()
        if student:
            where.append("(student_name LIKE ? OR CAST(student_id AS TEXT) LIKE ? OR permission_number LIKE ?)")
            params.extend([f"%{student}%", f"%{student}%", f"%{student}%"])
        if permission_number_filter:
            where.append("permission_number LIKE ?")
            params.append(f"%{permission_number_filter}%")
        if class_filter:
            where.append("class=?")
            params.append(class_filter)
        if date_filter:
            where.append("created_date=?")
            params.append(date_filter)
        if from_date_filter:
            where.append("created_date>=?")
            params.append(from_date_filter)
        if to_date_filter:
            where.append("created_date<=?")
            params.append(to_date_filter)
        if permission_type_filter:
            where.append("permission_type=?")
            params.append(permission_type_filter)
        if attendance_status_filter:
            where.append("attendance_status=?")
            params.append(attendance_status_filter)
        if created_by_filter:
            where.append("(created_by_role LIKE ? OR CAST(created_by AS TEXT) LIKE ? OR creator.name LIKE ?)")
            params.extend([f"%{created_by_filter}%", f"%{created_by_filter}%", f"%{created_by_filter}%"])
        if approved_by_filter:
            where.append("(approved_role LIKE ? OR CAST(approved_by AS TEXT) LIKE ? OR approver.name LIKE ?)")
            params.extend([f"%{approved_by_filter}%", f"%{approved_by_filter}%", f"%{approved_by_filter}%"])
        if reason_filter:
            where.append("reason LIKE ?")
            params.append(f"%{reason_filter}%")

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    c.execute(f"""
        SELECT p.id, p.permission_number, p.student_id, p.student_name, p.class, p.permission_type,
               p.reason, p.destination, p.attendance_status, p.remarks, p.leaving_time,
               p.leaving_date, p.expected_return_time, p.expected_return_date,
               p.created_by, p.created_by_role, p.created_at, p.status,
               p.approval_required, p.created_day, p.created_date, p.approved_by, p.approved_role,
               p.approved_time, p.approved_date, creator.name, approver.name,
               p.returned_teacher_id, p.returned_teacher_time, p.returned_principal_id,
               p.returned_principal_time, p.returned_date
        FROM permissions p
        LEFT JOIN teachers creator ON creator.id = p.created_by
        LEFT JOIN teachers approver ON approver.id = p.approved_by
        {where_sql}
        ORDER BY p.id DESC
        LIMIT 200
    """, params)
    rows = c.fetchall()
    records = [{
        "id": r[0], "permissionNumber": r[1], "studentId": r[2], "studentName": r[3],
        "class": r[4], "permissionType": r[5], "reason": r[6], "destination": r[7],
        "attendanceStatus": r[8], "remarks": r[9], "leavingTime": r[10],
        "leavingDate": r[11], "expectedReturnTime": r[12],
        "expectedReturnDate": r[13], "createdBy": r[14], "createdByRole": r[15],
        "createdAt": r[16], "status": r[17], "approvalRequired": bool(r[18]),
        "createdDay": r[19], "createdDate": r[20], "approvedBy": r[21],
        "approvedRole": r[22], "approvedTime": r[23], "approvedDate": r[24],
        "createdByName": r[25], "approvedByName": r[26],
        "returnedTeacherId": r[27], "returnedTeacherTime": r[28],
        "returnedPrincipalId": r[29], "returnedPrincipalTime": r[30],
        "returnedDate": r[31]
    } for r in rows]
    return {"success": True, "data": records}


def handle_approve_permission(c, data):
    role = str(data.get("user_role") or "")
    teacher_id = data.get("teacher_id")
    permission_id = data.get("permission_id")

    if role not in ("Principal", "Vice Principal", "admin"):
        return {"success": False, "message": "Only Principal and Vice Principal can approve permissions."}

    c.execute("""
        SELECT id, status
        FROM permissions
        WHERE id=? AND status='Pending Principal Approval'
    """, (permission_id,))
    row = c.fetchone()
    if not row:
        return {"success": False, "message": "Pending permission not found."}

    now = get_ist_now()
    approved_time = now.strftime("%Y-%m-%d %H:%M:%S")
    approved_date = now.strftime("%Y-%m-%d")
    c.execute("""
        UPDATE permissions
        SET status='Approved',
            approval_required=0,
            approved_by=?,
            approved_role=?,
            approved_time=?,
            approved_date=?
        WHERE id=? AND status='Pending Principal Approval'
    """, (teacher_id, role, approved_time, approved_date, permission_id))
    sync_permission_attendance(c, permission_id, teacher_id)
    return {"success": True, "message": "Permission approved successfully."}


def handle_reject_permission(c, data):
    role = str(data.get("user_role") or "")
    permission_id = data.get("permission_id")

    if role not in ("Principal", "Vice Principal", "admin"):
        return {"success": False, "message": "Only Principal and Vice Principal can reject permissions."}

    c.execute("DELETE FROM permissions WHERE id=? AND status='Pending Principal Approval'", (permission_id,))
    if c.rowcount == 0:
        return {"success": False, "message": "Pending permission not found."}
    return {"success": True, "message": "Permission request rejected and removed."}


def handle_teacher_return_approval(c, data):
    role = str(data.get("user_role") or "")
    teacher_id = data.get("teacher_id")
    class_teacher_of = str(data.get("class_teacher_of") or "").strip()
    permission_id = data.get("permission_id")

    if role != "Class Teacher":
        return {"success": False, "message": "Only the class teacher can start return approval."}
    if not class_teacher_of:
        c.execute("SELECT class_teacher_of FROM teachers WHERE id=?", (teacher_id,))
        row = c.fetchone()
        class_teacher_of = str(row[0] or "").strip() if row else ""

    c.execute("""
        SELECT id
        FROM permissions
        WHERE id=? AND permission_type='Leave Card' AND status='Approved' AND class=?
          AND returned_teacher_id IS NULL
    """, (permission_id, class_teacher_of))
    if not c.fetchone():
        return {"success": False, "message": "Active leave card not found or return already submitted."}

    now = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
    c.execute("""
        UPDATE permissions
        SET status='Pending Return Approval',
            returned_teacher_id=?,
            returned_teacher_time=?
        WHERE id=? AND status='Approved' AND returned_teacher_id IS NULL
    """, (teacher_id, now, permission_id))
    if c.rowcount == 0:
        return {"success": False, "message": "Return approval was already submitted."}
    return {"success": True, "message": "Return sent for principal approval."}


def handle_principal_return_approval(c, data):
    role = str(data.get("user_role") or "")
    teacher_id = data.get("teacher_id")
    permission_id = data.get("permission_id")

    if not _is_return_manager_role(role):
        return {"success": False, "message": "Only Principal and Vice Principal can approve returns."}

    now_obj = get_ist_now()
    now = now_obj.strftime("%Y-%m-%d %H:%M:%S")
    returned_date = now_obj.strftime("%Y-%m-%d")
    c.execute("""
        UPDATE permissions
        SET status='Closed',
            returned_principal_id=?,
            returned_principal_time=?,
            returned_date=?,
            returned_teacher_id=COALESCE(returned_teacher_id, ?),
            returned_teacher_time=COALESCE(returned_teacher_time, ?)
        WHERE id=? AND permission_type='Leave Card' AND status IN ('Approved', 'Pending Return Approval')
          AND returned_principal_id IS NULL
    """, (teacher_id, now, returned_date, teacher_id, now, permission_id))
    if c.rowcount == 0:
        return {"success": False, "message": "Pending return approval not found or already closed."}
    return {"success": True, "message": "Leave card closed successfully."}


def handle_reject_return_approval(c, data):
    role = str(data.get("user_role") or "")
    permission_id = data.get("permission_id")

    if not _is_return_manager_role(role):
        return {"success": False, "message": "Only Principal and Vice Principal can reject returns."}

    c.execute("""
        UPDATE permissions
        SET status='Approved',
            returned_teacher_id=NULL,
            returned_teacher_time=NULL
        WHERE id=? AND permission_type='Leave Card' AND status='Pending Return Approval'
          AND returned_principal_id IS NULL
    """, (permission_id,))
    if c.rowcount == 0:
        return {"success": False, "message": "Pending return approval not found."}
    return {"success": True, "message": "Return request rejected."}


def handle_permission_summary(c, data):
    role = str(data.get("user_role") or "")
    teacher_id = data.get("teacher_id")
    class_teacher_of = str(data.get("class_teacher_of") or "").strip()
    today = get_ist_now().strftime("%Y-%m-%d")

    where = []
    params = []
    if role == "Class Teacher":
        if not class_teacher_of:
            c.execute("SELECT class_teacher_of FROM teachers WHERE id=?", (teacher_id,))
            row = c.fetchone()
            class_teacher_of = str(row[0] or "").strip() if row else ""
        where.append("class=?")
        params.append(class_teacher_of)

    def count(extra_where, extra_params=None):
        clauses = where + extra_where
        c.execute(f"SELECT COUNT(*) FROM permissions WHERE {' AND '.join(clauses) if clauses else '1=1'}", params + (extra_params or []))
        return c.fetchone()[0] or 0

    return {
        "success": True,
        "data": {
            "pendingApprovals": count(["status='Pending Principal Approval'"]),
            "todaysOutpasses": count(["permission_type='Outpass'", "created_date=?"], [today]),
            "activeLeaveCards": count(["permission_type='Leave Card'", "status IN ('Approved', 'Pending Return Approval')"]),
            "todaysPermissions": count(["created_date=?"], [today]),
        }
    }


def build_teacher_session_analytics(c, teacher_row, from_date, to_date, study_leave_exclusions=None):
    teacher_id, teacher_name, teacher_code = teacher_row
    start_dt = dt.strptime(from_date, "%Y-%m-%d").date()
    end_dt = dt.strptime(to_date, "%Y-%m-%d").date()
    study_leave_exclusions = study_leave_exclusions if isinstance(study_leave_exclusions, list) else []

    # Apply the same selected class/date ranges to every teacher report. For each
    # teacher, the excluded count is only their own timetable periods in that range.
    study_leave_ranges = []
    for exclusion in study_leave_exclusions:
        if not isinstance(exclusion, dict):
            continue
        class_name = str(exclusion.get("className") or "").strip()
        try:
            exclusion_from = dt.strptime(str(exclusion.get("fromDate") or ""), "%Y-%m-%d").date()
            exclusion_to = dt.strptime(str(exclusion.get("toDate") or ""), "%Y-%m-%d").date()
        except ValueError:
            continue
        range_start = max(exclusion_from, start_dt)
        range_end = min(exclusion_to, end_dt)
        if not class_name or range_start > range_end:
            continue
        study_leave_ranges.append((class_name.upper(), range_start, range_end))

    def is_study_leave_date(date_text, class_name):
        current_date = dt.strptime(date_text, "%Y-%m-%d").date()
        return any(
            range_class == class_name.strip().upper() and range_start <= current_date <= range_end
            for range_class, range_start, range_end in study_leave_ranges
        )

    class_stats = {}
    c.execute("""
        SELECT class, weekday, period_label
        FROM timetable
        WHERE teacher_id=?
        ORDER BY class, weekday, period_label
    """, (teacher_id,))
    expected_by_day = {}
    for class_name, weekday, period_label in c.fetchall():
        class_name = str(class_name)
        expected_by_day.setdefault((class_name, int(weekday)), set()).add(str(period_label))
        class_stats.setdefault(class_name, {"class": class_name, "assigned": 0, "regular": 0, "missed": 0, "extra": 0})

    expected_sessions = set()
    cursor_date = start_dt
    today_dt = get_ist_now().date()
    while cursor_date <= end_dt and cursor_date <= today_dt:
        weekday = cursor_date.weekday()
        if weekday != 4:  # Friday has no regular timetable sessions in this school.
            date_text = cursor_date.strftime("%Y-%m-%d")
            for (class_name, assigned_weekday), periods in expected_by_day.items():
                if assigned_weekday == weekday:
                    for period_label in periods:
                        if not is_study_leave_date(date_text, class_name):
                            expected_sessions.add((date_text, class_name, period_label))
        cursor_date += datetime.timedelta(days=1)

    for _, class_name, _ in expected_sessions:
        class_stats[class_name]["assigned"] += 1

    c.execute("""
        SELECT DISTINCT date, class, period
        FROM period_attendance
        WHERE teacher_id=? AND date BETWEEN ? AND ?
    """, (teacher_id, from_date, to_date))
    taken_sessions = {
        (str(row_date), str(class_name), str(period_label))
        for row_date, class_name, period_label in c.fetchall()
    }
    # Count all regular-period sessions taken under this teacher, including substitutions.
    for _, class_name, _ in taken_sessions:
        class_stats.setdefault(class_name, {"class": class_name, "assigned": 0, "regular": 0, "missed": 0, "extra": 0})
        class_stats[class_name]["regular"] += 1

    c.execute("""
        SELECT class, COUNT(*)
        FROM extra_classes
        WHERE teacher_id=? AND date BETWEEN ? AND ?
        GROUP BY class
    """, (teacher_id, from_date, to_date))
    for class_name, extra_count in c.fetchall():
        class_name = str(class_name)
        class_stats.setdefault(class_name, {"class": class_name, "assigned": 0, "regular": 0, "missed": 0, "extra": 0})
        class_stats[class_name]["extra"] = int(extra_count or 0)

    for stats in class_stats.values():
        stats["missed"] = max(0, stats["assigned"] - stats["regular"])
    ordered_classes = sorted(class_stats.values(), key=lambda stats: (-stats["regular"], stats["class"].lower()))
    total_assigned = sum(row["assigned"] for row in ordered_classes)
    total_regular = sum(row["regular"] for row in ordered_classes)
    total_extra = sum(row["extra"] for row in ordered_classes)
    return {
        "teacher": {"id": teacher_id, "name": teacher_name, "code": teacher_code},
        "summary": {
            "assigned": total_assigned,
            "regular": total_regular,
            "missed": max(0, total_assigned - total_regular),
            "extra": total_extra,
            "totalTaken": total_regular + total_extra,
        },
        "classes": ordered_classes,
    }


# === Bridge with Node.js & Web API ===
if __name__ == "__main__":
    try:
        raw = sys.stdin.read()
        if not raw:
            sys.exit(0)
        data = json.loads(raw)
        
        action = data.get("action")
        
        # --- WEB APP API MODE ---
        if action:
            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            result = {"success": False}

            try:
                if action == "create_namaz_session":
                    result = handle_create_namaz_session(c, data)
                    conn.commit()

                elif action == "log_namaz_api_event":
                    result = handle_namaz_api_event(c, data)
                    conn.commit()

                elif action == "get_namaz_analytics":
                    result = build_namaz_analytics(c, data)

                elif action == "get_namaz_api_monitor":
                    result = build_namaz_api_monitor(c)

                elif action == "get_event_attendance":
                    result = get_event_attendance(c)

                elif action == "get_permission_students":
                    result = handle_get_permission_students(c, data)

                elif action == "create_permission":
                    result = handle_create_permission(c, data)
                    conn.commit()

                elif action == "get_permissions":
                    result = handle_get_permissions(c, data)

                elif action == "approve_permission":
                    result = handle_approve_permission(c, data)
                    conn.commit()

                elif action == "reject_permission":
                    result = handle_reject_permission(c, data)
                    conn.commit()

                elif action == "teacher_return_approval":
                    result = handle_teacher_return_approval(c, data)
                    conn.commit()

                elif action == "principal_return_approval":
                    result = handle_principal_return_approval(c, data)
                    conn.commit()

                elif action == "reject_return_approval":
                    result = handle_reject_return_approval(c, data)
                    conn.commit()

                elif action == "get_permission_summary":
                    result = handle_permission_summary(c, data)

                elif action == "reset_namaz_data":
                    result = handle_reset_namaz_data(c, data)
                    conn.commit()

                elif action == "update_namaz_attendance":
                    result = handle_update_namaz_attendance(c, data)
                    conn.commit()

                # ── Guest portal kill-switch: refuse guest sign-in when admin shut it down ──
                elif (action == "login"
                      and str(data.get("username") or "").lower().strip() == "guest"
                      and not _guest_portal_enabled(c)):
                    result = {
                        "success": False,
                        "code": "GUEST_PORTAL_DISABLED",
                        "error": GUEST_PORTAL_SHUTDOWN_MESSAGE
                    }

                elif action == "login":
                    username = data.get("username", "").lower().strip()
                    password = str(data.get("password", ""))  # phone number entered by user
                    raw_guest_name = str(data.get("guest_name") or "").strip()

                    # Query teacher by username
                    c.execute("SELECT id, name, phone, class_teacher_of, subject, is_teacher FROM teachers WHERE LOWER(username)=?", (username,))
                    teacher = c.fetchone()
                    print(f"[DEBUG] Login attempt - Username: {username}, Found in DB: {teacher is not None}")
                    
                    authenticated = False
                    if teacher:
                        tid, tname, tphone, tcto, tsubj, is_teacher_val = teacher
                        stored_password = str(tphone or "").strip()
                        entered_password = str(password).strip()
                        print(f"[DEBUG] Stored pass: '{stored_password}', Entered pass: '{entered_password}'")
                        
                        if not stored_password:
                            # User has no password set (NULL or empty string) - allow default
                            print("[DEBUG] Using default password check")
                            if entered_password == "staffcouncil":
                                authenticated = True
                        else:
                            # User has a set password
                            if entered_password == stored_password:
                                authenticated = True
                    
                    print(f"[DEBUG] Authentication result: {authenticated}")

                    if authenticated:
                        tid, tname, tphone, tcto, tsubj, is_teacher_val = teacher
                        is_teacher = is_teacher_val if is_teacher_val is not None else 1
                        
                        # ── Role Detection ──
                        if username == "guest":
                            role = "Guest"
                        elif tid == 3:
                            role = "Principal"
                        elif tid == 1:
                            role = "Vice Principal"
                        else:
                            role = "Subject Teacher"
                            upper_cto = str(tcto or "").upper()
                            upper_name = str(tname or "").upper()
                            if is_urdu_principal_name(tname):
                                role = "Urdu Principal"
                            elif "PRINCIPAL" in upper_name or "PRINCIPAL" in upper_cto:
                                role = "Vice Principal" if ("VICE" in upper_name or "VICE" in upper_cto) else "Principal"
                            elif tcto and str(tcto) not in ("None", "", "DEVELOPER"):
                                role = "Class Teacher"
                            
                        # Generate and store session token for single active session
                        import secrets
                        session_id = secrets.token_hex(16)
                        now_str = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                        
                        guest_token = None
                        if username == "guest":
                            guest_token = f"gst_{secrets.token_hex(12)}"
                            display_gname = raw_guest_name if raw_guest_name else "Guest Student"
                            tname = f"Guest ({display_gname})"
                            try:
                                c.execute("""
                                    INSERT INTO guest_sessions (session_token, guest_name, ip_address, created_at, last_active)
                                    VALUES (?, ?, ?, ?, ?)
                                """, (guest_token, display_gname, str(data.get("ip_address") or "Local"), now_str, now_str))
                            except Exception as g_err:
                                print(f"[DEBUG] Error inserting guest session: {g_err}")

                        c.execute("UPDATE teachers SET active_session_token=?, last_login=? WHERE id=?", 
                                (session_id, now_str, tid))
                        conn.commit()

                        result = {
                            "success": True,
                            "user": {
                                "id": tid,
                                "name": tname,
                                "guest_name": raw_guest_name or "Guest Student",
                                "username": username,
                                "role": role,
                                "class_teacher_of": tcto if role in ("Class Teacher", "Vice Principal", "Urdu Principal") else None,
                                "subject": tsubj,
                                "is_teacher": is_teacher,
                                "sessionId": session_id,
                                "guest_session_token": guest_token
                            }
                        }
                    else:
                        result = {"success": False, "error": "Invalid username or password"}

                # ── Guest portal kill-switch: instantly invalidate every guest session ──
                elif action == "verify_guest_session" and not _guest_portal_enabled(c):
                    result = {
                        "success": False,
                        "code": "GUEST_PORTAL_DISABLED",
                        "message": "Guest portal is shut down by the administrator."
                    }

                elif action == "verify_guest_session":
                    token = data.get("guest_session_token")
                    if not token:
                        result = {"success": False, "message": "No guest session token"}
                    else:
                        c.execute("SELECT id FROM guest_sessions WHERE session_token=?", (token,))
                        row = c.fetchone()
                        if row:
                            now_str = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                            c.execute("UPDATE guest_sessions SET last_active=? WHERE session_token=?", (now_str, token))
                            conn.commit()
                            result = {"success": True}
                        else:
                            result = {"success": False, "message": "Guest session logged out by admin"}

                elif action == "touch_guest_session":
                    token = data.get("guest_session_token")
                    if token:
                        now_str = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                        c.execute("UPDATE guest_sessions SET last_active=? WHERE session_token=?", (now_str, token))
                        conn.commit()
                    result = {"success": True}

                elif action == "logout_guest_session":
                    token = data.get("guest_session_token")
                    if token:
                        c.execute("DELETE FROM guest_sessions WHERE session_token=?", (token,))
                        conn.commit()
                    result = {"success": True}

                elif action == "get_guest_sessions":
                    c.execute("""
                        SELECT id, session_token, guest_name, ip_address, created_at, last_active
                        FROM guest_sessions
                        ORDER BY id DESC
                    """)
                    rows = c.fetchall()
                    sessions = []
                    now_ist = get_ist_now()
                    active_online_count = 0
                    for r in rows:
                        sid, stoken, gname, ip, created, last_act = r
                        is_online = False
                        if last_act:
                            try:
                                clean_act = str(last_act).replace('T', ' ').split('.')[0].strip()
                                act_dt = dt.strptime(clean_act, "%Y-%m-%d %H:%M:%S")
                                diff_sec = abs((now_ist - act_dt).total_seconds())
                                if diff_sec <= 900:  # 15 mins active
                                    is_online = True
                            except Exception:
                                pass
                        if is_online:
                            active_online_count += 1

                        sessions.append({
                            "id": sid,
                            "session_token": stoken,
                            "guest_name": gname,
                            "ip_address": ip or "Local",
                            "created_at": created,
                            "last_active": last_act,
                            "is_online": is_online
                        })
                    result = {
                        "success": True,
                        "data": sessions,
                        "active_online_count": active_online_count,
                        "total_sessions": len(sessions)
                    }

                elif action == "revoke_guest_session":
                    sid = data.get("session_id")
                    c.execute("DELETE FROM guest_sessions WHERE id=?", (sid,))
                    conn.commit()
                    result = {"success": True, "message": "Guest session removed successfully."}

                elif action == "clear_guest_sessions":
                    c.execute("DELETE FROM guest_sessions")
                    conn.commit()
                    result = {"success": True, "message": "All guest session logs cleared."}

                elif action == "get_guest_portal_setting":
                    result = {
                        "success": True,
                        "enabled": _guest_portal_enabled(c),
                        "shutdownMessage": GUEST_PORTAL_SHUTDOWN_MESSAGE
                    }

                elif action == "save_guest_portal_setting":
                    raw_enabled = data.get("enabled")
                    enabled = "1" if (raw_enabled is True or str(raw_enabled).strip().lower() in ("1", "true", "yes", "on")) else "0"
                    c.execute("""
                        INSERT INTO system_settings (key, value) VALUES ('guest_portal_enabled', ?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """, (enabled,))

                    kicked = 0
                    if enabled == "0":
                        # Invalidate every guest token (forces an immediate logout on the next
                        # request) and mark them offline, while keeping the login history intact.
                        c.execute("""
                            UPDATE guest_sessions
                            SET session_token = 'revoked_' || id || '_' || session_token,
                                last_active = NULL
                        """)
                        kicked = c.rowcount
                    conn.commit()

                    if enabled == "1":
                        message = "Guest Portal reopened. Students can sign in as guest again."
                    else:
                        message = f"Guest Portal shut down. {kicked} guest session(s) logged out immediately."

                    result = {"success": True, "enabled": enabled == "1", "kickedGuests": kicked, "message": message}

                elif action == "get_classes":
                    # Comprehensive class list from all relevant tables
                    # Ordered chronologically: HS1, HSU1, HS2, HSU2, BS1, BSU1, BS2, BS3, BS4, BS5
                    c.execute("""
                        SELECT DISTINCT class FROM (
                            SELECT class FROM students WHERE class IS NOT NULL AND class != ''
                            UNION SELECT class FROM timetable
                            UNION SELECT class FROM extra_classes
                            UNION SELECT class FROM attendance
                            UNION SELECT class_teacher_of as class FROM teachers WHERE class_teacher_of IS NOT NULL AND class_teacher_of != ''
                        ) 
                        WHERE UPPER(class) NOT IN ('DEVELOPER', 'MAIN PANEL', 'PRINCIPAL')
                        ORDER BY CASE class
                            WHEN 'HS1' THEN 1
                            WHEN 'HSU1' THEN 2
                            WHEN 'HS2' THEN 3
                            WHEN 'HSU2' THEN 4
                            WHEN 'BS1' THEN 5
                            WHEN 'BSU1' THEN 6
                            WHEN 'BS2' THEN 7
                            WHEN 'BS3' THEN 8
                            WHEN 'BS4' THEN 9
                            WHEN 'BS5' THEN 10
                            ELSE 99
                        END
                    """)
                    classes = [{"id": r[0], "name": r[0]} for r in c.fetchall()]
                    result = {"success": True, "data": classes}

                elif action == "get_students":
                    class_id = data.get("classId")
                    date = data.get("date")
                    c.execute("SELECT id, roll_no, name, register_no FROM students WHERE class=? ORDER BY roll_no", (class_id,))
                    student_rows = c.fetchall()
                    
                    students = []
                    for r in student_rows:
                        sid, roll, name, register_no = r
                        
                        # Get status at specific date if provided
                        if date:
                            c.execute("""
                                SELECT status FROM attendance 
                                WHERE student_id = ? AND date <= ?
                                ORDER BY date DESC, id DESC LIMIT 1
                            """, (sid, date))
                            latest = c.fetchone()
                            health_status = latest[0] if latest else None
                        else:
                            health_status = get_student_current_status(c, sid)

                        students.append({
                            "id": sid, 
                            "rollNo": roll, 
                            "registerNo": register_no,
                            "name": name, 
                            "healthStatus": health_status, 
                            "health_status": health_status 
                        })
                    result = {"success": True, "data": students}

                elif action == "search_students":
                    query = (data.get("query") or "").strip()
                    if len(query) < 1:
                        result = {"success": True, "data": []}
                    else:
                        c.execute(
                            "SELECT id, name, class, roll_no, register_no FROM students WHERE name LIKE ? ORDER BY name LIMIT 3",
                            (f"%{query}%",)
                        )
                        rows = c.fetchall()
                        result = {
                            "success": True,
                            "data": [
                                {"id": r[0], "name": r[1], "class": r[2], "rollNo": r[3], "registerNo": r[4]}
                                for r in rows
                            ]
                        }

                elif action == "get_timetable":
                    cls = data.get("class")
                    c.execute("""
                        SELECT tt.weekday, tt.period_label, tt.subject, t.name as teacher_name, tt.teacher_id
                        FROM timetable tt
                        LEFT JOIN teachers t ON tt.teacher_id = t.id
                        WHERE tt.class=?
                        ORDER BY tt.weekday, tt.period_label
                    """, (cls,))
                    rows = c.fetchall()
                    timetable = [
                        {"weekday": r[0], "period": r[1], "subject": r[2], "teacher": r[3], "teacherId": r[4]}
                        for r in rows
                    ]
                    result = {"success": True, "data": timetable}

                elif action == "get_student_history":
                    roll_no = data.get("rollNo")
                    c.execute("SELECT id, name, class FROM students WHERE roll_no=?", (roll_no,))
                    student = c.fetchone()
                    if student:
                        sid, sname, sclass = student
                        total, attended, percent, log = get_student_stats(c, sid, sname, sclass, roll_no)
                        result = {
                            "success": True,
                            "data": {
                                "id": sid, "name": sname, "class": sclass, "rollNo": roll_no,
                                "stats": {"total": total, "attended": attended, "percent": percent},
                                "log": [{"date": l[0], "period": l[1], "status": l[2]} for l in log]
                            }
                        }
                    else:
                        result = {"success": False, "message": "Student not found"}

                elif action == "get_latest_class_session_date":
                    class_id = str(data.get("class") or "").strip()
                    c.execute("""
                        SELECT MAX(date) FROM (
                            SELECT date FROM period_attendance WHERE class=?
                            UNION ALL
                            SELECT date FROM extra_classes WHERE class=?
                        )
                    """, (class_id, class_id))
                    latest_date = c.fetchone()[0]
                    result = {"success": True, "data": {"date": latest_date}}

                elif action == "get_week_session_details":
                    class_id = str(data.get("class") or "").strip()
                    start_date = str(data.get("startDate") or "").strip()
                    try:
                        start_dt = dt.strptime(start_date, "%Y-%m-%d")
                        end_date = (start_dt + datetime.timedelta(days=6)).strftime("%Y-%m-%d")
                    except ValueError:
                        result = {"success": False, "message": "Invalid start date."}
                    else:
                        day_rows = {}
                        for offset in range(7):
                            day_date = (start_dt + datetime.timedelta(days=offset)).strftime("%Y-%m-%d")
                            day_rows[day_date] = {"date": day_date, "sessions": [], "extraClasses": []}

                        c.execute("""
                            SELECT pa.date, pa.period, pa.student_id, pa.status,
                                   pa.teacher_id, t.name, t.teacher_code
                            FROM period_attendance pa
                            JOIN (
                                SELECT MAX(id) AS id
                                FROM period_attendance
                                WHERE class=? AND date BETWEEN ? AND ?
                                GROUP BY date, period, student_id
                            ) latest ON latest.id=pa.id
                            LEFT JOIN teachers t ON t.id=pa.teacher_id
                            ORDER BY pa.date, pa.period, pa.id
                        """, (class_id, start_date, end_date))
                        aggregated = {}
                        for row_date, period, student_id, status, teacher_id, teacher_name, teacher_code in c.fetchall():
                            key = (row_date, period)
                            session = aggregated.setdefault(key, {
                                "date": row_date, "period": period, "subject": None,
                                "isTaken": True,
                                "counts": {"present": 0, "absent": 0, "special_leave": 0, "sick": 0, "leave": 0},
                                "teachers": {},
                            })
                            count_key = {"P": "present", "A": "absent", "SL": "special_leave", "S": "sick", "L": "leave"}.get(status)
                            if count_key:
                                session["counts"][count_key] += 1
                            teacher = session["teachers"].setdefault(str(teacher_id), {"id": teacher_id, "name": teacher_name, "code": teacher_code, "count": 0})
                            teacher["count"] += 1

                        for (row_date, _), session in aggregated.items():
                            primary_teacher = max(session.pop("teachers").values(), key=lambda teacher: teacher["count"], default={})
                            session["actualTeacher"] = primary_teacher.get("name")
                            session["actualTeacherId"] = primary_teacher.get("id")
                            session["actualTeacherCode"] = primary_teacher.get("code")
                            day_rows[row_date]["sessions"].append(session)

                        c.execute("""
                            SELECT ec.id, ec.date, ec.subject, ec.teacher, ec.teacher_id,
                                   t.name, t.teacher_code, ec.period, ec.time
                            FROM extra_classes ec
                            LEFT JOIN teachers t ON t.id=ec.teacher_id
                            WHERE ec.class=? AND ec.date BETWEEN ? AND ?
                            ORDER BY ec.date, ec.time, ec.id
                        """, (class_id, start_date, end_date))
                        for extra_id, extra_date, subject, teacher, teacher_id, teacher_name, teacher_code, period, time_value in c.fetchall():
                            day_rows[extra_date]["extraClasses"].append({
                                "id": extra_id, "subject": subject, "teacherName": teacher_name or teacher,
                                "teacherId": teacher_id, "teacherCode": teacher_code,
                                "period": period or "Extra", "time": time_value or "",
                            })

                        result = {"success": True, "data": list(day_rows.values())}

                elif action == "get_period_summary":
                    class_id = data.get("class")
                    period = data.get("period")
                    date = data.get("date")

                    # Normalize period label
                    if period and not period.startswith("P"):
                        period = f"P{period}"

                    # ── Get all students in class ──
                    c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (class_id,))
                    students_rows = c.fetchall()

                    # ── Get period_attendance records for this session ──
                    c.execute("""
                        SELECT pa.student_id, pa.status, pa.teacher_id, t.name
                        FROM period_attendance pa
                        LEFT JOIN teachers t ON pa.teacher_id = t.id
                        WHERE pa.date=? AND pa.class=? AND pa.period=?
                    """, (date, class_id, period))
                    pa_rows = c.fetchall()
                    # Map student_id -> status, also get who actually marked
                    pa_map = {}
                    actual_teacher_name = None
                    actual_teacher_id = None
                    for sid, status, tid, tname in pa_rows:
                        pa_map[sid] = status
                        if actual_teacher_name is None:
                            actual_teacher_name = tname
                            actual_teacher_id = tid

                    # ── Scheduled teacher from timetable ──
                    current_date_obj = dt.strptime(date, "%Y-%m-%d")
                    weekday = current_date_obj.weekday()
                    c.execute("""
                        SELECT tt.subject, t.name, t.id
                        FROM timetable tt
                        LEFT JOIN teachers t ON tt.teacher_id = t.id
                        WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? LIMIT 1
                    """, (class_id, weekday, period))
                    tt_row = c.fetchone()
                    scheduled_subject = tt_row[0] if tt_row else None
                    scheduled_teacher_name = tt_row[1] if tt_row else None
                    scheduled_teacher_id = tt_row[2] if tt_row else None

                    # ── Check substitute_log_simple for override ──
                    substitute_info = None
                    c.execute("""
                        SELECT scheduled_teacher_name, substitute_teacher_name
                        FROM substitute_log_simple
                        WHERE date=? AND class=? AND period=?
                        ORDER BY id DESC LIMIT 1
                    """, (date, class_id, period))
                    sub_row = c.fetchone()
                    if sub_row:
                        substitute_info = {
                            "scheduled": sub_row[0],
                            "substitute": sub_row[1]
                        }

                    # ── Check attendance table for S/L overrides ──
                    c.execute("""
                        SELECT student_id, status FROM attendance
                        WHERE date=? AND class=? AND period=? AND status IN ('S','L')
                    """, (date, class_id, period))
                    sl_map = {r[0]: r[1] for r in c.fetchall()}

                    # ── Build student records with full status ──
                    records = []
                    counts = {"present": 0, "absent": 0, "special_leave": 0, "sick": 0, "leave": 0, "not_marked": 0}
                    for sid, roll, name in students_rows:
                        # S/L from attendance table takes priority
                        if sid in sl_map:
                            raw = sl_map[sid]
                            status_label = "sick" if raw == "S" else "leave"
                        elif sid in pa_map:
                            code = pa_map[sid]
                            status_label = {"P": "present", "A": "absent", "SL": "special_leave", "S": "sick", "L": "leave"}.get(code, "absent")
                        else:
                            status_label = "not_marked"

                        counts[status_label] = counts.get(status_label, 0) + 1
                        records.append({
                            "id": sid,
                            "rollNo": roll,
                            "name": name,
                            "status": status_label
                        })

                    is_taken = len(pa_map) > 0

                    result = {
                        "success": True,
                        "data": {
                            "class": class_id,
                            "period": period,
                            "date": date,
                            "subject": scheduled_subject,
                            "scheduledTeacher": scheduled_teacher_name,
                            "actualTeacher": actual_teacher_name,
                            "isSubstitute": (
                                bool(substitute_info) or
                                (actual_teacher_id is not None and scheduled_teacher_id is not None
                                 and actual_teacher_id != scheduled_teacher_id)
                            ),
                            "substituteInfo": substitute_info,
                            "isTaken": is_taken,
                            "counts": counts,
                            "records": records
                        }
                    }


                elif action == "get_daily_report":
                    date = data.get("date")
                    # Use a comprehensive class list for report
                    c.execute("""
                        SELECT DISTINCT class FROM (
                            SELECT class FROM students WHERE class IS NOT NULL AND class != ''
                            UNION SELECT class FROM timetable
                            UNION SELECT class FROM extra_classes
                            UNION SELECT class FROM period_attendance WHERE date=?
                        )
                        WHERE UPPER(class) NOT IN ('DEVELOPER', 'MAIN PANEL', 'PRINCIPAL')
                    """, (date,))
                    raw_classes = [row[0] for row in c.fetchall()]
                    
                    # Custom Sorting Order (matches get_classes)
                    order_map = {
                        'hs1': 1, 'hsu1': 2, 'hs2': 3, 'hsu2': 4,
                        'bs1': 5, 'bsu1': 6, 'bs2': 7, 'bs3': 8, 'bs4': 9, 'bs5': 10
                    }
                    def class_sort_key(cls):
                        return order_map.get(cls.lower(), 99)
                    
                    classes = sorted(raw_classes, key=class_sort_key)
                    
                    current_date_obj = dt.strptime(date, "%Y-%m-%d")
                    weekday = current_date_obj.weekday()
                    
                    report_data = []
                    for cls in classes:
                        periods = []
                        for p in ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]:
                            # Check timetable
                            c.execute("""
                                SELECT tt.subject, t.name 
                                FROM timetable tt 
                                JOIN teachers t ON tt.teacher_id = t.id 
                                WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? LIMIT 1
                            """, (cls, weekday, p))
                            tt_row = c.fetchone()
                            
                            # Check attendance
                            c.execute("SELECT status FROM period_attendance WHERE date=? AND class=? AND period=? LIMIT 1", (date, cls, p))
                            pa_row = c.fetchone()
                            
                            periods.append({
                                "period": p,
                                "scheduled": bool(tt_row),
                                "subject": tt_row[0] if tt_row else None,
                                "taken": bool(pa_row)
                            })
                        report_data.append({"class": cls, "periods": periods})
                    
                    result = {"success": True, "data": report_data}

                elif action == "get_class_average_attendance":
                    c.execute("""
                        SELECT DISTINCT class FROM students
                        WHERE class IS NOT NULL AND class != ''
                        AND UPPER(class) NOT IN ('DEVELOPER', 'MAIN PANEL', 'PRINCIPAL')
                        ORDER BY CASE class
                            WHEN 'HS1' THEN 1 WHEN 'HSU1' THEN 2 WHEN 'HS2' THEN 3 WHEN 'HSU2' THEN 4
                            WHEN 'BS1' THEN 5 WHEN 'BSU1' THEN 6 WHEN 'BS2' THEN 7 WHEN 'BS3' THEN 8
                            WHEN 'BS4' THEN 9 WHEN 'BS5' THEN 10 ELSE 99 END
                    """)
                    all_classes = [row[0] for row in c.fetchall()]

                    class_averages = []
                    for cls in all_classes:
                        c.execute("""
                            SELECT COUNT(*), SUM(CASE WHEN status IN ('P', 'SL') THEN 1 ELSE 0 END)
                            FROM period_attendance WHERE class = ?
                        """, (cls,))
                        row = c.fetchone()
                        total = row[0] or 0
                        present = row[1] or 0

                        c.execute("SELECT COUNT(*) FROM students WHERE class = ?", (cls,))
                        cls_total = c.fetchone()[0] or 0

                        c.execute("SELECT absent_rolls FROM extra_classes WHERE class = ?", (cls,))
                        extra_rows_avg = c.fetchall()
                        for (absent_str,) in extra_rows_avg:
                            absent_list = [x.strip() for x in (absent_str or "").split(",") if x.strip()]
                            if absent_list:
                                q = ",".join("?" * len(absent_list))
                                c.execute(
                                    f"SELECT COUNT(*) FROM students WHERE class = ? AND roll_no IN ({q})",
                                    [cls] + absent_list
                                )
                                absent_real = c.fetchone()[0] or 0
                            else:
                                absent_real = 0
                            # One extra-class session counts every student in the
                            # class - not just one row - otherwise the denominator
                            # stays tiny and the average is inflated.
                            total += cls_total
                            present += (cls_total - absent_real)

                        if total == 0:
                            percent = None
                        else:
                            percent = round((present / total) * 100, 2)

                        class_averages.append({
                            "class": cls,
                            "attendancePercentage": percent,
                            "total": total,
                            "present": present
                        })

                    # Sort classes chronologically (matches get_classes)
                    class_order = {
                        'hs1': 1, 'hsu1': 2, 'hs2': 3, 'hsu2': 4,
                        'bs1': 5, 'bsu1': 6, 'bs2': 7, 'bs3': 8, 'bs4': 9, 'bs5': 10
                    }
                    class_averages.sort(key=lambda x: class_order.get(x["class"].lower(), 99))

                    result = {"success": True, "data": class_averages}

                elif action == "get_batch_report":
                    class_id = data.get("classId")
                    start_date = data.get("startDate") or None
                    end_date = data.get("endDate") or None
                    c.execute("SELECT id, roll_no, name FROM students WHERE class=? ORDER BY roll_no", (class_id,))
                    students = c.fetchall()
                    
                    batch_data = []
                    for sid, roll, name in students:
                        total, attended, percent, _ = get_student_stats(c, sid, name, class_id, roll, start_date, end_date)
                        batch_data.append({
                            "rollNo": roll,
                            "name": name,
                            "total": total,
                            "attended": attended,
                            "absent": total - attended,
                            "percent": percent
                        })
                    c.execute("""
                        SELECT MIN(d), MAX(d) FROM (
                            SELECT date AS d FROM period_attendance WHERE class = ?
                            UNION ALL
                            SELECT date AS d FROM extra_classes WHERE class = ?
                        )
                    """, (class_id, class_id))
                    span = c.fetchone()
                    data_from, data_to = span[0], span[1]
                    if not data_from:
                        c.execute("SELECT MIN(date), MAX(date) FROM period_attendance")
                        fallback = c.fetchone()
                        data_from, data_to = fallback[0], fallback[1]

                    result = {"success": True, "data": {"students": batch_data, "from": data_from, "to": data_to}}

                elif action == "get_weekly_report":
                    end_date = get_ist_now()
                    start_date = end_date - datetime.timedelta(days=7)
                    start_str = start_date.strftime("%Y-%m-%d")
                    end_str = end_date.strftime("%Y-%m-%d")
                    
                    c.execute("""
                        SELECT date, class, period, COUNT(*) as count 
                        FROM period_attendance 
                        WHERE date BETWEEN ? AND ? 
                        GROUP BY date, class, period
                        ORDER BY date DESC
                    """, (start_str, end_str))
                    rows = c.fetchall()
                    history = [{"date": r[0], "class": r[1], "period": r[2], "markedCount": r[3]} for r in rows]
                    result = {"success": True, "data": history}

                elif action == "get_sick_leave_overview":
                    # Currently active Sick
                    c.execute("""
                        SELECT s.name, s.roll_no, s.class, a.date, a.status 
                        FROM students s JOIN attendance a ON a.student_id = s.id 
                        WHERE a.status IN ('S', 'L') 
                        AND a.id = (SELECT id FROM attendance WHERE student_id = s.id ORDER BY date DESC, id DESC LIMIT 1)
                        ORDER BY s.class, s.roll_no
                    """)
                    rows = c.fetchall()
                    active = []
                    for name, roll, cls, adate, state in rows:
                        # Check if returned/cured
                        c.execute("SELECT 1 FROM attendance WHERE student_id=(SELECT id FROM students WHERE roll_no=?) AND status IN ('C', 'R') AND (date > ? OR (date = ? AND id > (SELECT id FROM attendance WHERE student_id=(SELECT id FROM students WHERE roll_no=?) AND status IN ('S','L') ORDER BY date DESC, id DESC LIMIT 1)))", (roll, adate, adate, roll))
                        if not c.fetchone():
                            active.append({"name": name, "rollNo": roll, "class": cls, "since": adate, "type": "Sick" if state == 'S' else "Leave"})
                    result = {"success": True, "data": active}

                elif action == "resolve_period":
                    cls = data.get("class")
                    period = data.get("period")
                    if not period.startswith("P"):
                        p_label = f"P{period}"
                    else:
                        p_label = period

                    date_str = data.get("date")
                    if date_str:
                        try:
                            weekday = dt.strptime(date_str, "%Y-%m-%d").weekday()
                        except:
                            weekday = get_ist_now().weekday()
                    else:
                        weekday = get_ist_now().weekday()
                    
                    # Check manual substitutions first
                    c.execute("""
                        SELECT subject, substitute_teacher_name, substitute_teacher_id, original_teacher_name, original_teacher_id
                        FROM manual_substitute_assignments
                        WHERE date=? AND class=? AND period=?
                        LIMIT 1
                    """, (date_str or get_ist_now().strftime("%Y-%m-%d"), cls, p_label))
                    sub_row = c.fetchone()
                    if sub_row:
                        is_own = str(sub_row[2]) == str(sub_row[4])
                        # Also get the timetable subject for the original teacher
                        c.execute("""
                            SELECT tt.subject
                            FROM timetable tt
                            WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? AND tt.teacher_id=?
                            LIMIT 1
                        """, (cls, weekday, p_label, sub_row[4]))
                        tt_row = c.fetchone()
                        timetable_subject = tt_row[0] if tt_row else sub_row[0]
                        # Get teacher codes
                        c.execute("SELECT teacher_code FROM teachers WHERE id=?", (sub_row[2],))
                        st_code_row = c.fetchone()
                        c.execute("SELECT teacher_code FROM teachers WHERE id=?", (sub_row[4],))
                        ot_code_row = c.fetchone()
                        result = {"success": True, "data": {"subject": sub_row[0], "teacher": sub_row[1], "teacherId": sub_row[2], "teacherCode": st_code_row[0] if st_code_row else None, "isSubstitute": True, "is_substitute": True, "originalTeacher": sub_row[3], "originalTeacherId": sub_row[4], "originalTeacherCode": ot_code_row[0] if ot_code_row else None, "is_own_substitute": is_own, "timetableSubject": timetable_subject}}
                    else:
                        c.execute("""
                            SELECT tt.subject, t.name, t.id, t.teacher_code
                            FROM timetable tt 
                            LEFT JOIN teachers t ON tt.teacher_id = t.id 
                            WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? LIMIT 1
                        """, (cls, weekday, p_label))
                        row = c.fetchone()
                        if row:
                            result = {"success": True, "data": {"subject": row[0], "teacher": row[1], "teacherId": row[2], "teacherCode": row[3]}}
                        else:
                            result = {"success": False, "message": f"No subject scheduled for {cls} in Period {p_label} today."}

                elif action == "get_teacher_subjects":
                    teacher_id = data.get("teacherId")
                    c.execute("SELECT class, subject, period FROM teacher_subjects WHERE teacher_id=?", (teacher_id,))
                    subjects = [{"class": r[0], "subject": r[1], "period": r[2]} for r in c.fetchall()]
                    result = {"success": True, "data": subjects}

                elif action == "get_teacher_profile":
                    teacher_id = data.get("teacher_id")
                    c.execute("SELECT name, username, class_teacher_of, subject FROM teachers WHERE id=?", (teacher_id,))
                    row = c.fetchone()
                    if not row:
                        result = {"success": False, "error": "Teacher not found."}
                    else:
                        name, username, class_teacher_of, main_subject = row
                        
                        # ── Role Detection ──
                        # Hardcoded: id=3 is Principal (JAFAR NURANI), id=1 is Vice Principal (JUNAID NURANI)
                        PRINCIPAL_ID = 3
                        VP_ID = 1
                        role = "Subject Teacher"
                        
                        if int(teacher_id) == PRINCIPAL_ID:
                            role = "Principal"
                        elif int(teacher_id) == VP_ID:
                            role = "Vice Principal"
                        else:
                            upper_name = str(name or "").upper()
                            upper_cto = str(class_teacher_of or "").upper()
                            if "PRINCIPAL" in upper_name or "PRINCIPAL" in upper_cto:
                                role = "Vice Principal" if ("VICE" in upper_name or "VICE" in upper_cto) else "Principal"
                            elif class_teacher_of and str(class_teacher_of) not in ("None", "", "DEVELOPER"):
                                role = "Class Teacher"
                        
                        # Fetch all subjects/classes this teacher teaches from timetable
                        c.execute("SELECT DISTINCT class, subject FROM timetable WHERE teacher_id=? ORDER BY class, subject", (teacher_id,))
                        tt_rows = c.fetchall()
                        subjects = [{"class": r[0], "subject": r[1]} for r in tt_rows]
                        
                        result = {
                            "success": True,
                            "data": {
                                "name": name,
                                "username": username,
                                "imageUrl": get_teacher_image_url(teacher_id),
                                "role": role,
                                "class_teacher_of": class_teacher_of if role in ("Class Teacher", "Vice Principal") else None,
                                "main_subject": main_subject,
                                "subjects": subjects
                            }
                        }

                elif action == "get_teacher_announcement":
                    teacher_id = str(data.get("teacher_id") or "").strip()
                    announcement_key = str(data.get("announcement_key") or "").strip()

                    if not teacher_id or not announcement_key:
                        result = {"success": False, "message": "Teacher and announcement are required."}
                    else:
                        c.execute("""
                            SELECT dismissed_at
                            FROM teacher_announcements
                            WHERE teacher_id=? AND announcement_key=?
                        """, (teacher_id, announcement_key))
                        dismissed = c.fetchone()
                        result = {
                            "success": True,
                            "data": {
                                "announcementKey": announcement_key,
                                "shouldShow": dismissed is None,
                                "dismissedAt": dismissed[0] if dismissed else None
                            }
                        }

                elif action == "dismiss_teacher_announcement":
                    teacher_id = str(data.get("teacher_id") or "").strip()
                    announcement_key = str(data.get("announcement_key") or "").strip()

                    if not teacher_id or not announcement_key:
                        result = {"success": False, "message": "Teacher and announcement are required."}
                    else:
                        dismissed_at = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                        c.execute("""
                            INSERT OR REPLACE INTO teacher_announcements
                                (teacher_id, announcement_key, dismissed_at)
                            VALUES (?, ?, ?)
                        """, (teacher_id, announcement_key, dismissed_at))
                        conn.commit()
                        result = {
                            "success": True,
                            "data": {
                                "announcementKey": announcement_key,
                                "dismissedAt": dismissed_at
                            }
                        }

                elif action == "get_pending_teacher_announcement":
                    teacher_id = str(data.get("teacher_id") or "").strip()

                    if not teacher_id:
                        result = {"success": False, "message": "Teacher is required."}
                    else:
                        c.execute("""
                            SELECT id, announcement_key, heading, content, footer, active, created_at, updated_at, target_teacher_ids, type
                            FROM announcement_broadcasts ab
                            WHERE active=1
                              AND NOT EXISTS (
                                  SELECT 1
                                  FROM teacher_announcements ta
                                  WHERE ta.teacher_id=? AND ta.announcement_key=ab.announcement_key
                              )
                              AND (target_teacher_ids IS NULL OR target_teacher_ids = '' OR target_teacher_ids = '[]' OR target_teacher_ids LIKE '%' || ? || '%')
                            ORDER BY COALESCE(updated_at, created_at, '') DESC, id DESC
                            LIMIT 1
                        """, (teacher_id, teacher_id))
                        row = c.fetchone()
                        result = {
                            "success": True,
                            "data": None if not row else {
                                "id": row[0],
                                "announcementKey": row[1],
                                "heading": row[2],
                                "content": row[3],
                                "footer": row[4],
                                "active": bool(row[5]),
                                "createdAt": row[6],
                                "updatedAt": row[7],
                                "type": row[9] or "announcement"
                            }
                        }

                elif action == "get_teacher_profile_by_phone":
                    phone = str(data.get("phone", ""))
                    hardcoded_id = data.get("hardcoded_id")
                    
                    c.execute("SELECT id, name, username, class_teacher_of, subject FROM teachers WHERE phone=?", (phone,))
                    row = c.fetchone()
                    
                    if not row:
                        # Fallback: return minimal static profile if not in DB
                        is_vp = hardcoded_id == 999
                        result = {
                            "success": True,
                            "data": {
                                "name": "Vice Principal" if is_vp else "Principal",
                                "username": "vp" if is_vp else "principal",
                                "imageUrl": get_teacher_image_url(hardcoded_id),
                                "role": "Vice Principal" if is_vp else "Principal",
                                "class_teacher_of": "bs3" if is_vp else None,
                                "main_subject": "Administration & Teaching" if is_vp else "Administration",
                                "subjects": []
                            }
                        }
                    else:
                        real_id, name, username, class_teacher_of, main_subject = row
                        
                        # Role is always forced from hardcoded_id
                        is_vp = hardcoded_id == 999
                        role = "Vice Principal" if is_vp else "Principal"
                        
                        # Fetch all subjects/classes this teacher teaches from timetable
                        c.execute("SELECT DISTINCT class, subject FROM timetable WHERE teacher_id=? ORDER BY class, subject", (real_id,))
                        tt_rows = c.fetchall()
                        subjects = [{"class": r[0], "subject": r[1]} for r in tt_rows]
                        
                        result = {
                            "success": True,
                            "data": {
                                "name": name,
                                "username": username or ("vp" if is_vp else "principal"),
                                "role": role,
                                "class_teacher_of": "bs3" if is_vp else None,
                                "main_subject": main_subject or ("Administration & Teaching" if is_vp else "Administration"),
                                "subjects": subjects
                            }
                        }

                elif action == "get_teaching_stats":
                    teacher_id = data.get("teacher_id")
                    c.execute("SELECT name FROM teachers WHERE id=?", (teacher_id,))
                    t_row = c.fetchone()
                    if not t_row:
                        result = {"success": False, "error": "Teacher not found."}
                    else:
                        teacher_name = t_row[0]
                        
                        # Get regular classes
                        c.execute("""
                            SELECT date, class, period 
                            FROM period_attendance 
                            WHERE teacher_id=? 
                            GROUP BY date, class, period
                        """, (teacher_id,))
                        reg_rows = c.fetchall()
                        
                        # Get extra classes (prefer teacher_id match for reliability)
                        # NOTE: one extra_classes row == one session. Do NOT group by
                        # date/class/period here - a teacher can take two extra classes
                        # for the same class on the same day, and grouping them made
                        # them count as one.
                        c.execute("""
                            SELECT date, class, period 
                            FROM extra_classes 
                            WHERE teacher_id=?
                            ORDER BY date, id
                        """, (teacher_id,))
                        extra_rows = c.fetchall()
                        
                        combined = []
                        for r in reg_rows:
                            combined.append({"date": r[0], "class": r[1], "period": r[2], "type": "regular"})
                        for r in extra_rows:
                            combined.append({"date": r[0], "class": r[1], "period": r[2], "type": "extra"})
                        
                        now_ist = get_ist_now()
                        today_str = now_ist.strftime("%Y-%m-%d")
                        current_year, current_week, _ = now_ist.isocalendar()
                        
                        today_count = 0
                        week_count = 0
                        month_count = 0
                        year_count = 0
                        all_time_count = len(combined)
                        
                        reg_count = 0
                        extra_count = 0
                        
                        class_counts = {}
                        day_counts = {}
                        
                        for item in combined:
                            c_date = item["date"]
                            c_class = item["class"]
                            c_type = item["type"]
                            
                            # Increment type counts
                            if c_type == "regular":
                                reg_count += 1
                            else:
                                extra_count += 1
                                
                            # Class name counts
                            class_counts[c_class] = class_counts.get(c_class, 0) + 1
                            
                            # Parse date for calculations
                            try:
                                c_dt = dt.strptime(c_date, "%Y-%m-%d")
                                # Today
                                if c_date == today_str:
                                    today_count += 1
                                # Week
                                c_year, c_week, _ = c_dt.isocalendar()
                                if c_year == current_year and c_week == current_week:
                                    week_count += 1
                                # Month
                                if c_date.startswith(now_ist.strftime("%Y-%m-")):
                                    month_count += 1
                                # Year
                                if c_date.startswith(now_ist.strftime("%Y-")):
                                    year_count += 1
                                
                                # Weekday name
                                day_name = c_dt.strftime("%A")
                                day_counts[day_name] = day_counts.get(day_name, 0) + 1
                            except Exception as e:
                                pass
                        
                        # Build per-class stats (regular/extra counts + last date)
                        class_stats = {}
                        for item in combined:
                            cc = item["class"]
                            if cc not in class_stats:
                                class_stats[cc] = {"class": cc, "total": 0, "regular": 0, "extra": 0, "lastDate": item["date"]}
                            class_stats[cc]["total"] += 1
                            if item["type"] == "regular":
                                class_stats[cc]["regular"] += 1
                            else:
                                class_stats[cc]["extra"] += 1
                            # Track most recent date
                            if item["date"] > class_stats[cc]["lastDate"]:
                                class_stats[cc]["lastDate"] = item["date"]

                        # Sort by total count descending (most classes first)
                        class_history = sorted(class_stats.values(), key=lambda x: x["total"], reverse=True)

                        # Most taught class
                        most_taught = "-"
                        if class_counts:
                            most_taught = max(class_counts, key=class_counts.get)
                            
                        # Most active day
                        most_active_day = "-"
                        if day_counts:
                            most_active_day = max(day_counts, key=day_counts.get)
                            
                        # Last class conducted
                        last_class_str = "-"
                        if combined:
                            def sort_key(c_item):
                                p = c_item["period"]
                                p_num = 0
                                if p.startswith("P") and p[1:].isdigit():
                                    p_num = int(p[1:])
                                elif p == "Extra":
                                    p_num = 8
                                elif p == "Web":
                                    p_num = 9
                                return (c_item["date"], p_num)
                            
                            sorted_combined = sorted(combined, key=sort_key)
                            last_item = sorted_combined[-1]
                            
                            l_date = last_item["date"]
                            l_period = last_item["period"]
                            
                            period_display = l_period
                            if l_period.startswith("P") and l_period[1:].isdigit():
                                period_display = f"Period {l_period[1:]}"
                                
                            if l_date == today_str:
                                last_class_str = f"Today {period_display}"
                            else:
                                yesterday_str = (now_ist - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
                                if l_date == yesterday_str:
                                    last_class_str = f"Yesterday {period_display}"
                                else:
                                    try:
                                        parsed_l = dt.strptime(l_date, "%Y-%m-%d")
                                        last_class_str = f"{parsed_l.strftime('%b %d, %Y')} {period_display}"
                                    except:
                                        last_class_str = f"{l_date} {period_display}"
                        
                        result = {
                            "success": True,
                            "data": {
                                "today": today_count,
                                "thisWeek": week_count,
                                "thisMonth": month_count,
                                "thisYear": year_count,
                                "allTime": all_time_count,
                                "regularClasses": reg_count,
                                "extraClasses": extra_count,
                                "lastClassConducted": last_class_str,
                                "mostTaughtClass": most_taught,
                                "mostActiveDay": most_active_day,
                                "classHistory": class_history
                            }
                        }

# calculate_syllabus_analytics is defined above the main action loop block.

                elif action == "get_syllabus_configs":
                    teacher_id = data.get("teacher_id")
                    class_filter = data.get("class")
                    subject_filter = data.get("subject")
                    
                    # Fetch configurations
                    query = """
                        SELECT sc.id, sc.class, sc.subject, sc.teacher_id, t.name as teacher_name,
                               sc.academic_year, sc.semester, sc.book_name, sc.start_page, sc.end_page, sc.created_at,
                               sc.tracking_type
                        FROM syllabus_configs sc
                        JOIN teachers t ON sc.teacher_id = t.id
                        WHERE 1=1
                    """
                    params = []
                    
                    if teacher_id:
                        query += " AND sc.teacher_id = ?"
                        params.append(teacher_id)
                    if class_filter:
                        query += " AND sc.class = ?"
                        params.append(class_filter)
                    if subject_filter:
                        query += " AND sc.subject = ?"
                        params.append(subject_filter)
                        
                    c.execute(query, tuple(params))
                    rows = c.fetchall()
                    
                    configs = []
                    for r in rows:
                        config_id, cls, subj, t_id, t_name, acad_yr, sem, bk_name, start_p, end_p, created_at, tracking_type = r
                        
                        # Get latest progress
                        c.execute("SELECT current_page FROM syllabus_progress WHERE syllabus_config_id=? ORDER BY id DESC LIMIT 1", (config_id,))
                        prog_row = c.fetchone()
                        curr_p = prog_row[0] if prog_row else None
                        
                        analytics = calculate_syllabus_analytics(c, config_id, start_p, end_p, curr_p, created_at)
                        
                        configs.append({
                            "id": config_id,
                            "class": cls,
                            "subject": subj,
                            "teacherId": t_id,
                            "teacherName": t_name,
                            "academicYear": acad_yr,
                            "semester": sem,
                            "bookName": bk_name or "",
                            "trackingType": tracking_type or "page",
                            **analytics
                        })
                        
                    result = {"success": True, "data": configs}

                elif action == "save_syllabus_config":
                    config_id = data.get("id")
                    cls = data.get("class")
                    subj = data.get("subject")
                    teacher_id = data.get("teacher_id")
                    academic_year = data.get("academic_year")
                    semester = data.get("semester")
                    book_name = data.get("book_name")
                    start_page = int(data.get("start_page", 1))
                    end_page = int(data.get("end_page", 1))
                    targets = data.get("targets", []) # list of {"month": str, "target_end_page": int}
                    tracking_type = 'hadith' if subj and 'مِشْكَاةُ' in subj else 'page'

                    if config_id:
                        c.execute("""
                            UPDATE syllabus_configs
                            SET class=?, subject=?, teacher_id=?, academic_year=?, semester=?, book_name=?, start_page=?, end_page=?, tracking_type=?
                            WHERE id=?
                        """, (cls, subj, teacher_id, academic_year, semester, book_name, start_page, end_page, tracking_type, config_id))
                    else:
                        c.execute("""
                            INSERT INTO syllabus_configs (class, subject, teacher_id, academic_year, semester, book_name, start_page, end_page, tracking_type)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (cls, subj, teacher_id, academic_year, semester, book_name, start_page, end_page, tracking_type))
                        config_id = c.lastrowid
                        
                    # Delete existing targets
                    c.execute("DELETE FROM syllabus_monthly_targets WHERE syllabus_config_id=?", (config_id,))
                    
                    # Insert new targets
                    for t in targets:
                        m = t.get("month")
                        tp = int(t.get("target_end_page", 0))
                        if m and tp:
                            c.execute("""
                                INSERT INTO syllabus_monthly_targets (syllabus_config_id, month, target_end_page)
                                VALUES (?, ?, ?)
                            """, (config_id, m, tp))
                            
                    conn.commit()
                    result = {"success": True, "message": "Syllabus configuration saved successfully.", "id": config_id}

                elif action == "update_syllabus_progress":
                    config_id = data.get("syllabus_config_id")
                    current_page = int(data.get("current_page"))
                    teacher_id = data.get("teacher_id")
                    
                    c.execute("""
                        INSERT INTO syllabus_progress (syllabus_config_id, current_page, updated_by)
                        VALUES (?, ?, ?)
                    """, (config_id, current_page, teacher_id))
                    
                    conn.commit()
                    result = {"success": True, "message": "Syllabus progress updated successfully."}

                elif action == "delete_syllabus_config":
                    config_id = data.get("id")
                    c.execute("DELETE FROM syllabus_progress WHERE syllabus_config_id=?", (config_id,))
                    c.execute("DELETE FROM syllabus_monthly_targets WHERE syllabus_config_id=?", (config_id,))
                    c.execute("DELETE FROM syllabus_configs WHERE id=?", (config_id,))
                    conn.commit()
                    result = {"success": True, "message": "Syllabus configuration deleted successfully."}

                elif action == "get_teachers_list":
                    # Fetch teachers
                    c.execute("SELECT id, name, username, teacher_code, class_teacher_of, subject, role, is_teacher FROM teachers ORDER BY name")
                    rows = c.fetchall()
                    
                    include_all = data.get("include_all") in (True, "true", 1)
                    teachers_list = []
                    for r in rows:
                        tid, tname, tuname, tcode, tcto, tsubj, db_role, is_teacher = r
                        
                        trole = db_role or "Subject Teacher"
                        if str(tcto).upper() == "PRINCIPAL" or str(tname).upper() == "PRINCIPAL":
                            trole = "Principal"
                        elif tcto and str(tcto) not in ("None", "", "DEVELOPER"):
                            trole = "Class Teacher"
                        
                        is_teacher_flag = is_teacher if is_teacher is not None else (0 if str(trole).lower() in ["staff", "office staff", "non-teaching staff", "other staff", "accountant", "librarian", "driver", "security", "admin"] else 1)
                        
                        if include_all or is_teacher_flag == 1:
                            teachers_list.append({
                                "id": tid,
                                "name": tname,
                                "username": tuname,
                                "teacher_code": tcode,
                                "role": trole,
                                "class_teacher_of": tcto if trole == "Class Teacher" else None,
                                "subject": tsubj,
                                "is_teacher": is_teacher_flag
                            })
                    
                    result = {"success": True, "data": teachers_list}

                elif action == "get_full_timetable":
                    weekday = data.get("weekday", 0)
                    date_str = data.get("date") or get_ist_now().strftime("%Y-%m-%d")
                    try:
                        # Fetch manual substitutions only if the selected weekday matches the target date's weekday
                        sub_map = {}
                        try:
                            target_dt = dt.strptime(date_str, "%Y-%m-%d")
                            target_weekday = target_dt.weekday()
                        except Exception:
                            target_weekday = -1

                        if target_weekday == weekday:
                            c.execute("""
                                SELECT period, class, original_teacher_id, substitute_teacher_id, original_teacher_name, substitute_teacher_name, subject
                                FROM manual_substitute_assignments
                                WHERE date = ?
                            """, (date_str,))
                            for p, cl, ot_id, st_id, ot_name, st_name, subj in c.fetchall():
                                sub_map[(cl, p)] = {
                                    "substitute_teacher_id": st_id,
                                    "original_teacher_id": ot_id,
                                    "original_teacher_name": ot_name,
                                    "substitute_teacher_name": st_name,
                                    "subject": subj
                                }

                        c.execute("""
                            SELECT DISTINCT class FROM (
                                SELECT class FROM students WHERE class IS NOT NULL AND class != ''
                                UNION SELECT class FROM timetable WHERE class IS NOT NULL AND class != ''
                            ) ORDER BY CASE class
                                WHEN 'HS1' THEN 1 WHEN 'HSU1' THEN 2 WHEN 'HS2' THEN 3 WHEN 'HSU2' THEN 4
                                WHEN 'BS1' THEN 5 WHEN 'BSU1' THEN 6 WHEN 'BS2' THEN 7 WHEN 'BS3' THEN 8
                                WHEN 'BS4' THEN 9 WHEN 'BS5' THEN 10 ELSE 99 END
                        """)
                        classes = [r[0] for r in c.fetchall()]
                        
                        full_tt = []
                        for cls in classes:
                            periods_dict = {}
                            for p in ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]:
                                sub = sub_map.get((cls, p))
                                if sub:
                                    # Get the timetable subject for the original teacher
                                    c.execute("""
                                        SELECT tt.subject
                                        FROM timetable tt
                                        WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? AND tt.teacher_id=?
                                        LIMIT 1
                                    """, (cls, weekday, p, sub["original_teacher_id"]))
                                    tt_subj_row = c.fetchone()
                                    timetable_subject = tt_subj_row[0] if tt_subj_row else sub["subject"]
                                    # Get teacher codes
                                    c.execute("SELECT teacher_code FROM teachers WHERE id=?", (sub["substitute_teacher_id"],))
                                    st_code_row = c.fetchone()
                                    c.execute("SELECT teacher_code FROM teachers WHERE id=?", (sub["original_teacher_id"],))
                                    ot_code_row = c.fetchone()
                                    periods_dict[p] = {
                                        "subject": sub["subject"],
                                        "teacher": sub["substitute_teacher_name"],
                                        "teacherCode": st_code_row[0] if st_code_row else None,
                                        "isSubstitute": True,
                                        "is_substitute": True,
                                        "is_own_substitute": sub["original_teacher_id"] == sub["substitute_teacher_id"],
                                        "originalTeacher": sub["original_teacher_name"],
                                        "originalTeacherId": sub["original_teacher_id"],
                                        "originalTeacherCode": ot_code_row[0] if ot_code_row else None,
                                        "substituteTeacherId": sub["substitute_teacher_id"],
                                        "timetableSubject": timetable_subject
                                    }
                                else:
                                    c.execute("""
                                        SELECT tt.subject, t.name, tt.teacher_id, t.teacher_code
                                        FROM timetable tt 
                                        LEFT JOIN teachers t ON tt.teacher_id = t.id 
                                        WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? LIMIT 1
                                    """, (cls, weekday, p))
                                    row = c.fetchone()
                                    periods_dict[p] = {"subject": row[0], "teacher": row[1], "teacherId": row[2], "teacherCode": row[3]} if row else None
                            full_tt.append({"class": cls, "periods": periods_dict})
                        
                        result = {"success": True, "data": full_tt}
                    except Exception as e:
                        result = {"success": False, "message": f"Timetable Query Error: {str(e)}"}

                elif action == "get_subjects":
                    c.execute("""
                        SELECT DISTINCT subject FROM timetable 
                        WHERE subject IS NOT NULL AND subject != ''
                        ORDER BY subject
                    """)
                    subjects = [{"id": r[0], "name": r[0]} for r in c.fetchall()]
                    if not subjects:
                        subjects = [{"id": "General", "name": "General"}]
                    result = {"success": True, "data": subjects}

                elif action == "mark_attendance":
                    class_id = data.get("classId")
                    teacher_id = data.get("teacher_id", 1)
                    records = data.get("records", [])
                    allow_health_override = data.get("allowHealthOverride") is True
                    
                    # --- Feature: Date Selection ---
                    date_str = data.get("date")
                    if date_str:
                        date = date_str
                    else:
                        date = get_ist_now().strftime("%Y-%m-%d")
                    
                    try:
                        target_dt = dt.strptime(date, "%Y-%m-%d")
                        weekday = target_dt.weekday()
                    except:
                        target_dt = get_ist_now()
                        date = target_dt.strftime("%Y-%m-%d")
                        weekday = target_dt.weekday()

                    # --- Feature: Multi-Period ---
                    periods_list = data.get("periods", [])
                    if not periods_list:
                        single_period = data.get("period", "Web")
                        periods_list = [single_period]

                    p_labels = []
                    for pr in periods_list:
                        p_str = str(pr).strip()
                        if not p_str.startswith("P"):
                            p_labels.append(f"P{p_str}")
                        else:
                            p_labels.append(p_str)

                    success_periods = []
                    already_marked = []

                    for p_label in p_labels:
                        # Duplicate check per period
                        c.execute("""
                            SELECT COUNT(*) FROM period_attendance
                            WHERE class=? AND period=? AND date=?
                        """, (class_id, p_label, date))
                        already_count = c.fetchone()[0]
                        if already_count > 0:
                            already_marked.append(p_label)
                            continue

                        # Find subject for this period/weekday
                        c.execute("SELECT subject FROM timetable WHERE class=? AND weekday=? AND period_label=? LIMIT 1", (class_id, weekday, p_label))
                        row = c.fetchone()
                        subject_id = row[0] if row else "General"

                        for rec in records:
                            student_id = rec.get("studentId")
                            status_map = {"present": "P", "absent": "A", "special_leave": "SL", "sick": "S", "leave": "L"}
                            requested_status = status_map.get(rec.get("status"), "A")
                            
                            health_status = get_student_current_status(c, student_id)
                            final_status = requested_status if allow_health_override or health_status not in ('S', 'L') else 'A'

                            c.execute("""
                                INSERT INTO period_attendance (date, class, period, student_id, status, teacher_id)
                                VALUES (?, ?, ?, ?, ?, ?)
                            """, (date, class_id, p_label, student_id, final_status, teacher_id))
                        
                        success_periods.append(p_label)

                    current_lesson_page = data.get("currentLessonPage")
                    if current_lesson_page:
                        try:
                            c.execute("""
                                SELECT id FROM syllabus_configs 
                                WHERE class = ? AND subject = ? AND teacher_id = ?
                                LIMIT 1
                            """, (class_id, subject_id, teacher_id))
                            config_row = c.fetchone()
                            if config_row:
                                c.execute("""
                                    INSERT INTO syllabus_progress (syllabus_config_id, current_page, updated_by)
                                    VALUES (?, ?, ?)
                                """, (config_row[0], int(current_lesson_page), teacher_id))
                        except Exception as ex:
                            print(f"[MARK_ATTENDANCE] Failed to update syllabus progress: {ex}")

                    conn.commit()
                    
                    if not success_periods and already_marked:
                        result = {
                            "success": False,
                            "duplicate": True,
                            "error": f"Attendance already marked for {', '.join(already_marked)}."
                        }
                    else:
                        msg = f"Attendance marked for {', '.join(success_periods)}."
                        if already_marked:
                            msg += f" (Note: {', '.join(already_marked)} were already marked and skipped)"
                        result = {
                            "success": True,
                            "message": msg,
                            "marked": success_periods
                        }

                elif action == "get_last_attendance":
                    teacher_id = data.get("teacher_id")
                    
                    # 1. Get the very last attendance entry created by THIS teacher
                    # (study leave rows are excluded — they have their own flow)
                    c.execute("""
                        SELECT class, period, date, id FROM period_attendance
                        WHERE teacher_id=? AND period NOT LIKE 'SL%'
                        ORDER BY date DESC, id DESC LIMIT 1
                    """, (teacher_id,))
                    row = c.fetchone()
                    
                    if row:
                        class_id, period, date, row_id = row
                        
                        # 2. Check if ANY attendance was marked after this specific entry (any teacher)
                        # We use id and date to strictly ensure no NEWER record exists in the system.
                        c.execute("""
                            SELECT COUNT(*) FROM period_attendance
                            WHERE (date > ?) OR (date = ? AND id > ?)
                        """, (date, date, row_id))
                        newer_count = c.fetchone()[0]
                        
                        is_latest = (newer_count == 0)
                        
                        # 3. Resolve the subject name from the timetable for better UI
                        try:
                            weekday_idx = dt.strptime(date, "%Y-%m-%d").weekday()
                            c.execute("SELECT subject FROM timetable WHERE class=? AND weekday=? AND period_label=? LIMIT 1", (class_id, weekday_idx, period))
                            tt_row = c.fetchone()
                            subj_name = tt_row[0] if tt_row else ""
                        except:
                            subj_name = ""

                        result = {
                            "success": True,
                            "data": {
                                "classId": class_id,
                                "className": class_id,
                                "period": period,
                                "date": date,
                                "subjectName": subj_name,
                                "editable": is_latest
                            }
                        }
                    else:
                        result = {"success": True, "data": None}

                elif action == "get_marked_periods":
                    # --- NEW: Pre-check marked periods with teacher details for Seal UI ---
                    class_id = data.get("class")
                    date = data.get("date")

                    c.execute("""
                        SELECT DISTINCT pa.period, COALESCE(t.name, 'Admin') as name
                        FROM period_attendance pa
                        LEFT JOIN teachers t ON pa.teacher_id = t.id
                        WHERE pa.class=? AND pa.date=? AND pa.period NOT LIKE 'SL%'
                    """, (class_id, date))
                    rows = c.fetchall()
                    
                    marked_results = [{"period": r[0], "teacher": r[1]} for r in rows]
                    marked_periods = [r[0] for r in rows]
                    
                    result = {
                        "success": True,
                        "data": {
                            "marked_periods": marked_periods,
                            "marked_details": marked_results
                        }
                    }

                elif action == "edit_last_attendance":
                    # ── Feature 3: Edit last attendance ─────────────────────────
                    class_id  = data.get("classId")
                    period    = data.get("period")
                    edit_date = data.get("date")
                    teacher_id= data.get("teacher_id", 1)
                    records   = data.get("records", [])
                    allow_health_override = data.get("allowHealthOverride") is True

                    # Safety & Security: 
                    # 1. Fetch the actual record to check ownership
                    c.execute("""
                        SELECT teacher_id, id FROM period_attendance
                        WHERE class=? AND period=? AND date=?
                        ORDER BY id DESC LIMIT 1
                    """, (class_id, period, edit_date))
                    record = c.fetchone()
                    
                    if not record:
                        result = {"success": False, "error": "No attendance found to edit."}
                    elif record[0] != teacher_id:
                        result = {"success": False, "error": "Unauthorized: You did not mark this attendance."}
                    else:
                        # 2. Extra Security: Check if this is truly the LATEST entry in the system
                        rec_id = record[1]
                        c.execute("""
                            SELECT COUNT(*) FROM period_attendance
                            WHERE (date > ?) OR (date = ? AND id > ?)
                        """, (edit_date, edit_date, rec_id))
                        if c.fetchone()[0] > 0:
                            result = {"success": False, "error": "Unauthorized: A newer attendance has been marked."}
                        else:
                            now_ts = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                        for rec in records:
                            student_id = rec.get("studentId")
                            status_map = {"present": "P", "absent": "A", "special_leave": "SL", "sick": "S", "leave": "L"}
                            requested_status = status_map.get(rec.get("status"), "A")
                            
                            # BACKEND ENFORCEMENT: Check auto-absent for Sick/Leave
                            health_status = get_student_current_status(c, student_id)
                            if health_status in ('S', 'L') and not allow_health_override:
                                final_status = 'A'
                            else:
                                final_status = requested_status

                            c.execute("""
                                UPDATE period_attendance SET status=?, teacher_id=?
                                WHERE class=? AND period=? AND date=? AND student_id=?
                            """, (final_status, teacher_id, class_id, period, edit_date, student_id))

                        conn.commit()
                        result = {"success": True, "message": "Attendance updated successfully."}

                elif action == "delete_last_attendance":
                    class_id  = data.get("classId")
                    period    = data.get("period")
                    del_date  = data.get("date")
                    teacher_id= data.get("teacher_id", 1)

                    if not class_id or not period or not del_date:
                        result = {"success": False, "error": "Missing class, period, or date for deletion."}
                    else:
                        c.execute("""
                            SELECT teacher_id, id FROM period_attendance
                            WHERE class=? AND period=? AND date=?
                            ORDER BY id DESC LIMIT 1
                        """, (class_id, period, del_date))
                        record = c.fetchone()

                        if not record:
                            result = {"success": False, "error": "No attendance record found to delete."}
                        elif record[0] != teacher_id:
                            result = {"success": False, "error": "Unauthorized: You did not mark this attendance record."}
                        else:
                            c.execute("""
                                DELETE FROM period_attendance
                                WHERE class=? AND period=? AND date=? AND teacher_id=?
                            """, (class_id, period, del_date, teacher_id))
                            conn.commit()
                            result = {"success": True, "message": f"Attendance record for {class_id} ({period}) deleted successfully."}


                elif action == "get_extra_subjects":
                    # Return all known subjects for manual selection (only from timetable)
                    c.execute("""
                        SELECT DISTINCT subject FROM timetable
                        WHERE subject IS NOT NULL AND subject != ''
                        ORDER BY subject
                    """)
                    rows = c.fetchall()
                    subjects = [{"id": r[0], "name": r[0]} for r in rows]
                    if not subjects:
                        subjects = [{"id": "General", "name": "General"}]
                    result = {"success": True, "data": subjects}

                elif action == "get_subjects_by_class":
                    class_id = str(data.get("class_id") or "").strip()
                    if not class_id:
                        result = {"success": True, "data": []}
                    else:
                        c.execute("""
                            SELECT DISTINCT subject FROM timetable
                            WHERE UPPER(class) = UPPER(?) AND subject IS NOT NULL AND subject != ''
                            ORDER BY subject
                        """, (class_id,))
                        rows = c.fetchall()
                        subjects = [{"id": r[0], "name": r[0]} for r in rows]
                        result = {"success": True, "data": subjects}

                
                elif action == "get_extra_classes_report":
                    # === EXTRA CLASS REPORTING ===
                    # Filters: date (YYYY-MM-DD), teacher_id (optional), class_id (optional)
                    report_date = str(data.get("date") or get_ist_now().strftime("%Y-%m-%d")).strip()
                    teacher_id = data.get("teacherId")
                    class_id = data.get("classId")
                    
                    query = "SELECT id, date, class, subject, teacher, time, absent_rolls, period, teacher_id FROM extra_classes WHERE date=?"
                    params = [report_date]
                    
                    if class_id:
                        query += " AND class = ?"
                        params.append(class_id)
                        
                    if teacher_id:
                        query += " AND teacher_id = ?"
                        params.append(teacher_id)
                    
                    query += " ORDER BY time DESC, id DESC"
                    c.execute(query, tuple(params))
                    rows = c.fetchall()
                    
                    report_data = []
                    for r in rows:
                        ex_id, ex_date, ex_class, ex_subject, ex_teacher, ex_time, ex_absent, ex_period, ex_teacher_id = r
                        # Only rolls that still belong to this class count - orphan
                        # rolls left over from deleted/renamed students must not
                        # inflate the absent total. Keep the names too so the
                        # screen can show who was absent, not just a roll number.
                        c.execute("SELECT roll_no, name FROM students WHERE class=? ORDER BY roll_no", (ex_class,))
                        roster = [(str(roll).strip(), name) for roll, name in c.fetchall()]
                        class_rolls = {roll for roll, _ in roster}
                        name_by_roll = dict(roster)
                        cls_total = len(roster)

                        absent_raw = [x.strip() for x in (ex_absent or "").split(",") if x.strip()]
                        absentees = [
                            {"roll": roll, "name": name_by_roll[roll]}
                            for roll in absent_raw if roll in class_rolls
                        ]
                        absent_count = len(absentees)

                        # Sick / Leave breakdown for this date (same health rule the
                        # marking screen uses), so the card can show it.
                        sick_count = 0
                        leave_count = 0
                        if class_rolls:
                            c.execute("SELECT id FROM students WHERE class=?", (ex_class,))
                            for (sid,) in c.fetchall():
                                health = get_student_status_on_date(c, sid, ex_date)
                                if health == 'S':
                                    sick_count += 1
                                elif health == 'L':
                                    leave_count += 1

                        report_data.append({
                            "id": ex_id,
                            "date": ex_date,
                            "class": ex_class,
                            "subject": ex_subject,
                            "teacherName": ex_teacher,
                            "teacherId": ex_teacher_id,
                            "time": ex_time or "00:00",
                            "period": ex_period or "Extra",
                            "absentCount": absent_count,
                            "presentCount": max(0, cls_total - absent_count),
                            "totalStudents": cls_total,
                            "sickCount": sick_count,
                            "leaveCount": leave_count,
                            "absentees": absentees,
                            "absentRolls": absent_raw,
                            "orphanRolls": [x for x in absent_raw if x not in class_rolls]
                        })
                    result = {"success": True, "data": report_data}
                elif action == "mark_extra_attendance":
                    # === EXTRA CLASS ATTENDANCE MARKING ===
                    # Implementation lives in mark_extra_class_attendance()
                    result = mark_extra_class_attendance(c, conn, data)

                elif action == "get_health_list":
                    target_status = data.get("status") # 'S' or 'L'
                    
                    # Fetch latest status for every student who currently has target_status as their latest record
                    c.execute("""
                        SELECT s.roll_no, s.name, s.class
                        FROM students s
                        JOIN attendance a ON a.id = (
                            SELECT id FROM attendance 
                            WHERE student_id = s.id 
                            ORDER BY date DESC, id DESC 
                            LIMIT 1
                        )
                        WHERE a.status = ?
                        ORDER BY s.class, s.roll_no
                    """, (target_status,))
                    
                    rows = c.fetchall()
                    
                    # Group by class
                    grouped_data = {}
                    for roll, name, cls in rows:
                        if cls not in grouped_data:
                            grouped_data[cls] = []
                        grouped_data[cls].append({"roll_no": roll, "name": name})
                    
                    # Format for frontend
                    final_data = []
                    for cls in sorted(grouped_data.keys()):
                        final_data.append({
                            "class": cls,
                            "students": grouped_data[cls]
                        })
                    
                    result = {
                        "success": True,
                        "health_list": final_data,
                        "total_count": len(rows)
                    }

                elif action == "health_action":
                    action_type = data.get("type") # sick, leave, cure, return
                    roll_no = data.get("roll_no")
                    teacher_id = data.get("teacher_id")

                    # Roll number normalization: ensure it's a list or string of rolls
                    # The frontend sends a single roll number as string
                    
                    # 1. Fetch teacher info to identify sender for handle_message
                    c.execute("SELECT telegram_username, telegram_chat_id, name FROM teachers WHERE id=?", (teacher_id,))
                    t_row = c.fetchone()
                    if not t_row:
                        result = {"success": False, "error": "Teacher not found."}
                    else:
                        t_username, t_chat_id, t_name = t_row
                        
                        # Map internal action type to bot command prefix
                        cmd_map = {'sick': 's', 'leave': 'l', 'cure': 'c', 'return': 'r'}
                        cmd_prefix = cmd_map.get(action_type)
                        
                        if not cmd_prefix:
                            result = {"success": False, "error": f"Invalid health action: {action_type}"}
                        else:
                            # Construct the exact message the bot would receive, e.g. "s 101"
                            bot_command = f"{cmd_prefix} {roll_no}"
                            
                            notifications = []
                            def capture_notif(cid, msg):
                                notifications.append({"chat_id": str(cid), "message": msg})
                            
                            # Re-use existing handle_message logic, but trust the
                            # already-authenticated web user's teacher id.
                            reply = handle_message(t_username, t_chat_id or 12345, bot_command, capture_notif, trusted_teacher_id=teacher_id)
                            
                            # Determine success based on reply content
                            # Success patterns: "Marked Sick", "Recovered", "Returned", "Marked Leave"
                            # Failure patterns: "BLOCKED", "Unauthorized", "Not Found", etc.
                            success = True
                            low_reply = (reply or "").lower()
                            if reply.startswith("❌") or any(x in low_reply for x in ["access denied", "blocked", "not found", "invalid", "unauthorized"]):
                                success = False
                            
                            # Special case: If bot returns a help message or doesn't mention the action
                            if len(reply) > 500 or "choose an action" in low_reply:
                                success = False
                                reply = "Invalid student identifier or command format."

                            result = {
                                "success": success,
                                "reply": reply,
                                "message": reply,
                                "error": None if success else reply,
                                "notifications": notifications
                            }

                elif action == "get_admin_sessions":
                    c.execute("SELECT id, name, class_teacher_of, last_login, active_session_token, username, phone FROM teachers ORDER BY name")
                    rows = c.fetchall()
                    sessions = []
                    for r in rows:
                        sessions.append({
                            "id": r[0],
                            "name": r[1],
                            "class": r[2],
                            "last_login": r[3],
                            "session_active": bool(r[4]),
                            "username": r[5],
                            "password": r[6]
                        })
                    result = {"success": True, "sessions": sessions}

                elif action == "get_admin_activity_log":
                    report_date = str(data.get("date") or get_ist_now().strftime("%Y-%m-%d")).strip()

                    c.execute("""
                        SELECT id, name, username, class_teacher_of, last_login
                        FROM teachers
                        WHERE TRIM(COALESCE(active_session_token, '')) != ''
                        ORDER BY COALESCE(last_login, '') DESC, name COLLATE NOCASE
                    """)
                    active_rows = c.fetchall()
                    active_users = []
                    for tid, name, username, class_teacher_of, last_login in active_rows:
                        role = "Subject Teacher"
                        upper_name = str(name or "").upper()
                        upper_cto = str(class_teacher_of or "").upper()
                        if tid == 3:
                            role = "Principal"
                        elif tid == 1:
                            role = "Vice Principal"
                        elif "PRINCIPAL" in upper_name or "PRINCIPAL" in upper_cto:
                            role = "Vice Principal" if ("VICE" in upper_name or "VICE" in upper_cto) else "Principal"
                        elif class_teacher_of and str(class_teacher_of) not in ("None", "", "DEVELOPER"):
                            role = "Class Teacher"

                        active_users.append({
                            "id": tid,
                            "name": name,
                            "username": username,
                            "role": role,
                            "classTeacherOf": class_teacher_of,
                            "lastLogin": last_login,
                        })

                    actions = []

                    def append_action(sort_key, actor, username, action_type, summary, meta=""):
                        actions.append({
                            "sortKey": sort_key or "",
                            "timestamp": sort_key or "",
                            "actor": actor or "System",
                            "username": username or "",
                            "type": action_type,
                            "summary": summary,
                            "meta": meta,
                        })

                    c.execute("""
                        SELECT name, username, last_login
                        FROM teachers
                        WHERE last_login LIKE ?
                        ORDER BY last_login DESC
                    """, (f"{report_date}%",))
                    for name, username, last_login in c.fetchall():
                        time_label = last_login.split(" ")[1] if last_login and " " in last_login else "Today"
                        append_action(last_login, name, username, "Login", "Logged into the app", time_label)

                    c.execute("""
                        SELECT pa.teacher_id, t.name, t.username, pa.class, pa.period,
                               COUNT(*),
                               SUM(CASE WHEN pa.status='A' THEN 1 ELSE 0 END),
                               SUM(CASE WHEN pa.status='SL' THEN 1 ELSE 0 END),
                               SUM(CASE WHEN pa.status='S' THEN 1 ELSE 0 END),
                               SUM(CASE WHEN pa.status='L' THEN 1 ELSE 0 END)
                        FROM (
                            SELECT teacher_id, class, period, student_id, MAX(status) AS status
                            FROM period_attendance
                            WHERE date = ?
                            GROUP BY class, period, student_id
                        ) pa
                        LEFT JOIN teachers t ON pa.teacher_id = t.id
                        GROUP BY pa.teacher_id, pa.class, pa.period
                        ORDER BY pa.period DESC, pa.class ASC
                    """, (report_date,))
                    for teacher_id, name, username, cls, period, total_marked, absent_count, special_leave_count, sick_count, leave_count in c.fetchall():
                        meta_parts = [f"{total_marked} students"]
                        if absent_count:
                            meta_parts.append(f"{absent_count} absent")
                        if special_leave_count:
                            meta_parts.append(f"{special_leave_count} special leave")
                        if sick_count:
                            meta_parts.append(f"{sick_count} sick")
                        if leave_count:
                            meta_parts.append(f"{leave_count} leave")
                        append_action(
                            f"{report_date} {period}",
                            name,
                            username,
                            "Attendance",
                            f"Marked attendance for {cls} {period}",
                            " • ".join(meta_parts)
                        )

                    c.execute("""
                        SELECT a.created_at, t.name, t.username, a.class, a.status, COUNT(*)
                        FROM attendance a
                        LEFT JOIN teachers t ON a.marked_by = t.id
                        WHERE a.date = ? AND a.status IN ('S', 'L', 'C', 'R')
                        GROUP BY a.created_at, a.marked_by, a.class, a.status
                        ORDER BY COALESCE(a.created_at, '') DESC, a.id DESC
                    """, (report_date,))
                    status_labels = {'S': 'Marked sick', 'L': 'Marked leave', 'C': 'Marked cured', 'R': 'Marked returned'}
                    for created_at, name, username, cls, status, count in c.fetchall():
                        time_label = created_at.split(" ")[1] if created_at and " " in created_at else cls
                        append_action(
                            created_at or f"{report_date} 00:00:00",
                            name,
                            username,
                            "Health",
                            f"{status_labels.get(status, 'Updated health status')} for {cls}",
                            f"{count} student{'s' if count != 1 else ''} • {time_label}"
                        )

                    c.execute("""
                        SELECT created_at, teacher, class, subject, period, time
                        FROM extra_classes
                        WHERE date = ?
                        ORDER BY COALESCE(created_at, '') DESC
                    """, (report_date,))
                    for created_at, teacher_name, cls, subject, period, time_value in c.fetchall():
                        append_action(
                            created_at or f"{report_date} 00:00:00",
                            teacher_name,
                            "",
                            "Extra Class",
                            f"Recorded extra class for {cls} {period or 'Extra'}",
                            f"{subject} • {time_value or 'Today'}"
                        )

                    c.execute("""
                        SELECT created_at, substitute_teacher, actual_teacher, class, period, subject
                        FROM substitute_log
                        WHERE date = ?
                        ORDER BY COALESCE(created_at, '') DESC
                    """, (report_date,))
                    for created_at, substitute_teacher, actual_teacher, cls, period, subject in c.fetchall():
                        append_action(
                            created_at or f"{report_date} 00:00:00",
                            substitute_teacher,
                            "",
                            "Substitute",
                            f"Handled substitute class for {cls} {period}",
                            f"{subject} • Assigned teacher: {actual_teacher}"
                        )

                    actions.sort(key=lambda row: row.get("sortKey") or "", reverse=True)
                    for row in actions:
                        row["time"] = row["sortKey"].split(" ")[1] if " " in row["sortKey"] else row["sortKey"]
                        row.pop("sortKey", None)

                    result = {"success": True, "data": {"activeUsers": active_users, "actions": actions[:80]}}

                elif action == "get_admin_announcements":
                    c.execute("""
                        SELECT
                            ab.id,
                            ab.announcement_key,
                            ab.heading,
                            ab.content,
                            ab.footer,
                            ab.active,
                            ab.created_at,
                            ab.updated_at,
                            COUNT(ta.teacher_id) AS dismissed_count,
                            ab.target_teacher_ids,
                            ab.type
                        FROM announcement_broadcasts ab
                        LEFT JOIN teacher_announcements ta
                            ON ta.announcement_key=ab.announcement_key
                        GROUP BY ab.id
                        ORDER BY COALESCE(ab.updated_at, ab.created_at, '') DESC, ab.id DESC
                    """)
                    rows = c.fetchall()
                    result = {"success": True, "data": [
                        {
                            "id": r[0],
                            "announcementKey": r[1],
                            "heading": r[2],
                            "content": r[3],
                            "footer": r[4],
                            "active": bool(r[5]),
                            "createdAt": r[6],
                            "updatedAt": r[7],
                            "dismissedCount": r[8],
                            "targetTeacherIds": json.loads(r[9]) if r[9] else [],
                            "type": r[10] or "announcement",
                        }
                        for r in rows
                    ]}

                elif action == "get_announcement_viewers":
                    announcement_key = str(data.get("announcement_key") or "").strip()
                    if not announcement_key:
                        result = {"success": False, "message": "Announcement key is required."}
                    else:
                        c.execute("""
                            SELECT t.id, t.name, t.username, ta.dismissed_at
                            FROM teacher_announcements ta
                            JOIN teachers t ON ta.teacher_id = t.id OR ta.teacher_id = CAST(t.id AS TEXT)
                            WHERE ta.announcement_key = ?
                            ORDER BY ta.dismissed_at DESC
                        """, (announcement_key,))
                        rows = c.fetchall()
                        result = {"success": True, "data": [
                            {
                                "id": r[0],
                                "name": r[1],
                                "username": r[2],
                                "dismissedAt": r[3],
                            }
                            for r in rows
                        ]}

                elif action == "create_admin_announcement":
                    heading = str(data.get("heading") or "").strip()
                    content = str(data.get("content") or "").strip()
                    footer = str(data.get("footer") or "").strip()
                    active = 1 if data.get("active", True) else 0
                    ann_type = "blast" if str(data.get("type") or "").strip() == "blast" else "announcement"
                    target_ids = data.get("target_teacher_ids") or []
                    target_json = json.dumps(target_ids) if target_ids else None

                    if not heading or not content:
                        result = {"success": False, "message": "Heading and content are required."}
                    else:
                        import secrets
                        now = get_ist_now()
                        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
                        announcement_key = f"broadcast-{int(now.timestamp())}-{secrets.token_hex(4)}"
                        c.execute("""
                            INSERT INTO announcement_broadcasts
                                (announcement_key, heading, content, footer, active, type, target_teacher_ids, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (announcement_key, heading, content, footer, active, ann_type, target_json, now_str, now_str))
                        conn.commit()
                        result = {"success": True, "message": "Broadcast created.", "data": {"id": c.lastrowid, "announcementKey": announcement_key}}

                elif action == "update_admin_announcement":
                    announcement_id = data.get("announcement_id")
                    heading = str(data.get("heading") or "").strip()
                    content = str(data.get("content") or "").strip()
                    footer = str(data.get("footer") or "").strip()
                    active = 1 if data.get("active", True) else 0
                    type_provided = "type" in data
                    ann_type = "blast" if str(data.get("type") or "").strip() == "blast" else "announcement"
                    target_ids = data.get("target_teacher_ids") or []
                    target_json = json.dumps(target_ids) if target_ids else None

                    if not announcement_id or not heading or not content:
                        result = {"success": False, "message": "Announcement, heading and content are required."}
                    else:
                        now_str = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                        if type_provided:
                            c.execute("""
                                UPDATE announcement_broadcasts
                                SET heading=?, content=?, footer=?, active=?, type=?, target_teacher_ids=?, updated_at=?
                                WHERE id=?
                            """, (heading, content, footer, active, ann_type, target_json, now_str, announcement_id))
                        else:
                            c.execute("""
                                UPDATE announcement_broadcasts
                                SET heading=?, content=?, footer=?, active=?, target_teacher_ids=?, updated_at=?
                                WHERE id=?
                            """, (heading, content, footer, active, target_json, now_str, announcement_id))
                        conn.commit()
                        result = {"success": c.rowcount > 0, "message": "Broadcast updated." if c.rowcount > 0 else "Broadcast not found."}

                elif action == "revoke_all_admin_announcements":
                    c.execute("UPDATE announcement_broadcasts SET active=0, updated_at=?", (get_ist_now().strftime("%Y-%m-%d %H:%M:%S"),))
                    conn.commit()
                    result = {"success": True, "message": f"Revoked {c.rowcount} broadcast(s). Teachers will no longer see them."}

                elif action == "delete_admin_announcement":
                    announcement_id = data.get("announcement_id")

                    if not announcement_id:
                        result = {"success": False, "message": "Announcement is required."}
                    else:
                        c.execute("SELECT announcement_key FROM announcement_broadcasts WHERE id=?", (announcement_id,))
                        row = c.fetchone()
                        if not row:
                            result = {"success": False, "message": "Broadcast not found."}
                        else:
                            announcement_key = row[0]
                            c.execute("DELETE FROM teacher_announcements WHERE announcement_key=?", (announcement_key,))
                            c.execute("DELETE FROM announcement_broadcasts WHERE id=?", (announcement_id,))
                            conn.commit()
                            result = {"success": True, "message": "Broadcast deleted."}

                elif action == "get_admin_teachers":
                    c.execute("""
                        SELECT id, name, username, phone, class_teacher_of, subject, active_session_token, is_teacher
                        FROM teachers
                        ORDER BY name COLLATE NOCASE, username COLLATE NOCASE
                    """)
                    rows = c.fetchall()
                    teachers = []
                    for r in rows:
                        tid, name, username, phone, class_teacher_of, subject, active_session_token, is_teacher_val = r
                        teachers.append({
                            "id": tid,
                            "name": name,
                            "username": username,
                            "imageUrl": get_teacher_image_url(tid),
                            "hasPassword": bool(str(phone or "").strip()),
                            "password": str(phone or "").strip() or "staffcouncil",
                            "passwordStatus": "Has password" if str(phone or "").strip() else "Using default",
                            "classTeacherOf": class_teacher_of,
                            "subject": subject,
                            "sessionActive": bool(active_session_token),
                            "is_teacher": is_teacher_val if is_teacher_val is not None else 1
                        })
                    result = {"success": True, "data": teachers}

                elif action == "get_teacher_by_id":
                    target_tid = data.get("teacher_id")
                    c.execute("SELECT id, name, username, role, is_teacher FROM teachers WHERE id=?", (target_tid,))
                    trow = c.fetchone()
                    if trow:
                        result = {"success": True, "teacher": {"id": trow[0], "name": trow[1], "username": trow[2], "role": trow[3], "is_teacher": trow[4] if trow[4] is not None else 1}}
                    else:
                        result = {"success": False, "message": "Teacher not found."}

                elif action == "create_teacher":
                    name = str(data.get("name") or "").strip()
                    username = str(data.get("username") or "").strip().lower()
                    password = str(data.get("password") or "").strip()
                    is_teacher_raw = data.get("is_teacher")
                    is_teacher = 1 if (is_teacher_raw in (1, "1", True, "true")) else (0 if is_teacher_raw in (0, "0", False, "false") else 1)

                    if not name:
                        result = {"success": False, "message": "Teacher name is required."}
                    elif not username:
                        result = {"success": False, "message": "Username is required."}
                    else:
                        c.execute("SELECT id FROM teachers WHERE LOWER(username)=?", (username,))
                        if c.fetchone():
                            result = {"success": False, "message": "Username already exists."}
                        else:
                            c.execute("""
                                INSERT INTO teachers (name, username, phone, class_teacher_of, subject, is_teacher)
                                VALUES (?, ?, ?, '', 'General', ?)
                            """, (name, username, password, is_teacher))
                            conn.commit()
                            result = {"success": True, "message": "Teacher created successfully."}

                elif action == "update_teacher":
                    teacher_id = data.get("teacherId")
                    name = str(data.get("name") or "").strip()
                    username = str(data.get("username") or "").strip().lower()
                    password = data.get("password")
                    is_teacher_raw = data.get("is_teacher")

                    if not teacher_id:
                        result = {"success": False, "message": "Teacher ID is required."}
                    elif not name:
                        result = {"success": False, "message": "Teacher name is required."}
                    elif not username:
                        result = {"success": False, "message": "Username is required."}
                    else:
                        c.execute("SELECT id FROM teachers WHERE id=?", (teacher_id,))
                        if not c.fetchone():
                            result = {"success": False, "message": "Teacher not found."}
                        else:
                            c.execute("SELECT id FROM teachers WHERE LOWER(username)=? AND id != ?", (username, teacher_id))
                            if c.fetchone():
                                result = {"success": False, "message": "Username already exists."}
                            else:
                                if is_teacher_raw is not None:
                                    is_teacher = 1 if (is_teacher_raw in (1, "1", True, "true")) else 0
                                    if password is not None and str(password).strip() != "":
                                        c.execute("UPDATE teachers SET name=?, username=?, phone=?, is_teacher=? WHERE id=?", (name, username, str(password).strip(), is_teacher, teacher_id))
                                    else:
                                        c.execute("UPDATE teachers SET name=?, username=?, is_teacher=? WHERE id=?", (name, username, is_teacher, teacher_id))
                                else:
                                    if password is not None and str(password).strip() != "":
                                        c.execute("UPDATE teachers SET name=?, username=?, phone=? WHERE id=?", (name, username, str(password).strip(), teacher_id))
                                    else:
                                        c.execute("UPDATE teachers SET name=?, username=? WHERE id=?", (name, username, teacher_id))
                                conn.commit()
                                result = {"success": True, "message": "Teacher updated successfully."}

                elif action == "delete_teacher":
                    teacher_id = data.get("teacherId")

                    if not teacher_id:
                        result = {"success": False, "message": "Teacher ID is required."}
                    else:
                        c.execute("SELECT id FROM teachers WHERE id=?", (teacher_id,))
                        if not c.fetchone():
                            result = {"success": False, "message": "Teacher not found."}
                        else:
                            c.execute("DELETE FROM teacher_subjects WHERE teacher_id=?", (teacher_id,))
                            c.execute("UPDATE timetable SET teacher_id=NULL WHERE teacher_id=?", (teacher_id,))
                            c.execute("DELETE FROM teachers WHERE id=?", (teacher_id,))
                            conn.commit()
                            result = {"success": True, "message": "Teacher deleted successfully."}

                elif action == "get_admin_timetable":
                    weekday = int(data.get("weekday", 0))

                    c.execute("""
                        SELECT DISTINCT class FROM (
                            SELECT class FROM students WHERE class IS NOT NULL AND class != ''
                            UNION
                            SELECT class FROM timetable WHERE class IS NOT NULL AND class != ''
                        )
                        ORDER BY CASE class
                            WHEN 'HS1' THEN 1 WHEN 'HSU1' THEN 2 WHEN 'HS2' THEN 3 WHEN 'HSU2' THEN 4
                            WHEN 'BS1' THEN 5 WHEN 'BSU1' THEN 6 WHEN 'BS2' THEN 7 WHEN 'BS3' THEN 8
                            WHEN 'BS4' THEN 9 WHEN 'BS5' THEN 10 ELSE 99 END
                    """)
                    classes = [r[0] for r in c.fetchall()]

                    timetable_rows = []
                    for cls in classes:
                        periods_dict = {}
                        for p in ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]:
                            c.execute("""
                                SELECT tt.subject, tt.teacher_id, t.name
                                FROM timetable tt
                                LEFT JOIN teachers t ON tt.teacher_id = t.id
                                WHERE tt.class=? AND tt.weekday=? AND tt.period_label=? LIMIT 1
                            """, (cls, weekday, p))
                            row = c.fetchone()
                            periods_dict[p] = {
                                "subject": row[0] if row else "",
                                "teacherId": row[1] if row else None,
                                "teacher": row[2] if row else "",
                            }
                        timetable_rows.append({"class": cls, "periods": periods_dict})

                    result = {"success": True, "data": timetable_rows}

                elif action == "get_teacher_subject_options":
                    teacher_id = data.get("teacherId")

                    c.execute("""
                        SELECT DISTINCT subject
                        FROM timetable
                        WHERE teacher_id=?
                          AND subject IS NOT NULL
                          AND TRIM(subject) != ''
                        ORDER BY subject COLLATE NOCASE
                    """, (teacher_id,))
                    subjects = [r[0] for r in c.fetchall()]
                    result = {"success": True, "data": subjects}

                elif action == "update_timetable_period":
                    class_id = str(data.get("classId") or "").strip()
                    weekday = data.get("weekday")
                    period_label = str(data.get("period") or "").strip().upper()
                    teacher_id = data.get("teacherId")
                    subject = str(data.get("subject") or "").strip()

                    if not class_id:
                        result = {"success": False, "message": "Class is required."}
                    elif weekday is None or weekday == "":
                        result = {"success": False, "message": "Weekday is required."}
                    elif not period_label:
                        result = {"success": False, "message": "Period is required."}
                    elif not teacher_id or not subject:
                        c.execute("DELETE FROM timetable WHERE class=? AND weekday=? AND period_label=?", (class_id, int(weekday), period_label))
                        conn.commit()
                        result = {"success": True, "message": "Timetable entry cleared."}
                    else:
                        c.execute("""
                            SELECT 1
                            FROM (
                                SELECT subject FROM teacher_subjects WHERE teacher_id=?
                                UNION
                                SELECT subject FROM timetable WHERE teacher_id=?
                                UNION
                                SELECT subject FROM teachers WHERE id=?
                            )
                            WHERE TRIM(COALESCE(subject, '')) != '' AND subject=?
                            LIMIT 1
                        """, (teacher_id, teacher_id, teacher_id, subject))
                        if not c.fetchone():
                            c.execute("""
                                INSERT INTO teacher_subjects (teacher_id, class, subject, period)
                                VALUES (?, ?, ?, ?)
                            """, (teacher_id, class_id, subject, period_label))

                        c.execute("SELECT id FROM timetable WHERE class=? AND weekday=? AND period_label=? LIMIT 1", (class_id, int(weekday), period_label))
                        existing = c.fetchone()
                        if existing:
                            c.execute("""
                                UPDATE timetable
                                SET subject=?, teacher_id=?
                                WHERE id=?
                            """, (subject, teacher_id, existing[0]))
                        else:
                            c.execute("""
                                INSERT INTO timetable (class, weekday, period_label, subject, teacher_id)
                                VALUES (?, ?, ?, ?, ?)
                            """, (class_id, int(weekday), period_label, subject, teacher_id))
                        conn.commit()
                        result = {"success": True, "message": "Timetable updated successfully."}

                elif action == "update_credentials":
                    target_tid = data.get("teacher_id")
                    new_username = str(data.get("username", "")).lower().strip()
                    new_password = str(data.get("password", "")).strip()

                    if not new_username or not new_password:
                        result = {"success": False, "error": "Username and password cannot be empty."}
                    else:
                        # Check if duplicate username
                        c.execute("SELECT id FROM teachers WHERE LOWER(username)=? AND id != ?", (new_username, target_tid))
                        if c.fetchone():
                            result = {"success": False, "error": "Username already taken."}
                        else:
                            c.execute("UPDATE teachers SET username=?, phone=? WHERE id=?", (new_username, new_password, target_tid))
                            conn.commit()
                            result = {"success": True, "message": "Credentials updated successfully."}

                elif action == "revoke_session":
                    target_tid = data.get("teacher_id")
                    c.execute("UPDATE teachers SET active_session_token=NULL WHERE id=?", (target_tid,))
                    conn.commit()
                    result = {"success": True, "message": "Session revoked successfully"}

                elif action == "get_system_info":
                    c.execute("SELECT COUNT(*) FROM students")
                    student_count = c.fetchone()[0]
                    c.execute("SELECT COUNT(*) FROM teachers")
                    teacher_count = c.fetchone()[0]
                    c.execute("SELECT COUNT(DISTINCT date || '-' || period || '-' || class) FROM period_attendance")
                    total_classes = c.fetchone()[0]
                    
                    result = {
                        "success": True,
                        "data": {
                            "dbPath": DB_NAME,
                            "totalStudents": student_count,
                            "totalTeachers": teacher_count,
                            "totalClasses": total_classes,
                            "currentTime": get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                        }
                    }

                elif action == "get_admin_config":
                    c.execute("SELECT value FROM system_settings WHERE key='admin_password'")
                    row = c.fetchone()
                    result = {
                        "success": True,
                        "admin_password": row[0] if row else None
                    }

                elif action == "update_admin_password":
                    new_password = data.get("password")
                    if not new_password:
                        result = {"success": False, "message": "Password cannot be empty"}
                    else:
                        c.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('admin_password', ?)", (new_password,))
                        conn.commit()
                        result = {"success": True, "message": "Admin password updated successfully"}

                elif action == "verify_session":
                    tid = data.get("teacher_id")
                    session_id = data.get("sessionId")
                    
                    # Always allow universal guest account without single session invalidation
                    c.execute("SELECT username FROM teachers WHERE id=?", (tid,))
                    u_row = c.fetchone()
                    if u_row and str(u_row[0] or "").lower() == "guest":
                        result = {"success": True}
                    else:
                        c.execute("SELECT value FROM system_settings WHERE key='single_session_enforcement'")
                        setting_row = c.fetchone()
                        enforce_single = (setting_row[0] if setting_row else "1") != "0"
                        
                        if not enforce_single:
                            result = {"success": True}
                        else:
                            c.execute("SELECT active_session_token FROM teachers WHERE id=?", (tid,))
                            row = c.fetchone()
                            if row and row[0] == session_id:
                                result = {"success": True}
                            else:
                                result = {"success": False, "error": "Session invalidated"}

                elif action == "get_staff_cutoff_setting":
                    c.execute("SELECT value FROM system_settings WHERE key='staff_attendance_cutoff_time'")
                    setting_row = c.fetchone()
                    cutoff = setting_row[0] if setting_row else "13:00"
                    result = {"success": True, "cutoff_time": cutoff}

                elif action == "save_staff_cutoff_setting":
                    cutoff = str(data.get("cutoff_time") or "13:00").strip()
                    c.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('staff_attendance_cutoff_time', ?)", (cutoff,))
                    conn.commit()
                    result = {"success": True, "cutoff_time": cutoff, "message": "Staff attendance cutoff time updated."}

                elif action == "get_geofence_setting":
                    c.execute("SELECT key, value FROM system_settings WHERE key IN ('geofence_enabled', 'geofence_latitude', 'geofence_longitude', 'geofence_radius')")
                    rows = dict(c.fetchall())
                    result = {
                        "success": True,
                        "enabled": (rows.get("geofence_enabled") or "0") == "1",
                        "latitude": float(rows.get("geofence_latitude") or "0.0"),
                        "longitude": float(rows.get("geofence_longitude") or "0.0"),
                        "radius_meters": float(rows.get("geofence_radius") or "100")
                    }

                elif action == "save_geofence_setting":
                    enabled = "1" if (data.get("enabled") is True or str(data.get("enabled")).lower() in ("1", "true")) else "0"
                    latitude = str(data.get("latitude") or "0.0").strip()
                    longitude = str(data.get("longitude") or "0.0").strip()
                    radius_meters = str(data.get("radius_meters") or "100").strip()

                    c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_enabled', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (enabled,))
                    c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_latitude', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (latitude,))
                    c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_longitude', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (longitude,))
                    c.execute("INSERT INTO system_settings (key, value) VALUES ('geofence_radius', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (radius_meters,))
                    conn.commit()
                    result = {"success": True, "message": "Campus geofence settings updated successfully."}

                # ── Study Leave Actions ──
                elif action == "get_study_leave_setting":
                    settings = _load_study_leave_settings(c)
                    result = {
                        "success": True,
                        "enabled": settings["enabled"],
                        "powers": settings["powers"],
                        "sessions": [
                            {
                                "key": s["key"],
                                "label": s["label"],
                                "period": s["period"],
                                "power": settings["powers"][s["key"]],
                            }
                            for s in STUDY_SESSIONS
                        ],
                    }

                elif action == "save_study_leave_setting":
                    settings = _load_study_leave_settings(c)
                    if "enabled" in data:
                        settings["enabled"] = data.get("enabled") is True or str(data.get("enabled")).lower() in ("1", "true")
                    powers = data.get("powers")
                    if isinstance(powers, dict):
                        for s in STUDY_SESSIONS:
                            if s["key"] in powers:
                                try:
                                    val = int(powers.get(s["key"]))
                                except (TypeError, ValueError):
                                    val = settings["powers"][s["key"]]
                                settings["powers"][s["key"]] = min(max(val, 1), 50)
                    payload = json.dumps({"enabled": settings["enabled"], "powers": settings["powers"]})
                    c.execute("""
                        INSERT INTO system_settings (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """, (STUDY_LEAVE_SETTINGS_KEY, payload))
                    conn.commit()
                    result = {
                        "success": True,
                        "enabled": settings["enabled"],
                        "powers": settings["powers"],
                        "message": "Study leave settings updated.",
                    }

                elif action == "get_study_leave_platforms":
                    result = {"success": True, "platforms": _load_study_leave_platforms(c)}

                elif action == "save_study_leave_platforms":
                    platforms = _normalize_study_leave_platforms(data.get("platforms"))
                    c.execute("""
                        INSERT INTO system_settings (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value
                    """, (STUDY_PLATFORMS_KEY, json.dumps(platforms)))
                    conn.commit()
                    result = {
                        "success": True,
                        "platforms": platforms,
                        "message": "Platforms updated.",
                    }

                elif action == "get_study_leave_history":
                    history_date = str(data.get("date") or "").strip()
                    history_class = str(data.get("class") or "").strip()
                    history_session_ref = data.get("session")
                    history_session = _study_session_from_ref(history_session_ref) if history_session_ref else None

                    clauses = ["UPPER(pa.period) LIKE 'SL%'"]
                    params = []
                    if history_date:
                        clauses.append("pa.date = ?")
                        params.append(history_date)
                    if history_session:
                        clauses.append("UPPER(pa.period) = ?")
                        params.append(history_session["period"].upper())
                    if history_class:
                        clauses.append("pa.class = ?")
                        params.append(history_class)

                    rows = c.execute("""
                        SELECT pa.date, pa.class, UPPER(pa.period) AS period, pa.student_id,
                               pa.status, s.name, s.roll_no, t.name
                        FROM period_attendance pa
                        LEFT JOIN students s ON s.id = pa.student_id
                        LEFT JOIN teachers t ON t.id = pa.teacher_id
                        WHERE %s
                        ORDER BY pa.date DESC, pa.id DESC
                        LIMIT 40000
                    """ % " AND ".join(clauses), params).fetchall()

                    groups = {}
                    order = []
                    for g_date, g_class, g_period, student_id, status, student_name, roll_no, teacher_name in rows:
                        key = (g_date, g_class, g_period)
                        group = groups.get(key)
                        if group is None:
                            meta = STUDY_SESSION_BY_PERIOD.get(g_period) or {}
                            group = {
                                "date": g_date,
                                "class": g_class,
                                "period": g_period,
                                "session": meta.get("key"),
                                "sessionLabel": meta.get("label", g_period),
                                "records": 0,
                                "counts": {"present": 0, "absent": 0, "special_leave": 0, "sick": 0, "leave": 0},
                                "teachers": [],
                                "students": {},
                            }
                            groups[key] = group
                            order.append(key)
                        group["records"] += 1
                        if teacher_name and teacher_name not in group["teachers"]:
                            group["teachers"].append(teacher_name)
                        status_key = SL_STATUS_TO_NAME.get(str(status or "").strip().upper(), "absent")
                        if status_key in group["counts"]:
                            group["counts"][status_key] += 1
                        student_key = str(student_id)
                        if student_key not in group["students"]:
                            group["students"][student_key] = {
                                "studentId": student_id,
                                "name": student_name,
                                "rollNo": roll_no,
                                "status": status_key,
                            }

                    max_groups = 200
                    history_groups = []
                    for key in order[:max_groups]:
                        group = groups[key]
                        history_groups.append({
                            "date": group["date"],
                            "class": group["class"],
                            "session": group["session"],
                            "sessionLabel": group["sessionLabel"],
                            "period": group["period"],
                            "records": group["records"],
                            "studentCount": len(group["students"]),
                            "counts": group["counts"],
                            "teachers": group["teachers"],
                            "students": list(group["students"].values()),
                        })

                    result = {
                        "success": True,
                        "groups": history_groups,
                        "total": len(order),
                        "truncated": len(order) > max_groups,
                    }

                elif action == "get_study_leave_day_history":
                    viewer_id = data.get("teacher_id")
                    day_date = str(data.get("date") or "").strip() or get_ist_now().strftime("%Y-%m-%d")
                    rows = c.execute("""
                        SELECT UPPER(pa.period) AS period, pa.class, pa.student_id, pa.status,
                               pa.teacher_id, pa.created_at, t.name, s.name, s.roll_no, t.role
                        FROM period_attendance pa
                        LEFT JOIN teachers t ON t.id = pa.teacher_id
                        LEFT JOIN students s ON s.id = pa.student_id
                        WHERE UPPER(pa.period) LIKE 'SL%' AND pa.date = ?
                        ORDER BY pa.id DESC
                    """, (day_date,)).fetchall()

                    # Admin markings stay in the DB but are hidden from this history view
                    def _is_admin_marker(marker_id, marker_role):
                        return str(marker_id or "").strip().lower() in STUDY_LEAVE_ADMIN_MARKER_IDS \
                            or str(marker_role or "").strip().lower() == "admin"

                    # One "marking event" = same session + marker + marking time
                    events = {}
                    order = []
                    for period, class_id, student_id, status, ev_teacher_id, created_at, teacher_name, student_name, roll_no, teacher_role in rows:
                        if _is_admin_marker(ev_teacher_id, teacher_role):
                            continue
                        meta = STUDY_SESSION_BY_PERIOD.get(period) or {}
                        key = (period, str(ev_teacher_id or ""), str(created_at or ""))
                        event = events.get(key)
                        if event is None:
                            created_str = str(created_at or "")
                            event = {
                                "period": period,
                                "session": meta.get("key"),
                                "sessionLabel": meta.get("label", period),
                                "time": created_str[11:16] if len(created_str) >= 16 else None,
                                "teacherId": ev_teacher_id,
                                "teacherName": teacher_name or "Admin",
                                "classMap": {},
                                "classOrder": [],
                                "counts": {"present": 0, "absent": 0, "special_leave": 0, "sick": 0, "leave": 0},
                                "isMine": str(ev_teacher_id or "") == str(viewer_id or ""),
                            }
                            events[key] = event
                            order.append(key)

                        class_entry = event["classMap"].get(class_id)
                        if class_entry is None:
                            class_entry = {
                                "name": class_id,
                                "counts": {"present": 0, "absent": 0, "special_leave": 0, "sick": 0, "leave": 0},
                                "students": {},
                            }
                            event["classMap"][class_id] = class_entry
                            event["classOrder"].append(class_id)

                        status_name = SL_STATUS_TO_NAME.get(str(status or "").strip().upper(), "absent")
                        student_key = str(student_id)
                        if student_key not in class_entry["students"]:
                            class_entry["students"][student_key] = {
                                "studentId": student_id,
                                "name": student_name,
                                "rollNo": roll_no,
                                "status": status_name,
                            }
                            if status_name in class_entry["counts"]:
                                class_entry["counts"][status_name] += 1
                            if status_name in event["counts"]:
                                event["counts"][status_name] += 1

                    day_events = []
                    for key in order:
                        event = events[key]
                        class_list = []
                        for class_id in event["classOrder"]:
                            entry = event["classMap"][class_id]
                            class_list.append({
                                "name": class_id,
                                "counts": entry["counts"],
                                "students": list(entry["students"].values()),
                            })
                        day_events.append({
                            "date": day_date,
                            "session": event["session"],
                            "sessionLabel": event["sessionLabel"],
                            "period": event["period"],
                            "time": event["time"],
                            "teacherId": event["teacherId"],
                            "teacherName": event["teacherName"],
                            "isMine": event["isMine"],
                            "classes": class_list,
                            "classCount": len(class_list),
                            "counts": event["counts"],
                            "totalAbsent": event["counts"]["absent"],
                        })

                    result = {"success": True, "date": day_date, "events": day_events}

                elif action == "mark_study_leave_attendance":
                    teacher_id = data.get("teacher_id", 1)
                    settings = _load_study_leave_settings(c)
                    session = _study_session_from_ref(data.get("session"))

                    if not settings["enabled"]:
                        result = {"success": False, "error": "Study leave is currently disabled by the admin."}
                    elif not session:
                        result = {"success": False, "error": "Invalid study leave session."}
                    else:
                        date_str = str(data.get("date") or "").strip()
                        if date_str:
                            date = date_str
                        else:
                            date = get_ist_now().strftime("%Y-%m-%d")
                        try:
                            dt.strptime(date, "%Y-%m-%d")
                        except ValueError:
                            date = get_ist_now().strftime("%Y-%m-%d")

                        class_records = data.get("classRecords") or data.get("records") or []
                        if isinstance(class_records, dict):
                            class_records = [{"class": k, "students": v} for k, v in class_records.items()]
                        if not isinstance(class_records, list):
                            class_records = []

                        power = settings["powers"][session["key"]]
                        status_map = {"present": "P", "absent": "A", "special_leave": "SL", "sick": "S", "leave": "L"}
                        marked_at = get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                        marked_classes = []
                        already_marked = []

                        for entry in class_records:
                            if not isinstance(entry, dict):
                                continue
                            class_id = str(entry.get("class") or "").strip()
                            students = entry.get("students") or {}
                            if not class_id or not isinstance(students, dict) or not students:
                                continue

                            # Duplicate protection (same class + session + date)
                            c.execute("""
                                SELECT COUNT(*) FROM period_attendance
                                WHERE class=? AND period=? AND date=?
                            """, (class_id, session["period"], date))
                            if c.fetchone()[0] > 0:
                                already_marked.append(class_id)
                                continue

                            for student_id, status in students.items():
                                requested_status = status_map.get(status, "A")
                                # BACKEND ENFORCEMENT: auto-absent for Sick/Leave
                                health_status = get_student_current_status(c, student_id)
                                final_status = 'A' if health_status in ('S', 'L') else requested_status
                                for _ in range(power):
                                    c.execute("""
                                        INSERT INTO period_attendance (date, class, period, student_id, status, teacher_id, created_at)
                                        VALUES (?, ?, ?, ?, ?, ?, ?)
                                    """, (date, class_id, session["period"], student_id, final_status, teacher_id, marked_at))
                            marked_classes.append(class_id)

                        conn.commit()

                        if not marked_classes and already_marked:
                            result = {
                                "success": False,
                                "duplicate": True,
                                "error": f"Attendance already marked for {', '.join(already_marked)}.",
                            }
                        else:
                            msg = f"Study leave attendance marked for {', '.join(marked_classes)}." if marked_classes else "Nothing to mark."
                            if already_marked:
                                msg += f" (Skipped already marked: {', '.join(already_marked)})"
                            result = {
                                "success": True,
                                "message": msg,
                                "marked": marked_classes,
                                "already_marked": already_marked,
                                "session": session["key"],
                                "date": date,
                                "power": power,
                            }

                elif action == "get_study_leave_status":
                    teacher_id = data.get("teacher_id", 1)
                    settings = _load_study_leave_settings(c)
                    session = _study_session_from_ref(data.get("session"))
                    date = str(data.get("date") or "").strip()
                    classes = data.get("classes") or []
                    if isinstance(classes, str):
                        classes = [x.strip() for x in classes.split(",") if x.strip()]

                    if not session:
                        result = {"success": False, "error": "Invalid study leave session."}
                    elif not date:
                        result = {"success": False, "error": "Date is required."}
                    else:
                        power = settings["powers"][session["key"]]
                        out = []
                        for class_id in classes:
                            class_id = str(class_id).strip()
                            if not class_id:
                                continue
                            entry = {
                                "class": class_id,
                                "marked": False,
                                "byMe": False,
                                "teacherName": None,
                                "editable": False,
                                "records": [],
                            }
                            c.execute("""
                                SELECT pa.teacher_id, COALESCE(t.name, 'Admin')
                                FROM period_attendance pa
                                LEFT JOIN teachers t ON pa.teacher_id = t.id
                                WHERE pa.class=? AND pa.period=? AND pa.date=?
                                ORDER BY pa.id DESC LIMIT 1
                            """, (class_id, session["period"], date))
                            owner = c.fetchone()
                            if owner:
                                entry["marked"] = True
                                entry["teacherName"] = owner[1]
                                entry["byMe"] = str(owner[0]) == str(teacher_id)
                                # One marking per class+session+date (duplicates are
                                # blocked), so ownership is the editability gate.
                                entry["editable"] = entry["byMe"]
                                c.execute("""
                                    SELECT student_id, status FROM period_attendance
                                    WHERE class=? AND period=? AND date=?
                                    GROUP BY student_id
                                    ORDER BY id
                                """, (class_id, session["period"], date))
                                status_label = {"P": "present", "A": "absent", "SL": "special_leave"}
                                entry["records"] = [
                                    {"studentId": sid, "status": status_label.get(st, "absent")}
                                    for sid, st in c.fetchall()
                                ]
                            out.append(entry)
                        result = {
                            "success": True,
                            "enabled": settings["enabled"],
                            "session": session["key"],
                            "sessionLabel": session["label"],
                            "period": session["period"],
                            "power": power,
                            "date": date,
                            "classes": out,
                        }

                elif action == "edit_study_leave_attendance":
                    teacher_id = data.get("teacher_id", 1)
                    settings = _load_study_leave_settings(c)
                    session = _study_session_from_ref(data.get("session"))
                    class_id = str(data.get("class") or "").strip()
                    date = str(data.get("date") or "").strip()
                    students = data.get("students") or {}

                    if not settings["enabled"]:
                        result = {"success": False, "error": "Study leave is currently disabled by the admin."}
                    elif not session or not class_id or not date:
                        result = {"success": False, "error": "Missing session, class or date."}
                    elif not isinstance(students, dict) or not students:
                        result = {"success": False, "error": "No student records to update."}
                    else:
                        c.execute("""
                            SELECT teacher_id FROM period_attendance
                            WHERE class=? AND period=? AND date=?
                            ORDER BY id DESC LIMIT 1
                        """, (class_id, session["period"], date))
                        record = c.fetchone()
                        if not record:
                            result = {"success": False, "error": "No attendance found to edit."}
                        elif str(record[0]) != str(teacher_id):
                            result = {"success": False, "error": "Unauthorized: You did not mark this attendance."}
                        else:
                            power = settings["powers"][session["key"]]
                            status_map = {"present": "P", "absent": "A", "special_leave": "SL", "sick": "S", "leave": "L"}
                            # Keep the original marking time so history batches stay intact
                            c.execute("""
                                SELECT MIN(created_at) FROM period_attendance
                                WHERE class=? AND period=? AND date=?
                            """, (class_id, session["period"], date))
                            preserved_row = c.fetchone()
                            preserved_at = preserved_row[0] if preserved_row and preserved_row[0] else get_ist_now().strftime("%Y-%m-%d %H:%M:%S")
                            c.execute("DELETE FROM period_attendance WHERE class=? AND period=? AND date=?",
                                      (class_id, session["period"], date))
                            for student_id, status in students.items():
                                requested_status = status_map.get(status, "A")
                                health_status = get_student_current_status(c, student_id)
                                final_status = 'A' if health_status in ('S', 'L') else requested_status
                                for _ in range(power):
                                    c.execute("""
                                        INSERT INTO period_attendance (date, class, period, student_id, status, teacher_id, created_at)
                                        VALUES (?, ?, ?, ?, ?, ?, ?)
                                    """, (date, class_id, session["period"], student_id, final_status, teacher_id, preserved_at))
                            conn.commit()
                            result = {"success": True, "message": "Study leave attendance updated successfully."}

                elif action == "delete_study_leave_attendance":
                    teacher_id = data.get("teacher_id", 1)
                    session = _study_session_from_ref(data.get("session"))
                    class_id = str(data.get("class") or "").strip()
                    date = str(data.get("date") or "").strip()

                    if not session or not class_id or not date:
                        result = {"success": False, "error": "Missing session, class or date for deletion."}
                    else:
                        c.execute("""
                            SELECT teacher_id FROM period_attendance
                            WHERE class=? AND period=? AND date=?
                            ORDER BY id DESC LIMIT 1
                        """, (class_id, session["period"], date))
                        record = c.fetchone()
                        if not record:
                            result = {"success": False, "error": "No attendance record found to delete."}
                        elif str(record[0]) != str(teacher_id):
                            result = {"success": False, "error": "Unauthorized: You did not mark this attendance record."}
                        else:
                            c.execute("DELETE FROM period_attendance WHERE class=? AND period=? AND date=?",
                                      (class_id, session["period"], date))
                            conn.commit()
                            result = {"success": True, "message": f"Study leave attendance for {class_id} deleted successfully."}

                elif action == "get_last_study_leave":
                    teacher_id = data.get("teacher_id")
                    c.execute("""
                        SELECT class, period, date, id FROM period_attendance
                        WHERE teacher_id=? AND period LIKE 'SL%'
                        ORDER BY date DESC, id DESC LIMIT 1
                    """, (teacher_id,))
                    row = c.fetchone()
                    if row:
                        class_id, period, date, row_id = row
                        session = _study_session_from_ref(period)
                        # Latest = no newer study-leave record anywhere (any teacher)
                        c.execute("""
                            SELECT COUNT(*) FROM period_attendance
                            WHERE period LIKE 'SL%' AND ((date > ?) OR (date = ? AND id > ?))
                        """, (date, date, row_id))
                        is_latest = c.fetchone()[0] == 0
                        result = {
                            "success": True,
                            "data": {
                                "classId": class_id,
                                "className": class_id,
                                "session": session["key"] if session else None,
                                "sessionLabel": session["label"] if session else str(period),
                                "period": period,
                                "date": date,
                                "editable": is_latest,
                            },
                        }
                    else:
                        result = {"success": True, "data": None}

                # ── Teacher Attendance Actions ──
                elif action == "mark_teacher_attendance":
                    teacher_id = data.get("teacher_id")
                    qr_token = str(data.get("qr_token") or "").strip()
                    expected_secret = str(data.get("expected_secret") or "").strip()

                    clean_token = qr_token.replace("MARKHINS_OFFICE_ATTENDANCE:", "").strip()
                    clean_secret = expected_secret.replace("MARKHINS_OFFICE_ATTENDANCE:", "").strip()

                    if not teacher_id:
                        result = {"success": False, "message": "Teacher ID is required."}
                    elif not qr_token or not clean_secret or clean_token != clean_secret:
                        result = {"success": False, "message": "This isn't a valid office QR code."}
                    else:
                        # Geofence location check
                        c.execute("SELECT value FROM system_settings WHERE key='geofence_enabled'")
                        g_row = c.fetchone()
                        geofence_enabled = (g_row[0] if g_row else "0") == "1"
                        
                        location_valid = True
                        location_error_msg = ""

                        if geofence_enabled:
                            c.execute("SELECT key, value FROM system_settings WHERE key IN ('geofence_latitude', 'geofence_longitude', 'geofence_radius')")
                            g_settings = dict(c.fetchall())
                            campus_lat = float(g_settings.get("geofence_latitude") or "0.0")
                            campus_lng = float(g_settings.get("geofence_longitude") or "0.0")
                            allowed_radius = float(g_settings.get("geofence_radius") or "100")

                            if campus_lat != 0.0 or campus_lng != 0.0:
                                user_lat = data.get("latitude")
                                user_lng = data.get("longitude")

                                if user_lat is None or user_lng is None:
                                    location_valid = False
                                    location_error_msg = "Location permission is required to verify your presence."
                                else:
                                    dist = calculate_haversine_distance_meters(user_lat, user_lng, campus_lat, campus_lng)
                                    if dist > allowed_radius:
                                        location_valid = False
                                        location_error_msg = f"Location verification failed: You are {int(dist)}m away from campus (Max allowed: {int(allowed_radius)}m)."

                        if not location_valid:
                            result = {"success": False, "message": location_error_msg}
                        else:
                            now_ist = get_ist_now()
                            today_date = now_ist.strftime("%Y-%m-%d")
                            scan_time_str = now_ist.strftime("%I:%M:%S %p")
                            scanned_at_str = now_ist.strftime("%Y-%m-%d %H:%M:%S")

                            c.execute("SELECT id, scan_time, scan_time_fn, scan_time_an, status FROM teacher_attendance WHERE teacher_id=? AND date=?", (teacher_id, today_date))
                            existing = c.fetchone()

                            if not existing:
                                status_val = "FULL PRESENT"
                                c.execute(
                                    "INSERT INTO teacher_attendance (teacher_id, date, scan_time, scan_time_fn, scan_time_an, status, scanned_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (teacher_id, today_date, scan_time_str, scan_time_str, None, status_val, scanned_at_str)
                                )
                                conn.commit()
                                result = {
                                    "success": True,
                                    "status": "MARKED_PRESENT",
                                    "message": f"Attendance recorded at {scan_time_str}.",
                                    "record": {
                                        "date": today_date,
                                        "scanTime": scan_time_str,
                                        "session": "SINGLE",
                                        "status": status_val
                                    }
                                }
                            else:
                                rec_id, old_scan, old_fn, old_an, old_status = existing
                                prev_time = old_fn or old_scan or old_an or "earlier today"
                                result = {
                                    "success": True,
                                    "status": "ALREADY_MARKED",
                                    "message": f"Your attendance was already recorded today at {prev_time}.",
                                    "record": {
                                        "date": today_date,
                                        "scanTime": prev_time,
                                        "session": "SINGLE",
                                        "status": old_status or "FULL PRESENT"
                                    }
                                }


                elif action == "get_today_teacher_attendance_status":
                    teacher_id = data.get("teacher_id")
                    now_ist = get_ist_now()
                    today_date = now_ist.strftime("%Y-%m-%d")

                    if not teacher_id:
                        result = {"success": False, "message": "Teacher ID is required."}
                    else:
                        c.execute("SELECT scan_time, scan_time_fn, scan_time_an, status FROM teacher_attendance WHERE teacher_id=? AND date=?", (teacher_id, today_date))
                        row = c.fetchone()
                        result = {
                            "success": True,
                            "markedToday": row is not None,
                            "scanTime": row[0] if row else None,
                            "scanTimeFn": row[1] if row else None,
                            "scanTimeAn": row[2] if row else None,
                            "status": row[3] if row else "ABSENT",
                            "date": today_date
                        }

                elif action == "get_today_all_teachers_attendance":
                    now_ist = get_ist_now()
                    target_date = data.get("date") or now_ist.strftime("%Y-%m-%d")
                    c.execute("""
                        SELECT 
                            t.id, 
                            t.name, 
                            t.username, 
                            t.role, 
                            t.subject, 
                            t.class_teacher_of, 
                            ta.scan_time, 
                            ta.scan_time_fn,
                            ta.scan_time_an,
                            ta.status,
                            ta.date,
                            t.is_teacher 
                        FROM teachers t 
                        LEFT JOIN teacher_attendance ta 
                            ON t.id = ta.teacher_id AND ta.date = ?
                        ORDER BY t.name ASC
                    """, (target_date,))
                    rows = c.fetchall()
                    records = []
                    for r in rows:
                        scan_main, scan_fn, scan_an, status_val = r[6], r[7], r[8], r[9]
                        if not status_val and (scan_main or scan_fn or scan_an):
                            status_val = "FULL PRESENT"
                        elif not status_val:
                            status_val = "ABSENT"

                        records.append({
                            "teacher_id": str(r[0]),
                            "teacher_name": r[1],
                            "username": r[2] or "",
                            "role": r[3] or "Faculty",
                            "subject": r[4] or "General",
                            "class_teacher_of": r[5] or "",
                            "scan_time": scan_main or scan_fn or scan_an,
                            "scan_time_fn": scan_fn or scan_main,
                            "scan_time_an": scan_an,
                            "status": status_val,
                            "date": target_date,
                            "marked_today": (scan_main is not None or scan_fn is not None or scan_an is not None),
                            "is_teacher": r[11] if r[11] is not None else (0 if str(r[3] or '').lower() in ["staff", "office staff", "non-teaching staff", "other staff", "accountant", "librarian", "driver", "security", "admin"] else 1)
                        })
                    result = {
                        "success": True,
                        "date": target_date,
                        "records": records
                    }

                elif action == "get_teacher_attendance_history":
                    target_tid = data.get("teacher_id")
                    if not target_tid:
                        result = {"success": False, "message": "Teacher ID required."}
                    else:
                        c.execute("""
                            SELECT date, scan_time, scan_time_fn, scan_time_an, status, scanned_at 
                            FROM teacher_attendance 
                            WHERE teacher_id=? 
                            ORDER BY date DESC, scan_time DESC
                        """, (target_tid,))
                        rows = c.fetchall()
                        history = []
                        for r in rows:
                            scan_main, scan_fn, scan_an, status_val = r[1], r[2], r[3], r[4]
                            if not status_val and (scan_main or scan_fn or scan_an):
                                status_val = "FULL PRESENT"
                            history.append({
                                "date": r[0],
                                "scanTime": scan_main or scan_fn or scan_an,
                                "scanTimeFn": scan_fn,
                                "scanTimeAn": scan_an,
                                "status": status_val or "FULL PRESENT",
                                "scannedAt": r[5]
                            })
                        
                        c.execute("SELECT id, name, role, username, subject, class_teacher_of, is_teacher FROM teachers WHERE id=?", (target_tid,))
                        trow = c.fetchone()
                        teacher_info = None
                        if trow:
                            teacher_info = {
                                "id": str(trow[0]),
                                "name": trow[1],
                                "role": trow[2] or "Faculty",
                                "username": trow[3],
                                "subject": trow[4],
                                "classTeacherOf": trow[5],
                                "is_teacher": trow[6] if trow[6] is not None else 1
                            }

                        result = {
                            "success": True,
                            "teacher": teacher_info,
                            "history": history,
                            "totalPresent": len(history)
                        }

                elif action == "get_all_teacher_attendance_history":
                    c.execute("""
                        SELECT 
                            ta.id,
                            ta.teacher_id,
                            t.name as teacher_name,
                            t.username,
                            t.role,
                            t.subject,
                            t.class_teacher_of,
                            t.is_teacher,
                            ta.date,
                            ta.scan_time,
                            ta.scan_time_fn,
                            ta.scan_time_an,
                            ta.status,
                            ta.scanned_at
                        FROM teacher_attendance ta
                        JOIN teachers t ON ta.teacher_id = t.id
                        ORDER BY ta.date DESC, t.name ASC
                    """)
                    rows = c.fetchall()
                    records = []
                    for r in rows:
                        scan_main, scan_fn, scan_an, status_val = r[9], r[10], r[11], r[12]
                        if not status_val and (scan_main or scan_fn or scan_an):
                            status_val = "FULL PRESENT"
                        elif not status_val:
                            status_val = "ABSENT"

                        records.append({
                            "id": r[0],
                            "teacher_id": str(r[1]),
                            "teacher_name": r[2],
                            "username": r[3] or "",
                            "role": r[4] or "Faculty",
                            "subject": r[5] or "General",
                            "class_teacher_of": r[6] or "",
                            "is_teacher": r[7] if r[7] is not None else 1,
                            "date": r[8],
                            "scan_time": scan_main or scan_fn or scan_an,
                            "scan_time_fn": scan_fn or scan_main,
                            "scan_time_an": scan_an,
                            "status": status_val,
                            "scanned_at": r[13]
                        })

                    c.execute("SELECT id, name, username, role, subject, class_teacher_of, is_teacher FROM teachers ORDER BY name ASC")
                    trows = c.fetchall()
                    teachers_list = []
                    for tr in trows:
                        teachers_list.append({
                            "id": str(tr[0]),
                            "name": tr[1],
                            "username": tr[2] or "",
                            "role": tr[3] or "Faculty",
                            "subject": tr[4] or "General",
                            "class_teacher_of": tr[5] or "",
                            "is_teacher": tr[6] if tr[6] is not None else 1
                        })

                    result = {
                        "success": True,
                        "records": records,
                        "teachers": teachers_list
                    }

                elif action == "create_staff":
                    name = str(data.get("name", "")).strip()
                    username = str(data.get("username", "")).lower().strip()
                    password = str(data.get("password", "")).strip() or "123456"
                    role = str(data.get("role", "Faculty")).strip()
                    subject = str(data.get("subject", "General")).strip()
                    class_teacher_of = str(data.get("class_teacher_of", "")).strip()
                    
                    is_teacher_raw = data.get("is_teacher")
                    if is_teacher_raw is None:
                        non_teacher_roles = ["staff", "office staff", "non-teaching staff", "other staff", "accountant", "librarian", "driver", "security", "admin"]
                        is_teacher = 0 if role.lower() in non_teacher_roles else 1
                    else:
                        is_teacher = 1 if (is_teacher_raw in (1, "1", True, "true")) else 0

                    if not name or not username:
                        result = {"success": False, "message": "Staff name and username are required."}
                    else:
                        c.execute("SELECT id FROM teachers WHERE LOWER(username)=?", (username,))
                        if c.fetchone():
                            result = {"success": False, "message": "Username already exists."}
                        else:
                            c.execute("""
                                INSERT INTO teachers (name, username, phone, role, subject, class_teacher_of, is_teacher)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                            """, (name, username, password, role, subject, class_teacher_of, is_teacher))
                            conn.commit()
                            new_id = c.lastrowid
                            result = {"success": True, "message": "Staff member created successfully.", "id": new_id}

                elif action == "update_staff":
                    target_tid = data.get("teacher_id")
                    name = str(data.get("name", "")).strip()
                    username = str(data.get("username", "")).lower().strip()
                    password = str(data.get("password", "")).strip()
                    role = str(data.get("role", "Faculty")).strip()
                    subject = str(data.get("subject", "General")).strip()
                    class_teacher_of = str(data.get("class_teacher_of", "")).strip()
                    
                    is_teacher_raw = data.get("is_teacher")
                    if is_teacher_raw is None:
                        non_teacher_roles = ["staff", "office staff", "non-teaching staff", "other staff", "accountant", "librarian", "driver", "security", "admin"]
                        is_teacher = 0 if role.lower() in non_teacher_roles else 1
                    else:
                        is_teacher = 1 if (is_teacher_raw in (1, "1", True, "true")) else 0

                    if not target_tid or not name or not username:
                        result = {"success": False, "message": "Teacher ID, name, and username are required."}
                    else:
                        c.execute("SELECT id FROM teachers WHERE LOWER(username)=? AND id!=?", (username, target_tid))
                        if c.fetchone():
                            result = {"success": False, "message": "Username is already used by another account."}
                        else:
                            if password:
                                c.execute("""
                                    UPDATE teachers 
                                    SET name=?, username=?, phone=?, role=?, subject=?, class_teacher_of=?, is_teacher=?
                                    WHERE id=?
                                """, (name, username, password, role, subject, class_teacher_of, is_teacher, target_tid))
                            else:
                                c.execute("""
                                    UPDATE teachers 
                                    SET name=?, username=?, role=?, subject=?, class_teacher_of=?, is_teacher=?
                                    WHERE id=?
                                """, (name, username, role, subject, class_teacher_of, is_teacher, target_tid))
                            conn.commit()
                            result = {"success": True, "message": "Staff member updated successfully."}

                elif action == "delete_staff":
                    target_tid = data.get("teacher_id")
                    if not target_tid:
                        result = {"success": False, "message": "Teacher ID is required."}
                    else:
                        c.execute("DELETE FROM teachers WHERE id=?", (target_tid,))
                        conn.commit()
                        result = {"success": True, "message": "Staff member deleted successfully."}

                elif action == "clear_all_teacher_attendance":
                    c.execute("DELETE FROM teacher_attendance")
                    conn.commit()
                    result = {"success": True, "message": "All teacher & staff attendance recorded data has been cleared."}

                # ── WebAuthn Credential Actions ──

                elif action == "register_webauthn_credential":
                    teacher_id = data.get("teacher_id")
                    credential_id = data.get("credential_id")
                    public_key = data.get("public_key")
                    counter = data.get("counter", 0)
                    device_name = data.get("device_name", "")
                    transports = data.get("transports", "internal")
                    created_at = data.get("created_at", get_ist_now().strftime("%Y-%m-%d %H:%M:%S"))

                    if not teacher_id or not credential_id or not public_key:
                        result = {"success": False, "error": "Missing required fields"}
                    else:
                        c.execute("SELECT id FROM webauthn_credentials WHERE credential_id=?", (credential_id,))
                        if c.fetchone():
                            result = {"success": False, "error": "Credential already registered"}
                        else:
                            c.execute(
                                "INSERT INTO webauthn_credentials (teacher_id, credential_id, public_key, counter, device_name, transports, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (teacher_id, credential_id, public_key, counter, device_name, transports, created_at)
                            )
                            conn.commit()
                            result = {"success": True, "message": "Passkey registered successfully"}

                elif action == "get_webauthn_credentials":
                    teacher_id = data.get("teacher_id")
                    c.execute("SELECT id, credential_id, device_name, transports, created_at, last_used_at FROM webauthn_credentials WHERE teacher_id=? ORDER BY created_at DESC", (teacher_id,))
                    rows = c.fetchall()
                    credentials = []
                    for row in rows:
                        credentials.append({
                            "id": row[0],
                            "credential_id": row[1],
                            "device_name": row[2] or "Unknown Device",
                            "transports": row[3],
                            "created_at": row[4],
                            "last_used_at": row[5]
                        })
                    result = {"success": True, "data": credentials}

                elif action == "get_webauthn_credentials_by_username":
                    username = data.get("username", "").lower().strip()
                    c.execute("SELECT id FROM teachers WHERE LOWER(username)=?", (username,))
                    teacher = c.fetchone()
                    if not teacher:
                        result = {"success": True, "data": []}
                    else:
                        teacher_id = teacher[0]
                        c.execute("SELECT credential_id, public_key, counter, transports FROM webauthn_credentials WHERE teacher_id=?", (teacher_id,))
                        rows = c.fetchall()
                        credentials = []
                        for row in rows:
                            credentials.append({
                                "id": row[0],
                                "publicKey": list(row[1]) if row[1] else [],
                                "counter": row[2],
                                "transports": row[3].split(",") if row[3] else ["internal"]
                            })
                        result = {"success": True, "data": credentials, "teacher_id": teacher_id}

                elif action == "get_webauthn_credential":
                    credential_id = data.get("credential_id")
                    c.execute("SELECT id, teacher_id, credential_id, public_key, counter, transports FROM webauthn_credentials WHERE credential_id=?", (credential_id,))
                    row = c.fetchone()
                    if row:
                        result = {
                            "success": True,
                            "data": {
                                "id": row[0],
                                "teacher_id": row[1],
                                "credential_id": row[2],
                                "publicKey": json.loads(row[3]) if row[3] else [],
                                "counter": row[4],
                                "transports": row[5]
                            }
                        }
                    else:
                        result = {"success": False, "error": "Credential not found"}

                elif action == "update_webauthn_counter":
                    credential_id = data.get("credential_id")
                    new_counter = data.get("new_counter")
                    now_str = data.get("last_used_at", get_ist_now().strftime("%Y-%m-%d %H:%M:%S"))
                    c.execute("UPDATE webauthn_credentials SET counter=?, last_used_at=? WHERE credential_id=?", (new_counter, now_str, credential_id))
                    conn.commit()
                    result = {"success": True}

                elif action == "delete_webauthn_credential":
                    credential_id = data.get("credential_id")
                    teacher_id = data.get("teacher_id")
                    c.execute("DELETE FROM webauthn_credentials WHERE credential_id=? AND teacher_id=?", (credential_id, teacher_id))
                    conn.commit()
                    result = {"success": True, "message": "Passkey removed"}

                elif action == "get_teacher_by_username":
                    username = data.get("username", "").lower().strip()
                    c.execute("SELECT id, name, phone, class_teacher_of, subject FROM teachers WHERE LOWER(username)=?", (username,))
                    teacher = c.fetchone()
                    if teacher:
                        result = {
                            "success": True,
                            "data": {
                                "id": teacher[0],
                                "name": teacher[1],
                                "phone": teacher[2],
                                "class_teacher_of": teacher[3],
                                "subject": teacher[4]
                            }
                        }
                    else:
                        result = {"success": False, "error": "Teacher not found"}

                elif action == "get_teacher_with_role":
                    teacher_id = data.get("teacher_id")
                    c.execute("SELECT id, name, username, phone, class_teacher_of, subject FROM teachers WHERE id=?", (teacher_id,))
                    teacher = c.fetchone()
                    if not teacher:
                        c.execute("SELECT id, name, username, phone, class_teacher_of, subject FROM teachers WHERE LOWER(username)=LOWER(?)", (teacher_id,))
                        teacher = c.fetchone()
                    if teacher:
                        tid, tname, tusername, tphone, tcto, tsubj = teacher
                        # Role detection (mirrors login logic)
                        if tid == 3:
                            role = "Principal"
                        elif tid == 1:
                            role = "Vice Principal"
                        else:
                            role = "Subject Teacher"
                            upper_cto = str(tcto or "").upper()
                            upper_name = str(tname or "").upper()
                            if is_urdu_principal_name(tname):
                                role = "Urdu Principal"
                            elif "PRINCIPAL" in upper_name or "PRINCIPAL" in upper_cto:
                                role = "Vice Principal" if ("VICE" in upper_name or "VICE" in upper_cto) else "Principal"
                            elif tcto and str(tcto) not in ("None", "", "DEVELOPER"):
                                role = "Class Teacher"
                        result = {
                            "success": True,
                            "data": {
                                "id": tid,
                                "name": tname,
                                "username": tusername,
                                "role": role,
                                "class_teacher_of": tcto if role in ("Class Teacher", "Vice Principal", "Urdu Principal") else None,
                                "subject": tsubj
                            }
                        }
                    else:
                        result = {"success": False, "error": "Teacher not found"}

                elif action == "update_session":
                    teacher_id = data.get("teacher_id")
                    session_id = data.get("session_id")
                    last_login = data.get("last_login")
                    c.execute("UPDATE teachers SET active_session_token=?, last_login=? WHERE id=?", (session_id, last_login, teacher_id))
                    conn.commit()
                    result = {"success": True}

                elif action == "get_absentees_report":
                    class_id = str(data.get("classId") or "").strip()
                    date = str(data.get("date") or "").strip() or get_ist_now().strftime("%Y-%m-%d")
                    status_filter = str(data.get("filter", "all") or "all").strip().upper()
                    
                    print(f"[DEBUG] Fetching absentees for class: '{class_id}' on {date}")
                    
                    # 1. Get all students scheduled for this class
                    c.execute("SELECT id, roll_no, name FROM students WHERE UPPER(class)=UPPER(?) ORDER BY roll_no", (class_id,))
                    students_data = c.fetchall()
                    students_map = {
                        row[0]: {"roll": row[1], "name": row[2], "codes": set(), "absent_count": 0}
                        for row in students_data
                    }
                    
                    print(f"[DEBUG] Found {len(students_map)} students in class")
                    
                    if not students_map:
                        result = {"success": True, "data": []}
                    else:
                        # 2. Extract all non-present period statuses for the selected day.
                        c.execute("""
                            SELECT student_id, status, COUNT(*) 
                            FROM period_attendance 
                            WHERE date=? AND UPPER(class)=UPPER(?) AND status IN ('A', 'S', 'L')
                            GROUP BY student_id, status
                        """, (date, class_id))
                        p_recs = c.fetchall()
                        print(f"[DEBUG] Found {len(p_recs)} period_attendance records")
                        
                        for sid, status, count in p_recs:
                            if sid in students_map:
                                normalized_status = str(status or "").strip().upper()
                                if normalized_status in ('A', 'S', 'L'):
                                    students_map[sid]["codes"].add(normalized_status)
                                if normalized_status == 'A':
                                    students_map[sid]["absent_count"] += count
                        
                        # 3. Resolve the latest same-day health status per student.
                        c.execute("""
                            SELECT a.student_id, a.status
                            FROM attendance a
                            INNER JOIN (
                                SELECT student_id, MAX(id) AS latest_id
                                FROM attendance
                                WHERE date=? AND UPPER(class)=UPPER(?) AND status IN ('S', 'L', 'C', 'R')
                                GROUP BY student_id
                            ) latest ON latest.latest_id = a.id
                        """, (date, class_id))
                        a_recs = c.fetchall()
                        print(f"[DEBUG] Found {len(a_recs)} health status records")
                        
                        for sid, status in a_recs:
                            if sid in students_map:
                                normalized_status = str(status or "").strip().upper()
                                if normalized_status in ('S', 'L'):
                                    students_map[sid]["codes"].add(normalized_status)
                                elif normalized_status in ('C', 'R'):
                                    students_map[sid]["codes"].discard('S')
                                    students_map[sid]["codes"].discard('L')

                        # 4. Compile results
                        results = []
                        for sid, info in students_map.items():
                            all_codes = set(info["codes"])
                            status_code = None
                            status_label = None

                            if 'S' in all_codes:
                                status_code = 'S'
                                status_label = "Sick"
                            elif 'L' in all_codes:
                                status_code = 'L'
                                status_label = "Leave"
                            elif info.get("absent_count", 0) > 0 or 'A' in all_codes:
                                status_code = 'A'
                                absent_count = info.get("absent_count", 0)
                                status_label = f"Absent ({absent_count} {'period' if absent_count == 1 else 'periods'})" if absent_count else "Absent"

                            if not status_code:
                                continue
                                
                            # Apply filter
                            if status_filter != "ALL" and status_filter != status_code:
                                continue
                            
                            
                            results.append({
                                "id": sid,
                                "rollNo": info["roll"],
                                "name": info["name"],
                                "status": status_label,
                                "statusCode": status_code,
                                "codes": sorted(all_codes),
                                "absentCount": info.get("absent_count", 0)
                            })

                        def sort_key(row):
                            roll = str(row.get("rollNo") or "")
                            match = re.search(r"\d+", roll)
                            return (int(match.group()) if match else float("inf"), roll)

                        results.sort(key=sort_key)
                        result = {"success": True, "data": results}

                elif action == "get_teacher_register_report":
                    class_id = data.get("classId")
                    teacher_id = data.get("teacherId")
                    from_date = data.get("fromDate")
                    to_date = data.get("toDate")
                    all_teachers = str(teacher_id or "").lower() == "all"
                    
                    if not from_date: from_date = get_ist_now().strftime("%Y-%m-%d")
                    if not to_date: to_date = from_date

                    # 1. Fetch Students in class (Case-Insensitive & Trimmed)
                    c.execute("SELECT id, name, roll_no FROM students WHERE UPPER(TRIM(class))=UPPER(TRIM(?)) ORDER BY roll_no", (class_id,))
                    student_rows = c.fetchall()
                    
                    # 2. Fetch Attendance for teacher in date range
                    # Robust matching: Try to resolve teacher ID and name
                    t_search_id = teacher_id
                    t_search_name = None
                    if not all_teachers:
                        c.execute("SELECT id, name FROM teachers WHERE id=? OR name=?", (teacher_id, teacher_id))
                        t_row = c.fetchone()
                        
                        if t_row:
                            t_search_id, t_search_name = t_row

                    query = """
                        SELECT pa.student_id, pa.date, pa.period, pa.status 
                        FROM period_attendance pa 
                        WHERE UPPER(TRIM(pa.class)) = UPPER(TRIM(?)) 
                        AND pa.date BETWEEN ? AND ?
                    """
                    params = [class_id, from_date, to_date]
                    
                    if not all_teachers:
                        if t_search_name:
                            query += " AND (pa.teacher_id = ? OR pa.teacher_id = ?)"
                            params.extend([t_search_id, t_search_name])
                        else:
                            query += " AND pa.teacher_id = ?"
                            params.append(t_search_id)
                    
                    query += " ORDER BY pa.date ASC, pa.period ASC"
                    c.execute(query, tuple(params))
                    attendance_rows = list(c.fetchall())

                    # 3. Include Extra Classes
                    # Each extra_classes row is its OWN session. Without a unique
                    # label every extra class on a date produced the same session
                    # key "(date, 99, 'Extra (Extra)')" and they collapsed into one,
                    # with the last record's marks overwriting the rest.
                    extra_query = """
                        SELECT date, period, absent_rolls, subject, time
                        FROM extra_classes 
                        WHERE UPPER(TRIM(class)) = UPPER(TRIM(?))
                        AND date BETWEEN ? AND ?
                    """
                    extra_params = [class_id, from_date, to_date]
                    if not all_teachers:
                        extra_query += " AND teacher_id = ?"
                        extra_params.append(t_search_id)
                    extra_query += " ORDER BY date ASC, COALESCE(time, '') ASC, id ASC"
                    c.execute(extra_query, tuple(extra_params))
                    
                    extra_rows = c.fetchall()
                    extra_label_seen = {}
                    for ex_date, ex_period, ex_absent, ex_subject, ex_time in extra_rows:
                        absent_list = [r.strip() for r in str(ex_absent).split(",") if r.strip()]
                        label = f"{ex_time or '--:--'} {ex_subject or ex_period or 'Extra'} (Extra)"
                        dup = extra_label_seen.get((ex_date, label), 0)
                        extra_label_seen[(ex_date, label)] = dup + 1
                        if dup:
                            label = f"{label} #{dup + 1}"
                        for sid, name, roll in student_rows:
                            status = 'A' if str(roll) in absent_list else 'P'
                            attendance_rows.append((sid, ex_date, label, status))

                    print("QUERY RESULT (WITH EXTRA):", {
                        "classId": class_id,
                        "teacherId": teacher_id,
                        "fromDate": from_date,
                        "toDate": to_date,
                        "attendanceCount": len(attendance_rows)
                    })
                    
                    student_history = {}
                    all_sessions = []
                    sessions_set = set()
                    
                    for sid, adate, period, status in attendance_rows:
                        # Period sorting key: Date + P-Number
                        p_num_clean = period.replace("P", "")
                        sort_p = int(p_num_clean) if p_num_clean.isdigit() else 99
                        session_key = (adate, sort_p, period) # (date, sort_order, label)
                        
                        if session_key not in sessions_set:
                            sessions_set.add(session_key)
                            all_sessions.append(session_key)
                        
                        if sid not in student_history:
                            student_history[sid] = {}
                        student_history[sid][session_key] = status
                    
                    # Sort sessions chronologically
                    all_sessions = sorted(all_sessions)
                    
                    timetable_query = """
                        SELECT weekday, period_label
                        FROM timetable
                        WHERE UPPER(TRIM(class)) = UPPER(TRIM(?))
                    """
                    timetable_params = [class_id]
                    if not all_teachers:
                        timetable_query += " AND teacher_id = ?"
                        timetable_params.append(t_search_id)
                    timetable_query += """
                        ORDER BY weekday ASC, period_label ASC
                    """
                    c.execute(timetable_query, tuple(timetable_params))
                    timetable_rows = c.fetchall()

                    assigned_periods = 0
                    try:
                        cursor_date = dt.strptime(from_date, "%Y-%m-%d").date()
                        end_date = dt.strptime(to_date, "%Y-%m-%d").date()
                        weekday_period_map = {}
                        for weekday, period_label in timetable_rows:
                            weekday_period_map.setdefault(int(weekday), []).append(period_label)

                        while cursor_date <= end_date:
                            # Skip Fridays (4 in Python weekday() where Mon=0)
                            day_of_week = cursor_date.weekday()
                            if day_of_week != 4:
                                # Count periods assigned in timetable for this weekday
                                periods_on_this_day = weekday_period_map.get(day_of_week, [])
                                assigned_periods += len(periods_on_this_day)
                            
                            cursor_date += datetime.timedelta(days=1)
                    except Exception as e:
                        # Log error for transparency
                        print(f"DEBUG: Error calculating assigned periods: {e}", file=sys.stderr)
                        assigned_periods = 0

                    classes_taken = len(all_sessions)
                    teaching_percentage = round((classes_taken / assigned_periods) * 100, 2) if assigned_periods > 0 else 0

                    final_data = []
                    session_labels = [f"{session[0]} {session[2]}" for session in all_sessions]
                    for sid, name, roll in student_rows:
                        line_parts = []
                        present_count = 0
                        total_sessions = len(all_sessions)
                        
                        for session in all_sessions:
                            status = student_history.get(sid, {}).get(session, "-")
                            
                            if status in ('P', 'SL'):
                                present_count += 1
                                line_parts.append(str(present_count) if status == 'P' else "SL")
                            elif status == 'A':
                                line_parts.append("A")
                            elif status in ('S', 'L'):
                                line_parts.append(status)
                            else:
                                line_parts.append("-")
                        
                        percentage = 0
                        if total_sessions > 0:
                            percentage = round((present_count / total_sessions) * 100, 2)
                            
                        final_data.append({
                            "rollNo": roll,
                            "name": name,
                            "attendanceCells": line_parts[:],
                            "attendanceLine": ", ".join(line_parts),
                            "total": present_count,
                            "percentage": percentage
                        })
                    
                    result = {
                        "success": True, 
                        "summary": {
                            "classesTaken": classes_taken,
                            "assignedPeriods": assigned_periods,
                            "teachingPercentage": teaching_percentage
                        },
                        "data": final_data, 
                        "totalSessions": len(all_sessions),
                        "sessionLabels": session_labels,
                        "classId": class_id,
                        "fromDate": from_date,
                        "toDate": to_date,
                        "debug": {
                            "student_count": len(student_rows),
                            "attendance_count": len(attendance_rows),
                            "teacher_id_used": t_search_id,
                            "teacher_name_used": t_search_name
                        }
                    }
                elif action == "get_teacher_session_analytics":
                    teacher_id = str(data.get("teacherId") or "").strip()
                    from_date = str(data.get("fromDate") or "").strip()
                    to_date = str(data.get("toDate") or "").strip()
                    study_leave_exclusions = data.get("studyLeaveExclusions") or []
                    if isinstance(study_leave_exclusions, str):
                        try:
                            study_leave_exclusions = json.loads(study_leave_exclusions)
                        except (TypeError, ValueError):
                            study_leave_exclusions = []

                    try:
                        dt.strptime(from_date, "%Y-%m-%d")
                        dt.strptime(to_date, "%Y-%m-%d")
                    except ValueError:
                        result = {"success": False, "message": "Choose a valid date range."}
                    else:
                        if not teacher_id:
                            result = {"success": False, "message": "Choose a teacher."}
                        elif from_date > to_date:
                            result = {"success": False, "message": "The end date must be on or after the start date."}
                        else:
                            c.execute("SELECT id, name, teacher_code FROM teachers WHERE CAST(id AS TEXT)=?", (teacher_id,))
                            teacher_row = c.fetchone()
                            if not teacher_row:
                                result = {"success": False, "message": "Teacher not found."}
                            else:
                                analytics = build_teacher_session_analytics(c, teacher_row, from_date, to_date, study_leave_exclusions)
                                result = {"success": True, "fromDate": from_date, "toDate": to_date, **analytics}

                elif action == "get_all_teacher_session_analytics":
                    from_date = str(data.get("fromDate") or "").strip()
                    to_date = str(data.get("toDate") or "").strip()
                    study_leave_exclusions = data.get("studyLeaveExclusions") or []
                    if isinstance(study_leave_exclusions, str):
                        try:
                            study_leave_exclusions = json.loads(study_leave_exclusions)
                        except (TypeError, ValueError):
                            study_leave_exclusions = []
                    try:
                        dt.strptime(from_date, "%Y-%m-%d")
                        dt.strptime(to_date, "%Y-%m-%d")
                    except ValueError:
                        result = {"success": False, "message": "Choose a valid date range."}
                    else:
                        if from_date > to_date:
                            result = {"success": False, "message": "The end date must be on or after the start date."}
                        else:
                            c.execute("""
                                SELECT id, name, teacher_code
                                FROM teachers
                                WHERE COALESCE(is_teacher, 1)=1
                                ORDER BY name
                            """)
                            all_teacher_rows = c.fetchall()
                            analytics_rows = [
                                build_teacher_session_analytics(c, teacher_row, from_date, to_date, study_leave_exclusions)
                                for teacher_row in all_teacher_rows
                            ]
                            result = {
                                "success": True,
                                "fromDate": from_date,
                                "toDate": to_date,
                                "teachers": analytics_rows,
                            }

                elif action == "get_substitute_coordinators":
                    c.execute("SELECT value FROM system_settings WHERE key='authorized_substitute_coordinators'")
                    val_row = c.fetchone()
                    coordinators_str = val_row[0] if val_row else ""
                    coordinators_list = [x.strip() for x in coordinators_str.split(",") if x.strip()]
                    
                    c.execute("SELECT id, name, username FROM teachers ORDER BY name")
                    teachers = [{"id": r[0], "name": r[1], "username": r[2], "isCoordinator": str(r[0]) in coordinators_list or r[2] in coordinators_list} for r in c.fetchall()]
                    result = {"success": True, "coordinators": coordinators_list, "teachers": teachers}

                elif action == "save_substitute_coordinators":
                    coordinators = data.get("coordinators", [])
                    coordinators_str = ",".join(str(x) for x in coordinators)
                    c.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('authorized_substitute_coordinators', ?)", (coordinators_str,))
                    conn.commit()
                    result = {"success": True, "message": "Substitute coordinators updated successfully."}

                elif action == "get_timetable_editors":
                    c.execute("SELECT value FROM system_settings WHERE key='timetable_editors'")
                    val_row = c.fetchone()
                    editors_str = val_row[0] if val_row else ""
                    editors_list = [x.strip() for x in editors_str.split(",") if x.strip()]
                    result = {"success": True, "editors": editors_list}

                elif action == "save_timetable_editors":
                    editors = data.get("editors", [])
                    editors_str = ",".join(str(x) for x in editors)
                    c.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('timetable_editors', ?)", (editors_str,))
                    conn.commit()
                    result = {"success": True, "message": "Timetable editors updated successfully."}

                elif action == "get_substitute_planner_data":
                    planner_date = data.get("date")
                    print(f"[DEBUG] get_substitute_planner_data data: {data}")
                    leaves_list = data.get("leaves", [])
                    leaves_config = {}
                    for lv in leaves_list:
                        try:
                            tid = int(lv.get("teacher_id"))
                            leaves_config[tid] = {
                                "type": lv.get("type", "full"),
                                "periods": lv.get("periods", [])
                            }
                        except:
                            pass
                    print(f"[DEBUG] leaves_config: {leaves_config}")

                    # Fallback to old format
                    if not leaves_config:
                        old_ids = data.get("on_leave_teacher_ids", [])
                        if isinstance(old_ids, str):
                            old_ids = [x.strip() for x in old_ids.split(",") if x.strip()]
                        for oid in old_ids:
                            try:
                                tid = int(oid)
                                leaves_config[tid] = {"type": "full", "periods": []}
                            except:
                                pass

                    # If leaves not provided in request, load saved leaves from database
                    if not leaves_config:
                        c.execute("SELECT teacher_id, leave_type, periods FROM teacher_leaves WHERE date = ?", (planner_date,))
                        for tid, ltype, lperiods in c.fetchall():
                            leaves_config[tid] = {
                                "type": ltype,
                                "periods": [p.strip() for p in lperiods.split(",") if p.strip()] if lperiods else []
                            }

                    on_leave_ids = list(leaves_config.keys())
                    not_working_classes = data.get("not_working_classes", [])
                    if isinstance(not_working_classes, str):
                        not_working_classes = [x.strip().upper() for x in not_working_classes.split(",") if x.strip()]
                    else:
                        not_working_classes = [str(x).strip().upper() for x in not_working_classes if str(x).strip()]
                    
                    try:
                        target_dt = dt.strptime(planner_date, "%Y-%m-%d")
                        weekday = target_dt.weekday()
                    except Exception as e:
                        result = {"success": False, "message": f"Invalid date format: {str(e)}"}
                    else:
                        # 1. Fetch all teachers for selection list
                        c.execute("SELECT id, name, username, subject, role, is_teacher FROM teachers ORDER BY name")
                        all_teachers = []
                        for r in c.fetchall():
                            t_name = (r[1] or "").strip().upper()
                            t_user = (r[2] or "").strip().lower()
                            if t_name in ("MARKHINS OFFICIAL", "ADMIN") or t_user in ("markhinsofficial", "admin", "guest"):
                                continue
                            trole = r[4] or "Subject Teacher"
                            is_teacher_flag = r[5] if r[5] is not None else (0 if str(trole).lower() in ["staff", "office staff", "non-teaching staff", "other staff", "accountant", "librarian", "driver", "security", "admin", "guest"] else 1)
                            if is_teacher_flag == 1:
                                all_teachers.append({"id": r[0], "name": r[1], "username": r[2], "subject": r[3]})
                        all_teachers.append({"id": -1, "name": "LIBRARY", "username": "library", "subject": "Library"})
                        all_teachers.append({"id": -2, "name": "IT LAB", "username": "it_lab", "subject": "IT Lab"})
                        
                        affected_periods = []
                        if on_leave_ids:
                            # 2. Get affected periods for leave teachers
                            c.execute("""
                                SELECT tt.class, tt.period_label, tt.subject, tt.teacher_id, t.name
                                FROM timetable tt
                                JOIN teachers t ON tt.teacher_id = t.id
                                WHERE tt.weekday = ? AND tt.teacher_id IN ({})
                                ORDER BY tt.class, tt.period_label
                            """.format(",".join("?" * len(on_leave_ids))), (weekday, *on_leave_ids))
                            affected_rows = c.fetchall()
                            
                            # Filter affected_rows based on partial leave periods
                            filtered_affected_rows = []
                            for row in affected_rows:
                                r_class, r_period, r_subject, r_ot_id, r_ot_name = row
                                t_leave = leaves_config.get(int(r_ot_id)) or leaves_config.get(str(r_ot_id))
                                if t_leave and t_leave.get("type") == "partial":
                                    p_label = str(r_period).strip().upper()
                                    if not p_label.startswith("P"):
                                        p_label = f"P{p_label}"
                                    
                                    leave_periods = t_leave.get("periods", [])
                                    normalized_leave_periods = []
                                    for lp in leave_periods:
                                        lp_str = str(lp).strip().upper()
                                        if not lp_str.startswith("P"):
                                            lp_str = f"P{lp_str}"
                                        normalized_leave_periods.append(lp_str)
                                    
                                    if p_label not in normalized_leave_periods:
                                        continue
                                filtered_affected_rows.append(row)
                            
                            # 3. Get existing manual substitutions for this date
                            c.execute("""
                                SELECT period, class, original_teacher_id, substitute_teacher_id, substitute_teacher_name, subject
                                FROM manual_substitute_assignments
                                WHERE date = ?
                            """, (planner_date,))
                            existing_map = {}
                            for ep, ec, eot, est_id, est_name, esub in c.fetchall():
                                existing_map[(ep, ec, eot)] = {
                                    "substitute_id": est_id,
                                    "substitute_name": est_name,
                                    "subject": esub
                                }
                                
                            for r_class, r_period, r_subject, r_ot_id, r_ot_name in filtered_affected_rows:
                                if str(r_class).strip().upper() in not_working_classes:
                                    continue

                                # Find available teachers using our availability engine
                                c.execute("SELECT id, name, role, is_teacher, username FROM teachers ORDER BY name")
                                all_teachers_raw = c.fetchall()
                                avail_teachers = [
                                    {
                                        "id": -1,
                                        "name": "LIBRARY",
                                        "matched_subject": "Library",
                                        "matched_subjects": ["Library"]
                                    },
                                    {
                                        "id": -2,
                                        "name": "IT LAB",
                                        "matched_subject": "IT Lab",
                                        "matched_subjects": ["IT Lab"]
                                    }
                                ]
                                # Full list for the override picker: EVERY eligible teacher (even if on
                                # leave / busy / already substituting) with their status for this slot.
                                slot_all_teachers = [
                                    {
                                        "id": -1,
                                        "name": "LIBRARY",
                                        "matched_subject": "Library",
                                        "matched_subjects": ["Library"],
                                        "status": "available",
                                        "status_reason": ""
                                    },
                                    {
                                        "id": -2,
                                        "name": "IT LAB",
                                        "matched_subject": "IT Lab",
                                        "matched_subjects": ["IT Lab"],
                                        "status": "available",
                                        "status_reason": ""
                                    }
                                ]
                                for av_id, av_name, av_role, av_is_teacher, av_user in all_teachers_raw:
                                    if av_id == r_ot_id:
                                        continue
                                    av_name_clean = (av_name or "").strip().upper()
                                    av_user_clean = (av_user or "").strip().lower()
                                    if av_name_clean in ("MARKHINS OFFICIAL", "ADMIN") or av_user_clean in ("markhinsofficial", "admin", "guest"):
                                        continue
                                    trole = av_role or "Subject Teacher"
                                    is_teacher_flag = av_is_teacher if av_is_teacher is not None else (0 if str(trole).lower() in ["staff", "office staff", "non-teaching staff", "other staff", "accountant", "librarian", "driver", "security", "admin", "guest"] else 1)
                                    if is_teacher_flag != 1:
                                        continue

                                    # Subjects this teacher teaches to this class (computed for everyone
                                    # so the override picker can offer the subject step too)
                                    c.execute("""
                                        SELECT DISTINCT subject
                                        FROM timetable
                                        WHERE teacher_id = ?
                                          AND UPPER(class) = UPPER(?)
                                          AND subject IS NOT NULL
                                          AND TRIM(subject) != ''
                                        ORDER BY subject COLLATE NOCASE
                                    """, (av_id, r_class))
                                    subj_rows = c.fetchall()
                                    matched_subjects = [r[0] for r in subj_rows]

                                    conflict = get_teacher_conflict(c, av_id, planner_date, weekday, r_period, leaves_config, not_working_classes)

                                    slot_all_teachers.append({
                                        "id": av_id,
                                        "name": av_name,
                                        "matched_subject": matched_subjects[0] if matched_subjects else "",
                                        "matched_subjects": matched_subjects,
                                        "status": "available" if conflict is None else conflict[0],
                                        "status_reason": "" if conflict is None else conflict[1]
                                    })

                                    if conflict is None:
                                        avail_teachers.append({
                                            "id": av_id,
                                            "name": av_name,
                                            "matched_subject": matched_subjects[0] if matched_subjects else "",
                                            "matched_subjects": matched_subjects
                                        })
                                    
                                existing = existing_map.get((r_period, r_class, r_ot_id))
                                affected_periods.append({
                                    "class": r_class,
                                    "period": r_period,
                                    "original_teacher_id": r_ot_id,
                                    "original_teacher_name": r_ot_name,
                                    "subject": r_subject,
                                    "assigned_substitute_id": existing["substitute_id"] if existing else None,
                                    "assigned_substitute_name": existing["substitute_name"] if existing else None,
                                    "assigned_subject": existing["subject"] if existing else None,
                                    "available_teachers": avail_teachers,
                                    "all_teachers": slot_all_teachers
                                })
                                
                        result = {
                            "success": True,
                            "data": {
                                "affected_periods": affected_periods,
                                "all_teachers": all_teachers,
                                "saved_leaves": [{"teacher_id": tid, "type": info["type"], "periods": info["periods"]} for tid, info in leaves_config.items()]
                            }
                        }

                elif action == "save_substitute_assignments":
                    planner_date = data.get("date")
                    coordinator = data.get("coordinator", "Admin")
                    assignments = data.get("assignments", [])
                    leaves_list = data.get("leaves", [])
                    
                    try:
                        target_dt = dt.strptime(planner_date, "%Y-%m-%d")
                        weekday = target_dt.weekday()
                        
                        # Delete old assignments
                        c.execute("DELETE FROM manual_substitute_assignments WHERE date = ?", (planner_date,))
                        c.execute("DELETE FROM substitute_log_simple WHERE date = ? AND notes LIKE 'Manually assigned%'", (planner_date,))
                        
                        # Save leaves configuration
                        c.execute("DELETE FROM teacher_leaves WHERE date = ?", (planner_date,))
                        for lv in leaves_list:
                            try:
                                tid = int(lv.get("teacher_id"))
                                ltype = lv.get("type", "full")
                                lperiods = ",".join(str(p).strip().upper() for p in lv.get("periods", []) if str(p).strip())
                                c.execute("""
                                    INSERT INTO teacher_leaves (date, teacher_id, leave_type, periods)
                                    VALUES (?, ?, ?, ?)
                                """, (planner_date, tid, ltype, lperiods if ltype == 'partial' else None))
                            except Exception as e:
                                pass
                                
                        # Create leaves lookup for assignments history record
                        leaves_config = {}
                        for lv in leaves_list:
                            try:
                                tid = int(lv.get("teacher_id"))
                                leaves_config[tid] = {
                                    "type": lv.get("type", "full"),
                                    "periods": lv.get("periods", [])
                                }
                            except:
                                pass
                                
                        c.execute("SELECT id, name FROM teachers")
                        teacher_names = {r[0]: r[1] for r in c.fetchall()}
                        teacher_names[-1] = "LIBRARY"
                        teacher_names[-2] = "IT LAB"
                        
                        for ass in assignments:
                            ot_id = int(ass["original_teacher_id"])
                            st_id = int(ass["substitute_teacher_id"])
                            period = ass["period"]
                            class_id = ass["class"]
                            subject = ass["subject"]
                            
                            ot_name = teacher_names.get(ot_id, f"Teacher #{ot_id}")
                            st_name = teacher_names.get(st_id, f"Teacher #{st_id}")
                            
                            # Get leave type/periods for history logs
                            t_leave = leaves_config.get(ot_id, {"type": "full", "periods": []})
                            leave_type = t_leave.get("type", "full")
                            leave_periods_str = ",".join(t_leave.get("periods", [])) if leave_type == 'partial' else None
                            
                            c.execute("""
                                INSERT INTO manual_substitute_assignments 
                                (date, period, class, original_teacher_id, original_teacher_name, substitute_teacher_id, substitute_teacher_name, subject, assigned_by, original_teacher_leave_type, original_teacher_leave_periods)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, (planner_date, period, class_id, ot_id, ot_name, st_id, st_name, subject, coordinator, leave_type, leave_periods_str))
                            
                            c.execute("""
                                INSERT INTO substitute_log_simple
                                (date, weekday, class, period, scheduled_teacher_id, substitute_teacher_id, scheduled_teacher_name, substitute_teacher_name, detected_at, authorized, notes)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'), 1, ?)
                            """, (planner_date, weekday, class_id, period, ot_id, st_id, ot_name, st_name, f"Manually assigned by {coordinator}"))
                            
                        conn.commit()
                        result = {"success": True, "message": "Substitute assignments saved successfully."}
                    except Exception as e:
                        result = {"success": False, "message": f"Failed to save assignments: {str(e)}"}

                elif action == "get_substitute_dashboard_widget_data":
                    target_date = data.get("date")
                    
                    try:
                        target_dt = dt.strptime(target_date, "%Y-%m-%d")
                        weekday = target_dt.weekday()
                        
                        # 1. Get saved leaves
                        c.execute("SELECT teacher_id, leave_type, periods FROM teacher_leaves WHERE date = ?", (target_date,))
                        leaves_rows = c.fetchall()
                        
                        leaves_config = {}
                        for tid, ltype, lperiods in leaves_rows:
                            periods_list = [p.strip().upper() for p in lperiods.split(",") if p.strip()] if lperiods else []
                            leaves_config[tid] = {
                                "type": ltype,
                                "periods": periods_list
                            }
                            
                        on_leave_ids = list(leaves_config.keys())
                        
                        total_affected = 0
                        if on_leave_ids:
                            # 2. Get affected periods
                            c.execute("""
                                SELECT tt.class, tt.period_label, tt.teacher_id
                                FROM timetable tt
                                WHERE tt.weekday = ? AND tt.teacher_id IN ({})
                            """.format(",".join("?" * len(on_leave_ids))), (weekday, *on_leave_ids))
                            for r_class, r_period, r_tid in c.fetchall():
                                t_leave = leaves_config.get(r_tid)
                                if t_leave:
                                    if t_leave.get("type") == "partial":
                                        p_label = str(r_period).strip().upper()
                                        if not p_label.startswith("P"):
                                            p_label = f"P{p_label}"
                                        if p_label not in t_leave.get("periods", []):
                                            continue
                                    total_affected += 1
                                    
                        # 3. Get manual assignments
                        c.execute("""
                            SELECT id, date, period, class, original_teacher_name, substitute_teacher_name, subject, assigned_by, created_at, original_teacher_leave_type, original_teacher_leave_periods
                            FROM manual_substitute_assignments
                            WHERE date = ?
                        """, (target_date,))
                        rows = c.fetchall()
                        assigned_count = len(rows)
                        
                        if total_affected < assigned_count:
                            total_affected = assigned_count
                            
                        list_data = []
                        for r in rows:
                            ltype = r[9] if len(r) > 9 and r[9] else 'full'
                            lperiods = r[10] if len(r) > 10 and r[10] else ''
                            list_data.append({
                                "id": r[0],
                                "date": r[1],
                                "period": r[2],
                                "class": r[3],
                                "original_teacher": r[4],
                                "substitute_teacher": r[5],
                                "subject": r[6],
                                "assigned_by": r[7],
                                "created_at": r[8],
                                "leave_type": ltype,
                                "leave_periods": lperiods
                            })
                            
                        result = {
                            "success": True,
                            "data": {
                                "date": target_date,
                                "totalSubstitutes": total_affected,
                                "assigned": assigned_count,
                                "pending": max(0, total_affected - assigned_count),
                                "list": list_data
                            }
                        }
                    except Exception as e:
                        result = {"success": False, "message": f"Failed to load widget: {str(e)}"}

                elif action == "get_substitute_assignments_report":
                    from_date = data.get("fromDate", get_ist_now().strftime("%Y-%m-%d"))
                    to_date = data.get("toDate", from_date)
                    class_id = data.get("classId")
                    teacher_id = data.get("teacherId")
                    
                    query = """
                        SELECT id, date, period, class, original_teacher_name, substitute_teacher_name, subject, assigned_by, created_at, original_teacher_leave_type, original_teacher_leave_periods
                        FROM manual_substitute_assignments
                        WHERE date BETWEEN ? AND ?
                    """
                    params = [from_date, to_date]
                    
                    if class_id:
                        query += " AND UPPER(class) = UPPER(?)"
                        params.append(class_id)
                    if teacher_id:
                        query += " AND (original_teacher_id = ? OR substitute_teacher_id = ?)"
                        params.extend([teacher_id, teacher_id])
                        
                    query += " ORDER BY date DESC, period ASC, class ASC"
                    c.execute(query, tuple(params))
                    rows = c.fetchall()
                    
                    report_data = []
                    for r in rows:
                        ltype = r[9] if len(r) > 9 and r[9] else 'full'
                        lperiods = r[10] if len(r) > 10 and r[10] else ''
                        report_data.append({
                            "id": r[0],
                            "date": r[1],
                            "period": r[2],
                            "class": r[3],
                            "original_teacher": r[4],
                            "substitute_teacher": r[5],
                            "subject": r[6],
                            "assigned_by": r[7],
                            "created_at": r[8],
                            "leave_type": ltype,
                            "leave_periods": lperiods
                        })
                    
                    result = {"success": True, "data": report_data}

                elif action == "save_push_subscription":
                    phone = data.get("phone")
                    sub_json = data.get("subscription")
                    endpoint = data.get("endpoint")
                    user_agent = data.get("userAgent", "")
                    
                    if not sub_json or not endpoint:
                        result = {"success": False, "message": "Missing subscription details"}
                    else:
                        teacher_id = 0
                        if phone:
                            c.execute("SELECT id FROM teachers WHERE phone = ? OR username = ?", (str(phone), str(phone)))
                            row = c.fetchone()
                            if row:
                                teacher_id = row[0]
                        
                        raw_sub = json.dumps(sub_json) if isinstance(sub_json, dict) else str(sub_json)
                        c.execute("""
                            INSERT INTO push_subscriptions (teacher_id, endpoint, subscription_json, user_agent)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(endpoint) DO UPDATE SET
                                teacher_id=excluded.teacher_id,
                                subscription_json=excluded.subscription_json,
                                user_agent=excluded.user_agent,
                                created_at=CURRENT_TIMESTAMP
                        """, (teacher_id, endpoint, raw_sub, user_agent))
                        conn.commit()
                        result = {"success": True, "message": "Push subscription saved successfully"}

                elif action == "get_push_setting":
                    c.execute("SELECT value FROM system_settings WHERE key='push_notifications_enabled'")
                    row_e = c.fetchone()
                    enabled_val = row_e[0] if row_e else "1"
                    
                    c.execute("SELECT value FROM system_settings WHERE key='push_reminder_time'")
                    row_t = c.fetchone()
                    reminder_val = row_t[0] if row_t else "08:00"

                    c.execute("SELECT value FROM system_settings WHERE key='bell_schedule'")
                    row_bell = c.fetchone()
                    try:
                        bell_schedule = json.loads(row_bell[0]) if row_bell and row_bell[0] else []
                    except (TypeError, ValueError):
                        bell_schedule = []

                    c.execute("SELECT value FROM system_settings WHERE key='bell_delivery_log'")
                    row_bell_log = c.fetchone()
                    try:
                        bell_delivery_log = json.loads(row_bell_log[0]) if row_bell_log and row_bell_log[0] else []
                    except (TypeError, ValueError):
                        bell_delivery_log = []
                    
                    c.execute("SELECT value FROM system_settings WHERE key='vapid_public_key'")
                    row_pub = c.fetchone()
                    pub_key = row_pub[0] if row_pub else ""

                    c.execute("SELECT value FROM system_settings WHERE key='vapid_private_key'")
                    row_priv = c.fetchone()
                    priv_key = row_priv[0] if row_priv else ""
                    
                    c.execute("SELECT COUNT(*) FROM push_subscriptions")
                    sub_count = c.fetchone()[0]
                    
                    result = {
                        "success": True,
                        "enabled": str(enabled_val) in ["1", "true", "True"],
                        "reminder_time": reminder_val,
                        "bell_schedule": bell_schedule if isinstance(bell_schedule, list) else [],
                        "bell_delivery_log": bell_delivery_log if isinstance(bell_delivery_log, list) else [],
                        "vapid_public_key": pub_key,
                        "vapid_private_key": priv_key,
                        "subscription_count": sub_count
                    }

                elif action == "save_push_setting":
                    enabled = "1" if (data.get("enabled") is True or str(data.get("enabled")) in ["1", "true", "True"]) else "0"
                    reminder_time = data.get("reminder_time", "08:00")
                    bell_schedule = data.get("bell_schedule")
                    vapid_public = data.get("vapid_public_key")
                    vapid_private = data.get("vapid_private_key")
                    
                    c.execute("INSERT INTO system_settings (key, value) VALUES ('push_notifications_enabled', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (enabled,))
                    c.execute("INSERT INTO system_settings (key, value) VALUES ('push_reminder_time', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (reminder_time,))
                    if bell_schedule is not None:
                        clean_schedule = []
                        if isinstance(bell_schedule, list):
                            for entry in bell_schedule:
                                if not isinstance(entry, dict):
                                    continue
                                time_value = str(entry.get("time", ""))
                                if len(time_value) == 5 and time_value[2] == ":" and time_value[:2].isdigit() and time_value[3:].isdigit() and int(time_value[:2]) < 24 and int(time_value[3:]) < 60:
                                    clean_schedule.append({"id": str(entry.get("id") or time_value), "time": time_value, "enabled": entry.get("enabled") is not False, "message": str(entry.get("message") or "")[:200]})
                        c.execute("INSERT INTO system_settings (key, value) VALUES ('bell_schedule', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(clean_schedule),))
                    if vapid_public is not None:
                        c.execute("INSERT INTO system_settings (key, value) VALUES ('vapid_public_key', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(vapid_public),))
                    if vapid_private is not None:
                        c.execute("INSERT INTO system_settings (key, value) VALUES ('vapid_private_key', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(vapid_private),))
                        
                    conn.commit()
                    result = {"success": True, "message": "Push notification settings saved successfully"}

                elif action == "save_bell_delivery_log":
                    record = data.get("record")
                    if not isinstance(record, dict) or not record.get("key"):
                        result = {"success": False, "message": "Invalid bell delivery record"}
                    else:
                        c.execute("SELECT value FROM system_settings WHERE key='bell_delivery_log'")
                        row_log = c.fetchone()
                        try:
                            records = json.loads(row_log[0]) if row_log and row_log[0] else []
                        except (TypeError, ValueError):
                            records = []
                        if not isinstance(records, list):
                            records = []
                        records = [item for item in records if isinstance(item, dict) and item.get("key") != record["key"]]
                        records.append(record)
                        records = records[-100:]
                        c.execute("INSERT INTO system_settings (key, value) VALUES ('bell_delivery_log', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(records, ensure_ascii=False),))
                        conn.commit()
                        result = {"success": True, "message": "Bell delivery record saved"}

                elif action == "get_pending_scans_for_push":
                    today_date = get_ist_now().strftime("%Y-%m-%d")
                    query = """
                        SELECT t.id, t.name, t.phone, ps.endpoint, ps.subscription_json
                        FROM teachers t
                        JOIN push_subscriptions ps ON t.id = ps.teacher_id
                        LEFT JOIN teacher_attendance ta ON t.id = ta.teacher_id AND ta.date = ?
                        LEFT JOIN teacher_leaves tl ON t.id = tl.teacher_id AND tl.date = ?
                        WHERE (t.role IS NULL OR t.role != 'admin')
                          AND (t.is_teacher IS NULL OR t.is_teacher = 1)
                          AND ta.id IS NULL
                          AND (tl.id IS NULL OR tl.leave_type != 'full')
                    """
                    c.execute(query, (today_date, today_date))
                    rows = c.fetchall()
                    
                    pending = []
                    for r in rows:
                        sub_obj = None
                        try:
                            sub_obj = json.loads(r[4]) if r[4] else None
                        except Exception:
                            pass
                        pending.append({
                            "teacher_id": r[0],
                            "name": r[1],
                            "phone": r[2],
                            "endpoint": r[3],
                            "subscription": sub_obj
                        })
                    result = {"success": True, "data": pending, "date": today_date}

                elif action == "get_all_push_subscriptions":
                    c.execute("""
                        SELECT ps.id, ps.teacher_id, t.name, ps.endpoint, ps.subscription_json
                        FROM push_subscriptions ps
                        LEFT JOIN teachers t ON ps.teacher_id = t.id
                    """)
                    rows = c.fetchall()
                    subs = []
                    for r in rows:
                        sub_obj = None
                        try:
                            sub_obj = json.loads(r[4]) if r[4] else None
                        except Exception:
                            pass
                        subs.append({
                            "id": r[0],
                            "teacher_id": r[1],
                            "teacher_name": r[2] or "Faculty",
                            "endpoint": r[3],
                            "subscription": sub_obj
                        })
                    result = {"success": True, "subscriptions": subs}

                elif action == "delete_push_subscription":
                    endpoint = data.get("endpoint")
                    if endpoint:
                        c.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
                        conn.commit()
                    result = {"success": True, "message": "Subscription removed"}

                else:
                    result = {"success": False, "message": f"Unknown action: {action}"}

            except Exception as e:
                result = {"success": False, "message": f"Database Error: {str(e)}"}
            
            conn.close()
            print(json.dumps(result, ensure_ascii=False))

        # --- TELEGRAM BOT MODE (Legacy) ---
        else:
            sender = data.get("sender", "")
            username = data.get("username", "")
            chat_id = data.get("chat_id", "")
            text = data.get("message", "")
            notifications = []

            def send_whatsapp_message(chat_id_to_send, message_to_send):
                if chat_id_to_send and message_to_send:
                    notifications.append({"chat_id": str(chat_id_to_send), "message": str(message_to_send)})

            reply = handle_message(username, chat_id, text, send_whatsapp_message)
            result = {
                "reply": reply,
                "notifications": notifications
            }
            print(json.dumps(result, ensure_ascii=False))

    except json.JSONDecodeError as e:
        print(json.dumps({"success": False, "message": "Invalid JSON input"}, ensure_ascii=False))
    except Exception as e:
        import traceback
        # print(traceback.format_exc(), file=sys.stderr) # Log to stderr for node to catch
        print(json.dumps({"success": False, "message": str(e)}, ensure_ascii=False))

    sys.stdout.flush()
