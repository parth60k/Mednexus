# MEDNEXUS — Accessibility & Responsive Design Audit (WCAG 2.2 AA Target)

This document records the automated and structural accessibility verification performed across all 10 major MEDNEXUS screens, the violations identified and remediated, keyboard and map-alternative design guarantees, responsive breakpoints, and honest remaining limitations.

---

## 1. Tools & Verification Methodology

1. **Automated `axe-core` Integrated in CI / Vitest (`frontend/src/app/pages/Accessibility.test.tsx`):**
   - Runs `axe.run()` directly inside Vitest (`npm test`) against all 10 major rendered React screens.
   - Note: `jsdom` does not compute CSS layout/paint colors, so `color-contrast` is disabled in the `jsdom` runner and verified separately against live computed CSS in Chromium.
2. **Live Headless Chromium + `axe-core` Color-Contrast & Landmark Audit (Commit `ec3a065`):**
   - Executed `axe-core` in live Chromium with full CSS rendering (`color-contrast`, `landmark-one-main`, `region`, `heading-order`, `scrollable-region-focusable`, `label`, `aria-valid-attr`) across all 10 live routes.
   - **Result:** `TOTAL_AXE_VIOLATIONS = 0` across all 10 live screens after remediating the 6 violations listed below.
3. **Structural Keyboard & Semantic Tests (`NetworkMapPage.test.tsx`, `TransfersPage.test.tsx`, `Phase4Pages.test.tsx`, `Phase6Product.test.tsx`):**
   - Verifies semantic roles (`role="listbox"`, `role="option"`, `aria-selected`, `role="alert"`, `role="status"`), keyboard selection, and drawer interactions.

---

## 2. Pages Audited (10 / 10)

| # | Route / Component | Automated Vitest `axe-core` | Live Chromium `axe-core` (incl. contrast) |
|---|---|---|---|
| 1 | Public Landing Page (`/`, `LandingPage`) | **0 violations** | **0 violations** |
| 2 | Authentication (`/login`, `LoginPanel`) | **0 violations** | **0 violations** |
| 3 | Overview Dashboard (`/app/overview`, `OverviewPage`) | **0 violations** | **0 violations** |
| 4 | Network Map & Facility List (`/app/map`, `NetworkMapPage`) | **0 violations** | **0 violations** |
| 5 | Inventory & Verification (`/app/inventory`, `InventoryPage`) | **0 violations** | **0 violations** |
| 6 | Shortages (`/app/shortages`, `ShortagesPage`) | **0 violations** | **0 violations** |
| 7 | Supply Matching (`/app/matching`, `SupplyMatchingPage`) | **0 violations** | **0 violations** |
| 8 | Disruption Simulator (`/app/simulator`, `SimulatorPage`) | **0 violations** | **0 violations** |
| 9 | Transfers & Lifecycle (`/app/transfers`, `TransfersPage`) | **0 violations** | **0 violations** |
| 10 | Audit Trail (`/app/audit`, `AuditLogPage`) | **0 violations** | **0 violations** |

---

## 3. Concrete Violations Found & Remediated

During live `axe-core` and manual keyboard inspection (remediated in commits `ec3a065` and Phase F):
1. **Color contrast on muted badges/secondary text:** Darkened secondary text tokens and badge foreground colors in `frontend/src/styles/app.css` and `frontend/src/styles/public.css` to meet ≥ 4.5:1 WCAG AA contrast for normal text.
2. **Scrollable regions not keyboard-focusable:** Added `tabIndex={0}` to scrollable table wrappers and `.drawer-body` containers so keyboard-only users can scroll wide tables and drawers with arrow keys.
3. **Landmark & skip-navigation semantics:** Ensured every authenticated page renders inside `<main>` with a single `<h1>`, explicit `<nav aria-label="...">`, and a visible-on-focus skip-to-content link.
4. **Form label & error associations:** Verified every `<input>` and `<select>` filter across Inventory, Shortages, Matching, Simulator, Transfers, Audit, and Login has a programmatic `<label htmlFor="...">` and `role="alert"` / `role="status"` live announcements.
5. **Pagination accessibility:** Added explicit `aria-label="Transfers pagination"`, disabled-state attributes, and clear `Page X of Y` text on paginated Inventory, Transfers, and Audit views.

---

## 4. Non-Color Indicators & Map Accessibility

