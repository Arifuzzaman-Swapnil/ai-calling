# AI Calling System

A multi-tenant AI calling platform with a Django backend and a FastAPI voice relay.

## Prerequisites
- Python 3.11+
- Node.js 18+
- PostgreSQL or SQLite
- Redis (for Celery)

## Environment Variables
Create a `.env` file in `backend/config/`:
```env
DEBUG=True
SECRET_KEY=your-dev-secret-key
FIELD_ENCRYPTION_KEY=your-32-byte-base64-key=
DATABASE_URL=sqlite:///db.sqlite3

# Celery / Redis
CELERY_ENABLED=False # Set to True to use real Celery workers

# Voice providers (Default is twilio)
VOICE_PROVIDER=twilio
VOICE_PUBLIC_BASE=https://your-ngrok-url.app

# Default Outbound Email
DEFAULT_FROM_EMAIL=noreply@yourdomain.com
```

## Local Setup
1. **Backend**
   ```bash
   cd backend
   python -m venv venv
   source venv/Scripts/activate # Windows
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py createsuperuser
   ```
2. **Frontend**
   ```bash
   cd frontend
   npm install
   npm run build
   ```

## Running Locally (Dev)
You need to run these components simultaneously:
1. **Django API**: `cd backend && python manage.py runserver 8000`
2. **FastAPI Relay**: `cd backend && uvicorn voice.relay_server:app --port 8001 --reload`
3. **Frontend**: `cd frontend && npm run dev`
4. **Celery Worker** (optional, if CELERY_ENABLED=True): `cd backend && celery -A config worker -l INFO`
5. **Scheduler** (if CELERY_ENABLED=True, run beat, or use daemon): `cd backend && python manage.py run_scheduler`

## Production Deployment Notes
- Set `DEBUG=False`.
- Provide a real PostgreSQL `DATABASE_URL`.
- Ensure `FIELD_ENCRYPTION_KEY` is securely stored and never lost (otherwise tenant secrets are lost).
- Serve the Django app via Gunicorn behind HTTPS.
- Use a Redis instance for Celery to ensure asynchronous tasks (Google Calendar syncing) do not block web requests.
