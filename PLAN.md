# Carbon-X Full Project Repair & ML Plan (`PLAN.md`)

Created: 2026-12-13 | Lead: Antigravity | Cloud VM: GitHub Codespaces (`carbonx-fix-pjwg97pgrpjw29pvj`)

## Architecture & Disjoint Slice Ownership

### Slice 1 — Backend Core, Security & API Contracts (Codex `0.177.4` `-m gpt-6-luna` in `--worktree`)
- `backend/requirements.txt`, `backend/pyproject.toml`, `backend/app/security.py`: Migrate `python-jose[cryptography]` + `ecdsa` (`PYSEC-2026-4298`, `PYSEC-2026-1325`) to `PyJWT[cryptography]>=2.9.0`.
- `backend/app/phone_service.py`: Use `secrets.randbelow(900000) + 100000` instead of `random.randint`.
- `backend/app/routes/privacy_router.py`, `backend/app/routes/support_router.py`: Support corporate/phone-less callers cleanly (`c_id` identity key e.g. `corp:<c_id>`, or clean non-401 scoping) so Corporate Buyers on `/trust` and `/support` are never auto-logged out.
- `backend/app/routes/public_router.py`: Verify partial-sale certificates (`CX-...-01`) via derived certificate lookup (`credit_lifecycle.derive_certificates`) respecting redaction rules (`Retired` only publicly).
- `backend/app/routes/auth_router.py`, `backend/app/sample_data.py`: Support `mandal`/`id_type` cleanly if sent or align schema; ensure demo FPO officer flow (`9000000001` or `fpo-tg-001`) works end-to-end in demo mode.
- `backend/src/index.js`, `backend/src/routes/credits.js`: Require internal service auth (`X-Internal-Key` timing-safe compare against `BLOCKCHAIN_API_SECRET`) and restrict CORS origins when relay is enabled.
- `scripts/backup_data.py`: Add all trust tables (`consent_records`, `privacy_requests`, `corporate_settings`, `support_tickets`, `fpo_members`, `land_registry`) and verify archive payload integrity in `verify_backup()`.
- `backend/app/services/ml_service.py`: Remove unused crashing comparison-model load noise (`sklearn 1.10` safe), strictly validate extracted feature completeness from `model_card.json` without `0.0` imputation, handle `SOC` feature subset cleanly.
- `backend/tests/`: Add regression tests for corporate `/privacy/*` + `/support/tickets`, partial-sale `/verify/{cert_id}`, `PyJWT`, OTP randomness, `backup_data.verify_backup()`, and `ml_service` anti-zero-fill checks.

### Slice 2 — Real Non-Circular ML Model & Pipeline (Cloud EE / Colab / Modal + `ml/` / `backend/ml/`)
- Fix circular target leak in `ml/train.py` (moved cleanly out of React `src/`): `SOC` predictor matrix `X_soc` MUST strictly exclude `SOILGRIDS_*` target columns (use optical/red-edge/seasonal/phenology/terrain/SAR/GEDI predictors only!).
- Fix GEE SoilGrids asset paths (`projects/soilgrids-isric/soc_mean`, `projects/soilgrids-isric/ocs_mean`) + `ml/extract_features.py` + `scripts/ingest_soilgrids.py`; replace `NaN` in `model_card.json` with valid JSON `null`.
- Align `backend/app/routes/analyze_router.py` live feature extraction with `ml_service.py` serving contract so live scans supply the exact trained feature vector without zero-filling.
- Extract real multi-sensor satellite + SoilGrids + GBIF dataset via Earth Engine (`carbonx-507617`) / cloud runner, train fresh `scikit-learn` `QuantileRegressor` + `rf` + `gb` artifacts with 50km spatial block CV, and enforce the honest `spatial CV R² >= 0.2` quality gate per target (zero fabricated numbers).

