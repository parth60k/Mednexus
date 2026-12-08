# MEDNEXUS — Final Accessibility Report

**Target Standard:** WCAG 2.2 AA  
**Clear Distinction:** Automated `axe-core` and Playwright keyboard verification are **complete and passing (0 violations)**; manual human assistive-technology testing (NVDA, VoiceOver, TalkBack) remains **outstanding** and is documented explicitly below.

---

## 1. Automated Verification Results

1. **Vitest `axe-core` Suite (`frontend/src/app/pages/Accessibility.test.tsx`) — 11 / 11 Passed:**
   - **0 violations** across all 10 major screens: Public Landing Page, Login, Overview, Network Map + Facility List, Inventory, Shortages, Supply Matching, Simulator, Transfers, and Audit Log.
   - Automated keyboard & screen-reader semantics test verifies `<label>` associations, `role="alert"` on failed login, `role="option"` + `aria-selected="true"` on `FacilityList`, and `Escape` key dismissal of `FacilityDrawer`.
2. **Live Chromium Playwright `axe-core` (with Real Computed CSS Color-Contrast) — 0 Violations:**
   - Executed `axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] })` inside live Playwright Chromium against the built production SPA (`dist/`) on Public Landing, Login, Overview, and Inventory — **0 violations** (including `color-contrast`, landmarks, heading hierarchy, and labels).
   - Verified keyboard flow on `/app/map`: focusing `FacilityList` option → pressing `Enter` opens `FacilityDrawer` → pressing `Escape` closes `FacilityDrawer`.
3. **Visual, Motion & Forced-Colors Support (`app.css`, `public.css`):**
   - `@media (forced-colors: active)` border and `Highlight` focus/selected-state rules.
   - `3px solid` `:focus-visible` outlines with `2px` offset.
   - `@media (prefers-reduced-motion: reduce)` disables transitions/animations.
   - Non-color text labels accompany every shortage severity, batch status, and transfer state badge.
   - Complete keyboard-accessible semantic facility list (`FacilityList`) remains 100% functional if OpenStreetMap tiles fail to load.

---

## 2. Outstanding Manual Verification

- **NVDA (Windows), VoiceOver (macOS/iOS), and TalkBack (Android):** Full human screen-reader verification has **not** been executed in this automated environment. The step-by-step evaluation checklist is maintained in `docs/ACCESSIBILITY_AUDIT.md` (Section 7).
- **Leaflet Third-Party Map Canvas:** Leaflet's internal map canvas retains minor third-party focus-order quirks; keyboard users are served by the synchronized `FacilityList` alternative.