- **Never color-only:** Every shortage severity (`critical`, `high`, `watch`, `healthy`, `unknown`), batch verification/eligibility state (`verified`, `unverified`, `quarantined`, `expired`), and transfer lifecycle state (`requested`, `approved`, `dispatched`, `received`, `rejected`) renders explicit text labels alongside color styling.
- **Complete keyboard-accessible map alternative:** `NetworkMapPage` pairs the Leaflet map with a synchronized semantic `<ul role="listbox">` (`FacilityList`) showing facility name, type, address, highest risk level, usable stock, and active shortage count. Selecting via keyboard updates `aria-selected="true"` and opens `FacilityDrawer` (dismissible via `Escape`). If OpenStreetMap tiles fail to load, the full facility list, filters, and drawer remain 100% functional.

---

## 5. Responsive Breakpoints & Layout Integrity

`frontend/src/styles/app.css` and `frontend/src/styles/public.css` define responsive grid and sidebar collapse rules tested across:
- **Mobile:** `360 × 800`, `390 × 844` (sidebar collapses into accessible mobile header/menu; data tables scroll horizontally inside `.table-scroll` containers without page-level horizontal overflow).
- **Tablet:** `768 × 1024` (map + facility list stack cleanly; filter bars wrap without clipping).
- **Desktop:** `1280 × 800`, `1440 × 900` (full sidebar + synchronized split map/list and queue/detail layouts).

---

## 6. Forced-Colors, Focus Treatment & Dynamic Announcements

- **Forced-Colors / Windows High Contrast (`@media (forced-colors: active)`):** Added explicit high-contrast border (`1px solid ButtonBorder`) and selected/focus outline (`Highlight`) rules in `frontend/src/styles/app.css` and `frontend/src/styles/public.css` so buttons, status badges, navigation links, facility options, inputs, and cards remain legible when forced colors are active.
- **Visible Focus Indicators:** Upgraded `:focus-visible` outlines to `3px solid` with `2px` offset across both the authenticated application and the public landing page.
- **Dynamic Screen-Reader Announcements:** Error states use `role="alert"`; loading states and action feedback use `role="status"`; pagination status indicators use `aria-live="polite"`.
- **Automated Keyboard & Form-Error Verification (`Accessibility.test.tsx`):** Automated test #11 verifies accessible `<label>` associations on LoginPanel, `role="alert"` error announcement on invalid credentials, `role="option"` + `aria-selected="true"` on `FacilityList`, and `Escape` key dismissal of `FacilityDrawer`.

---

## 7. Manual Screen-Reader Testing Checklist (Not Yet Executed)

> **Honest Status:** Manual human testing with NVDA, VoiceOver, and TalkBack has **not** been executed in this automated engineering environment. The checklist below must be executed by a human evaluator prior to claiming full WCAG 2.2 AA certification:

| Platform / AT | Verification Steps |
|---|---|
| **NVDA + Firefox/Chrome (Windows)** | 1. Navigate `/` and `/login` using `Tab` / `H` / `D` landmarks; confirm single `<h1>` and `role="alert"` announcement on failed login. 2. On `/app/map`, use `Tab` and `Enter` on `FacilityList` options; confirm `selected` state announces, drawer opens, and `Escape` closes it. 3. Navigate Inventory, Shortages, and Transfers tables using `Ctrl+Alt+Arrows` and verify `<th>` header announcements and `aria-live="polite"` pagination updates. |
| **VoiceOver + Safari (macOS / iOS)** | 1. Open Rotor (`VO+U`) on Overview, Shortages, and Transfers to verify clean Headings, Landmarks, and Form Controls lists. 2. Trigger Supply Matching and verify Eligible vs Excluded donor cards announce safety-stock figures and exclusion reasons without relying on color. 3. Confirm mobile menu and drawer usability at `390 × 844` on iOS VoiceOver swipe navigation. |
| **TalkBack + Chrome (Android)** | 1. Swipe through `/login` and `/app/inventory` at `360 × 800`; confirm touch targets and horizontal table scrolling do not trap focus. 2. Complete Approve → Dispatch → Receive flow and confirm `role="status"` feedback is spoken after each action. |

---

## 8. Honest Unresolved Limitations

Automated `axe-core` scans detect ~30–50% of WCAG 2.2 AA criteria and **do not** constitute a full manual WCAG 2.2 AA certification:
1. **Manual Assistive Technology Execution:** The NVDA / VoiceOver / TalkBack checklist in Section 7 has not yet been executed by human screen-reader evaluators.
2. **Leaflet Map Pin Keyboard Ergonomics:** While `FacilityList` provides a complete keyboard-accessible alternative, Leaflet's internal map canvas and zoom controls retain third-party focus-order quirks typical of interactive slippy maps.
