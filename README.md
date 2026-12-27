# Crunch

A self-hosted **Progressive Web App (PWA)** for daily calorie counting with AI food-photo estimation and personalized weekly weight-loss exercise planning.

Built with a **Python (FastAPI + SQLite)** backend, **TypeScript (React + Vite + Tailwind + Workbox PWA)** frontend, and packaged into a single rootless-friendly container.

## Features

- **Physique-Aware Daily Calorie Target**
  - Calculates **BMR** (Mifflin-St Jeor), **TDEE**, safe calorie deficit, BMI, projected timeline to goal weight, and protein/carb/fat macro targets.
  - Supports **Imperial (lb / ft-in)** and **Metric (kg / cm)** units plus weight check-in tracking.
- **Food Photo Calorie Estimation (Gemini AI)**
  - Snap a photo directly from your phone camera (or upload an image) before eating.
  - Uses the official `google-genai` SDK (`client.interactions.create`) with structured JSON output and defaults to **`gemini-3.5-flash-lite`** (fast, multimodal, high free-tier quota, low cost).
  - Returns itemized food breakdowns, portion assumptions, confidence rating, and editable calories/macros before saving to your diary.
  - Full manual food entry is always available as well.
- **Configurable Weekly Exercise Planner**
  - Set day-by-day intensity preferences (**Rest**, **Light**, **Moderate**, **Heavy**) and focus (**Balanced**, **Cardio**, **Strength**, **HIIT**, **Core**, **Mobility**) across Monday–Sunday.
  - Automatically generates a weekly plan with exact prescriptions (e.g., `3 × 25 reps — Jumping Jacks`, `25 min — Brisk Walking`, `3 × 35 sec — Forearm Plank`) scaled to your fitness level and weight.
  - Check off completed exercises, adjust sets/reps inline, add/remove exercises on any day, and use the built-in rest/interval timer.
- **Curated + Custom Exercise Selector**
  - 35+ built-in exercises spanning bodyweight, cardio, dumbbells, resistance bands, kettlebell, jump rope, pull-up bar, and cardio machines.
  - Filter by equipment or category, select which exercises belong in your weekly pool, or create custom exercises.
- **Installable PWA**
  - Add to your phone's home screen from Safari/Chrome for a standalone mobile-app experience with offline app-shell caching.

## Container Deployment (Podman / Docker)

1. Copy `.env.example` to `.env` and add your `GEMINI_API_KEY`:
   ```bash
   cp .env.example .env
   ```
2. Build and run with **Podman** (rootless-ready) or **Docker**:
   ```bash
   # Build image
   podman build -t crunch:latest .

   # Run with persistent volume for SQLite DB and meal photos
   mkdir -p ./data
   podman run -d --name crunch \
     -p 8000:8000 \
     --env-file .env \
     -v ./data:/data:Z \
     crunch:latest
   ```
   Or using Compose:
   ```bash
   podman compose up -d --build
   # or: docker compose up -d --build
   ```

The app runs on port `8000` (health check at `GET /api/health`). Place behind a reverse proxy such as Caddy or Nginx for HTTPS (required on mobile browsers for camera access and PWA installation).

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` | *(empty)* | Google AI Studio API key for food photo analysis |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini model used for food photos (e.g. `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-4-hydrogen`) |
| `CRUNCH_DATA_DIR` | `/data` | Directory where `crunch.db` and `uploads/` are stored |
| `CRUNCH_PHOTO_RETENTION_DAYS` | `7` | Days to retain uploaded meal photos before auto-cleanup (`0` disables; calorie logs are kept permanently) |
| `DATABASE_URL` | `sqlite:///$CRUNCH_DATA_DIR/crunch.db` | Optional SQLAlchemy DB URL override |
| `GOOGLE_HEALTH_CLIENT_ID` | *(empty)* | Google Cloud OAuth 2.0 Client ID for Google Health API steps & heart rate sync |
| `GOOGLE_HEALTH_CLIENT_SECRET` | *(empty)* | Google Cloud OAuth 2.0 Client Secret |
| `GOOGLE_HEALTH_REDIRECT_URI` | *(auto)* | Optional OAuth callback override (defaults to `https://<host>/api/google-health/callback`) |
| `GOOGLE_HEALTH_SYNC_INTERVAL_MINUTES` | `60` | Background watch sync interval in minutes (`0` disables auto-sync) |
| `CRUNCH_AUTH_MODE` | `proxy_optional` | `proxy_optional` (uses Caddy OAuth headers when present) or `proxy_required` (strict 401 without `Remote-Email`/`Remote-User`) |
| `CRUNCH_AUTH_LOGOUT_URL` | *(empty)* | Optional SSO sign-out URL shown in the top-right `⋮` menu |
| `MCP_ALLOWED_HOSTS` | *(empty)* | Comma-separated external hostnames allowed on `/mcp` (DNS-rebinding protection; localhost is always allowed) |
| `MCP_CF_ACCESS_TEAM_DOMAIN` | *(empty)* | Cloudflare Access team domain (e.g. `your-team.cloudflareaccess.com`) for `/mcp` JWT verification |
| `MCP_CF_ACCESS_AUD` | *(empty)* | Cloudflare Access Application Audience (AUD) tag for `/mcp` JWT verification |
| `MCP_DEFAULT_USER_EMAIL` | *(empty)* | Optional fallback user email for `/mcp` requests without an identity header or email claim |

