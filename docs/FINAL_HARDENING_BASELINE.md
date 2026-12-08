# MEDNEXUS — Final Hardening Baseline Audit (Phase 0)

**Branch:** `main`  
**Starting Commit:** `7009c4e` (immediately following `44d3df8` with formatting-only commit `style(frontend): format union parameter types in api client`)  
**Working Tree State:** Clean (`git status --short` empty; `.env` ignored by `.gitignore`)

---

## 1. Baseline Verification Commands & Recorded Results

All baseline quality gates were green at `44d3df8` / `7009c4e`:

| Suite / Tool | Command | Baseline Result |
|---|---|---|
| Alembic Migration Cycle | `alembic downgrade base && alembic upgrade head` | PASS (`0001` → `0006_refresh_tokens_auth`) |
| Backend Lint | `ruff check .` | PASS (0 issues) |
| Backend Strict Typing | `mypy app` | PASS (0 issues across 43 files, 0 `# type: ignore`) |
| Backend Tests | `pytest -v` | PASS (`72 passed`, 0 failed) |
| Frontend Audit | `npm audit` | PASS (`0 vulnerabilities`) |
| Frontend Tests + `axe-core` | `npm test -- --run` | PASS (`22 passed` across 5 files, 0 `axe-core` violations) |
| Frontend Typecheck & Lint | `npm run typecheck && npm run lint` | PASS (0 errors, 0 warnings) |
| Frontend Production Build | `npm run build` | PASS (`840 ms`, 0 warnings) |
| Live Playwright E2E | `npm run test:e2e` | PASS (`2 passed` in Chromium against built `dist/`, FastAPI, PG 16) |

---

## 2. Discrepancies & Remaining Weaknesses Identified in Baseline Audit

1. **[HIGH — Security / Auth Consistency]** `POST /api/auth/login` and `POST /api/auth/refresh` still returned `access_token` in JSON response bodies (`LoginResponse`) while also setting `HttpOnly` cookies (`mednexus_access`). Any XSS payload calling `/api/auth/refresh` could exfiltrate the raw access JWT from JSON, defeating `HttpOnly` cookie isolation.
2. **[MEDIUM — Security / Edge Headers]** `frontend/nginx.conf` lacked a `Content-Security-Policy` header compatible with the Vite SPA and OpenStreetMap tile origins (`https://*.tile.openstreetmap.org`).
3. **[MEDIUM — Performance Benchmarks]** `backend/scripts/benchmark_db.py` tested up to 1,000 facilities and 100,000 batches, but only 5,000 transfers (below the 20,000-transfer target) and did not benchmark `refresh_tokens` lookup or evaluate `OFFSET` vs keyset pagination empirically.
4. **[MEDIUM — E2E & Accessibility Depth]** `frontend/e2e/mednexus.spec.ts` did not yet run live `axe-core` scans in Playwright, keyboard navigation assertions (`Tab`/`Escape`), batch verification step, facility map inspection, partial receipt scenario, or `POST /api/auth/refresh` failure after logout.
5. **[MEDIUM — Documentation Accuracy]** `README.md` still documented Phase 1–5 endpoints without `/api/auth/refresh`, `/api/auth/logout`, `HttpOnly` cookie + CSRF lifecycle, `dispatch`/`receive` idempotency, migrations `0001`–`0006`, or Playwright E2E commands.
