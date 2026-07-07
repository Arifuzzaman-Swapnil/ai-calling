# Jahid Khan — AI Calling Dashboard (frontend)

React + Vite + TypeScript + Tailwind SPA for the AI calling system. Consumes the Django
backend's read/action API and provides a public lead-capture form.

## Screens
- **Overview** (`/`) — KPI cards (total/hot/booked/conversion), recent leads, pipeline by status.
- **Leads** (`/leads`) — searchable, filterable table; click a row for detail.
- **Lead detail** (`/leads/:id`) — qualification, call history with transcript + recording,
  appointments, messages, and **Call now** / **Mark DNC** actions.
- **Appointments** (`/appointments`) — native-calendar bookings (upcoming / past).
- **Public lead form** (`/apply`) — standalone branded form → `POST /api/leads/intake`.

## Run
```bash
cd frontend
cp .env.example .env          # VITE_API_BASE=http://localhost:8000/api
npm install
npm run dev                   # http://localhost:5173
```
The backend must be running on `:8000` with CORS allowing `http://localhost:5173`
(already configured in `backend/config/settings.py`).

```bash
# in another terminal
cd backend && . .venv/Scripts/activate && python manage.py runserver
```

## Build
```bash
npm run build        # type-checks (tsc) then bundles to dist/
npm run preview      # serve the production build
```

## Structure
```
src/
  api/client.ts     # axios + typed API calls
  types.ts          # mirrors Django models/serializers
  lib/format.ts     # date/phone/budget helpers
  components/        # Layout, Sidebar, TopBar, KpiCard, badges, Spinner, EmptyState
  pages/             # Overview, Leads, LeadDetail, Appointments, PublicLeadForm
```

## Notes
- Data fetching/caching via TanStack Query; actions optimistically refetch lead + metrics.
- No auth on the API in this MVP (demo). Add a token guard before production.