## Embedded MCP Server (`/mcp`)

Crunch exposes a stateless **Model Context Protocol (MCP)** StreamableHTTP server at `/mcp` (and `/mcp/`) with 24 tools covering the daily dashboard, profile & calorie targets, weight check-ins, meal logging/editing/text estimation/cheat days, weekly workout schedules & preferences, exercise catalog, and Google Health watch metrics.

- **Cloudflare Access Auth & Multi-User Mapping:** Set `MCP_ALLOWED_HOSTS`, `MCP_CF_ACCESS_TEAM_DOMAIN`, and `MCP_CF_ACCESS_AUD` to require a Cloudflare-signed `Cf-Access-Jwt-Assertion` RS256 JWT on `/mcp`. The verified `email` claim automatically maps each caller to their matching Crunch user account (the same account used via Caddy OAuth `Remote-Email`).
- **Fail-Closed Verification:** Setting only one of `MCP_CF_ACCESS_TEAM_DOMAIN` or `MCP_CF_ACCESS_AUD` returns HTTP `503` on `/mcp` rather than bypassing auth.

## Multi-User Accounts with Caddy OAuth (`forward_auth`)

Crunch automatically creates an isolated database-backed account for each user authenticated by Caddy `forward_auth` (e.g., Tinyauth, Authelia, or oauth2-proxy) via `Remote-Email`, `Remote-User`, and `Remote-Name` headers. All user state—physique, target weight, calorie targets, weight logs, meals, exercise selections, weekly plans, and individual Google Health watch tokens—is stored per user in SQLite (`/data/crunch.db`).

When upgrading an existing single-user database, the first authenticated OAuth user automatically claims the existing data with zero data loss.

## Google Health API Setup (Steps & Heart Rate)

1. In [Google Cloud Console](https://console.cloud.google.com/), create or select a project and enable **Google Health API** (`health.googleapis.com`).
2. Configure **Google Auth Platform → Audience** (formerly *OAuth consent screen*) as **External**:
   - **Recommended for long-lived personal sync:** Click **Publish app** (**In production**). You do not need to submit for Google verification for personal use (under the 100-user unverified cap); you will see a one-time *"Google hasn't verified this app"* screen where you choose **Advanced → Go to Crunch (unsafe)**. Refresh tokens issued in **In production** mode do not expire after 7 days.
   - **Testing mode note:** If you leave the app in **Testing** mode (with your account under **Test users**), Google automatically expires OAuth refresh tokens every **7 days**, requiring you to click **Reconnect Google Health** weekly.
3. Create an **OAuth client ID** of type **Web application** and add your authorized redirect URI (shown with a one-click Copy button in Crunch **Settings**), e.g.:
   `https://<your-domain>/api/google-health/callback`
4. Add `GOOGLE_HEALTH_CLIENT_ID` and `GOOGLE_HEALTH_CLIENT_SECRET` to your `.env` file, restart the container, and click **Connect Google Health** in **Settings**.

## Local Development

### Backend
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
GEMINI_API_KEY=your_key uvicorn app.main:app --reload --port 8000
```

Run backend tests:
```bash
cd backend
.venv/bin/pytest -v
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```
The Vite dev server runs on `http://localhost:5173` and proxies `/api` and `/uploads` to `http://127.0.0.1:8000`.

## License

Copyright (C) 2026 Mike Woods

Crunch is licensed under the **GNU Affero General Public License v3.0 (`AGPL-3.0-only`)**. See [LICENSE](LICENSE) for the full text.

