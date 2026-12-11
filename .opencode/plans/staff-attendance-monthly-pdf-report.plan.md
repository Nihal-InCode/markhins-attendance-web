# Staff Att. → Monthly PDF Report (Management screen)

## Goal
In **Management → Staff Att.**, add a month selector + **Generate Report** button. On click, the system builds a monthly attendance matrix and shows it in a full-screen **PDF-style view** (same shell/markup pattern as the timetable "PDF View"), minimal and professional.

## Report layout (minimal, no extra text)
- White "paper" sheet inside the same full-screen overlay used by `timetablePdfOpen` (page.js:9982).
- Header inside sheet: **Staff Attendance** + month label (small uppercase) left, `MARKHINS HUB` right — mirrors timetable sheet header (page.js:10007).
- Table:
  - Sticky first column: **staff name** (role shown tiny under name only if it fits — keep to name only).
  - Top row: day numbers **1, 2, 3 …** (no month/year repetition).
  - Cells: **P** (emerald) if a scan record exists, **A** (gray) if not, blank for days with no session.
  - Right end per row: **SESSIONS · PRESENT · %**.
  - One footer row: month totals (total sessions, total present, overall %).
- Top overlay bar: `Back` button, small caps title **Staff Attendance PDF View**, month label as the heading (same as timetable).

## Data / rules (confirmed with user)
- Source: `getAllTeacherAttendanceHistory()` → `{ records, teachers }` (already used by `exportStaffAttendanceExcel`, page.js:1038). **No backend change.**
- **Sessions** = distinct dates in the selected month that have ≥1 staff scan record (holidays/weekends with no scan are skipped, so nobody is unfairly marked A).
- Single-scan system: record on that date = **P**, no record on a session date = **A**. (No half-day logic.)
- Exclude system accounts (`MARKHINS OFFICIAL` / `admin` / `guest`) using the same `isSystemAccount` filter as the Excel export (page.js:1027).
- Staff rows = all enrolled non-system staff (sorted by name), even if 0 present.
- Empty month → simple "No records for this month" line inside the sheet.

## Changes — `frontend/src/app/page.js`
1. **State** (near page.js:700):
   `staffReportMonth`, `staffReportMonths`, `staffReport`, `staffReportPdfOpen`, `staffReportBusy`.
2. **Month options**: extend `fetchTeacherAttData` (page.js:802) with the parallel `getAllTeacherAttendanceHistory()` call → derive distinct `YYYY-MM` keys (plus current month), descending, as `<select>` options; default = current month (or latest available).
3. **`generateStaffReport()`**: fetch history → filter records to selected month → build `{ monthKey, monthLabel, dates[], rows[{name, marks[], present, percent}], sessions, presentTotal, percentTotal }` → `setStaffReport` → `openStaffReportPdf()`.
4. **Open/close** mirroring `openTimetablePdf`/`closeTimetablePdf` (page.js:3528) with `history.pushState({..., staffReportPdf:true})`; add `setStaffReportPdfOpen(false)` to the existing `popstate` handler (page.js:2072).
5. **UI control bar**: compact white card right under the Staff Att. gradient header (page.js:8184), before KPI cards — month `<select>` + **Generate Report** button (indigo, matches existing button styling), loading spinner state while busy. Visible to anyone who can open the Staff Att. screen.
6. **PDF overlay JSX**: new block next to the timetable overlay (after page.js:10073), identical shell (`fixed inset-0 z-[100]`, header bar, `overflow-auto` + `min-w-[860px]` sheet) with sticky name column and 22px-wide day cells so 31 days + totals fit with horizontal scroll.

## Mirror
Apply the same edits to `frontend/src/app/page1.js` (repo keeps both files in sync — last commit dbeb772 touched both).

## Verification
- `npm run lint` (eslint) in `frontend/`.
- `npx next build` in `frontend/` to confirm the pages compile.
- Manual: open Management → Staff Att. → pick month → Generate Report → check P/A grid, totals, %, Back + phone back button close the overlay.