### Slice 3 — Frontend Fixes, Zero ESLint Warnings & Hygiene (`Antigravity` + `OpenCode run` in disjoint files)
- Fix buyer 401 logout & UI guards: `src/pages/TrustCenter.jsx`, `src/pages/SupportCenter.jsx`, `src/App.jsx` (role-scoped `<ProtectedRoute>`, role-aware redirects), `src/components/Layout.jsx`, `src/context/LanguageContext.jsx`.
- Fix broken flows & honesty violations: `src/pages/FPODashboard.jsx` (`/farmer/passport/${fl.id}`, add `mandal`/`village` inputs, inspect `res.success`, remove hardcoded NDVI fallbacks `'0.72'`/`'0.54'`/`'-0.18'`, clear timeouts); `src/pages/FPOLogin.jsx` (wire `fpoLogin`, demo/verifier support); `src/pages/CreateListing.jsx` (honor `location.state?.farmId`, filter unverified farms); `src/pages/FarmOwnershipVerification.jsx` (`survey_no`, `extent_hectares`, `extent_acres`, status check instead of unreachable `catch` 401); `src/pages/SatellitePreview.jsx` (`StrictMode` safe ref, clear interval on success, surface save errors, no `reload()`); `src/pages/DetailedFarmAnalytics.jsx` (`data.history` WS fix, `Authorization` blob fetch for private photos, avoid `'demo'` pre-fetch); `src/pages/FarmerRegister.jsx`; `src/pages/VerifyPage.jsx` (`PY_API_BASE`); `src/pages/AdminDashboard.jsx` (remove fake `'Operational'` / `'SHA-256 Chain Active'` / sample fallbacks, fix `VM0042-r2` label); `src/pages/CertificateRetirementPage.jsx`; `src/pages/Marketplace.jsx`; `src/components/OfflineBanner.jsx`.
- Fix `public/sw.js` (remove duplicate `/manifest.json`, resilient caching, offline fallback, cache pruning).
- Eliminate all `14` `react-hooks/set-state-in-effect` ESLint warnings (`0 errors, 0 warnings`).
- Resolve all `npm audit` CVEs (`react-router-dom@^7.18.7` + `npm audit fix`).
- Remove/relocate stray & dead files (`src/*.py` + `.bak` -> `ml/`, delete `rename.js`, `pahani_layout.jpeg`, `backend/app/Dashboard.jsx`, `public/{design_preview,reference_board,ui_demo,vite.svg,manifest.json}`, unused `src/components/ui/`, `src/design-system/`, `src/utils/farmAnalytics.js`, `PrototypeNav.jsx`, `GEEMap.jsx`, `GEESatelliteMap.jsx`, `App.css`, and audit/prune dead `api.js` exports).
- Add Vitest & Playwright regression tests (`tests/unit/`, `e2e/`).

### Slice 4 — Flutter Mobile Client (`mobile/`)
- `mobile/lib/src/session_store.dart`, `mobile/pubspec.yaml`: Encrypt session token storage (`flutter_secure_storage` with graceful test platform fallback) and persist/enforce `user.role`.
- `mobile/lib/src/app.dart`, `mobile/lib/src/api_client.dart`: Fix `+91` paste truncation before 10-digit clamp; parse decimal strings safely (`num.tryParse`); avoid 4-tab parallel fetch storm on sign-in; improve `--profile` local dev note; add role-aware routing & wallet reconciliation / trust metrics views; tighten `mobile/android/app/build.gradle.kts` TODOs & release signing env config.
- Add Flutter unit/widget tests (`ApiClient`, `SessionStore`, `+91` paste, `WalletPage`, `TrustPage`) and verify via Flutter SDK in Codespace.

### Slice 5 — DevOps, Docker, Nginx, Vercel, CI & Docs
- `nginx.conf`: Allow Razorpay & Google Fonts in CSP (`checkout.razorpay.com`, `fonts.googleapis.com`, `fonts.gstatic.com`), duplicate security headers in `location /assets/`, add Docker DNS `resolver 127.0.0.11` for `backend-bc`.
- `Makefile`, `scripts/devops.ps1`, `scripts/devops.sh`: Fix `dev`/`down-dev`/`clean` to pass `-f docker-compose.yml -f docker-compose.dev.yml` and align printed port docs.
- `Dockerfile`, `backend/Dockerfile.node`, `Dockerfile.dockerignore`, `.dockerignore`: Upgrade Node 20 -> Node 22 (`vite 8` / `vitest 4`), harden `COPY blockchain/artifacts`, exclude test/mobile/prototype assets.
- `vercel.json`: Document/clean API rewrite behavior cleanly for static SPA vs reverse proxy.
- `.github/workflows/security-audit.yml` (add `checkout` in `dependabot-note`, Node 22) and `.github/workflows/monitor.yml` (`@v7` actions).
- Fix duplicated & stale `SETUP.md` (remove `rbdyzeuucgqkhlikbpnd`, `carbonsetu-496709`, `otp_codes`), update `backend/src/services/gee.js`, `docs/MODEL_CARD.md`, `docs/TEST_PLAN.md`, `docs/BACKLOG.md`, `AGENTS.md`.

## Verification Commands (Cloud Codespace `carbonx-fix-pjwg97pgrpjw29pvj`)
- `npm run lint` (0 errors, 0 warnings)
- `npm run test` (Vitest)
- `npm run build`
- `npm audit` (0 vulns)
- `/tmp/carbonx-venv/bin/pip-audit -r backend/requirements.txt` (0 vulns)
- `cd backend && python -m unittest discover tests` (all green)
- `npm run test:e2e` (all Playwright + axe checks green)
- `cd blockchain && npx hardhat test` (7+ passing)
- `docker compose config && docker compose -f docker-compose.yml -f docker-compose.dev.yml config && docker compose build`
- `cd mobile && flutter analyze && flutter test`
- `codex.exe exec review` from Lead before committing.
