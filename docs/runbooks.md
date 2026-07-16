# Production Runbooks

## 1. Database Backup (Postgres)

We run Postgres in a docker container named `db`. To create a backup, we execute `pg_dump` inside the container.

**Command:**
```bash
docker exec -t aicalling-db-1 pg_dump -U postgres -d ai_calling -F c > /path/to/backup/ai_calling_$(date +%Y%m%d).dump
```

*Note: Replace `aicalling-db-1` with the actual container name if different.*

## 2. Database Restore (Postgres)

To restore a database dump into the Postgres container:

**Warning:** This will overwrite existing data.
```bash
# First, drop the existing database (optional but recommended for clean restore)
docker exec -it aicalling-db-1 dropdb -U postgres ai_calling
docker exec -it aicalling-db-1 createdb -U postgres ai_calling

# Restore the dump
cat /path/to/backup/ai_calling_20260709.dump | docker exec -i aicalling-db-1 pg_restore -U postgres -d ai_calling
```

## 3. Media & Uploads Backup

Knowledge Base (KB) files are uploaded to the `media_volume` mounted at `/app/media` in the Django container. You must back this up alongside the database.

**Command:**
```bash
# Archive the docker volume contents
docker run --rm \
  -v aicalling_media_volume:/media \
  -v /path/to/backup:/backup \
  alpine tar -czvf /backup/media_$(date +%Y%m%d).tar.gz -C /media .
```

## 4. Secret Rotation

### `DJANGO_SECRET_KEY`
If compromised, update the `.env` file and restart the `django_api` and `celery_worker` containers.
**Impact:** Active user sessions (cookies) will be invalidated. Users will need to log in again. Password reset tokens will also be invalidated.

### `FIELD_ENCRYPTION_KEY`
This key encrypts sensitive Tenant configurations (like Twilio Auth Tokens and Telnyx API keys). 
**WARNING:** If you change this key without re-encrypting the database rows, the system will not be able to read existing tenant credentials. 
**Rotation Process:**
1. Write a custom Django management command to decrypt all `TenantConfig` rows using the OLD key.
2. Update the `.env` file with the NEW key.
3. Re-save all `TenantConfig` rows using the NEW key.
4. Restart the containers.
