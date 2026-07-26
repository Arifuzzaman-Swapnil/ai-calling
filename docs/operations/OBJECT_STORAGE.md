# Runbook: Object storage provisioning (P3-08)

Recordings, knowledge-base uploads and voice samples all live in Django's default storage.
Local disk is the development default; **staging and production must use a private object
store** — `config/validation.py` refuses to boot otherwise unless `ALLOW_LOCAL_MEDIA=True`
is set as an explicit acknowledgement.

This runbook is the provisioning half. The failure half is `STORAGE_OUTAGE.md`.

---

## 1. Why Cloudflare R2 is the recommendation

**The access pattern here is egress-heavy.** `frontend/src/components/RecordingPlayer.tsx`
loads the *entire* recording into a blob to draw the waveform, so every play is a full-file
download, and the download button fetches it again. R2 charges **$0 egress**; S3 charges
~$0.09/GB. At a few hundred calls a day the egress bill outruns the storage bill on S3.

At 90-day retention and ~180 GB steady state: R2 ≈ **$3/month**, S3 ≈ $4.14/month **plus**
egress and per-request charges.

Any S3-compatible store works — the code is provider-agnostic and `RECORDINGS_S3_ENDPOINT`
exists precisely for this. Three recipes are given below.

> **MinIO on the same VPS is not a real option for production.** It gives you S3 *semantics*
> with zero durability gain — the recordings still die with the host, which is the exact
> problem P3-08 exists to solve. Its legitimate use is as a CI service container.

---

## 2. The three compatibility rules that actually matter

These are why the S3 path in this repo had never successfully run before Phase 3. Each one
fails only at the *first real upload*, so none of them show up in a config review.

| Rule | Why |
|---|---|
| **Do not send `default_acl`** | Every bucket created after April 2023 defaults to Object Ownership = *Bucket owner enforced* and rejects ACL headers with `AccessControlListNotSupported`. R2 has no ACL concept at all. Privacy comes from the bucket policy. Leave `RECORDINGS_S3_DEFAULT_ACL` unset. |
| **`region_name` must be `auto` on R2** | An empty region produces an opaque SigV4 signature failure. Boot validation now catches this. |
| **`boto3 < 1.36`** | botocore 1.36 enables request checksums by default (`x-amz-checksum-crc32`), which R2 and older MinIO reject. `requirements.txt` pins `boto3==1.35.99` for this reason — do not casually bump it. |

---

## 3. Provisioning (Cloudflare R2)

1. **Create two buckets** — `ai-calling-recordings-staging` and
   `ai-calling-recordings-production`. Separate buckets, not separate prefixes: the point is
   that a staging credential cannot reach production data.
2. **Create two API tokens**, one per bucket, each scoped to *Object Read & Write* on that
   bucket only. Verify the staging token gets `AccessDenied` against the production bucket
   before you go any further — certification row 7.14 checks exactly this.
3. **Lifecycle rules** (see §5 for why these are ceilings, not the mechanism):
   - prefix `recordings/` → expire at `RECORDING_RETENTION_DAYS + 7` days
   - prefix `healthcheck/` → expire after 1 day (cleans up probe objects orphaned by a crash)
   - abort incomplete multipart uploads after 7 days
4. **CORS**, required only if `RECORDINGS_S3_SIGNED_URLS=True`:
   ```json
   [{"AllowedOrigins": ["https://<dashboard-host>"],
     "AllowedMethods": ["GET", "HEAD"],
     "AllowedHeaders": ["Range"],
     "ExposeHeaders": ["Content-Length", "Content-Range", "Accept-Ranges", "ETag"],
     "MaxAgeSeconds": 3600}]
   ```
5. **Do NOT enable versioning** without a noncurrent-version expiration of ≤1 day. With
   versioning on, the retention purge's delete only writes a delete marker — the audio
   survives as a noncurrent version and the retention promise is quietly broken.

### Environment

```bash
# Cloudflare R2
RECORDINGS_S3_BUCKET=ai-calling-recordings-production
RECORDINGS_S3_REGION=auto                     # R2 requires this literal
RECORDINGS_S3_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
RECORDINGS_S3_ACCESS_KEY_ID=...
RECORDINGS_S3_SECRET_ACCESS_KEY=...
# RECORDINGS_S3_DEFAULT_ACL   ← leave unset
RECORDINGS_S3_SIGNED_URLS=false               # see §4 before enabling
RECORDING_RETENTION_DAYS=90
```

```bash
# AWS S3
RECORDINGS_S3_BUCKET=ai-calling-recordings-production
RECORDINGS_S3_REGION=us-east-1
RECORDINGS_S3_ACCESS_KEY_ID=...
RECORDINGS_S3_SECRET_ACCESS_KEY=...
```

```bash
# MinIO (CI / local only)
RECORDINGS_S3_BUCKET=recordings
RECORDINGS_S3_REGION=us-east-1
RECORDINGS_S3_ENDPOINT=http://minio:9000
RECORDINGS_S3_ADDRESSING_STYLE=path           # MinIO needs path style
RECORDINGS_S3_ACCESS_KEY_ID=minioadmin
RECORDINGS_S3_SECRET_ACCESS_KEY=minioadmin
```

---

## 4. Signed URLs vs the streaming proxy

Default is **off**, and that is a deliberate trade rather than an oversight.

`api/views.py::call_recording` is the only place three controls are enforced per request:
the `recording_downloads` kill switch, tenant scoping, and the download audit row. A
presigned URL is a **bearer token for that object until it expires** — it cannot be revoked,
and it works for anyone it is forwarded to.

With `RECORDINGS_S3_SIGNED_URLS=True` the view still runs all three checks and only *then*
302s to a short-TTL URL, so the authorization boundary is unchanged and bytes stop flowing
through gunicorn. **The TTL is the entire blast radius** — keep
`RECORDINGS_S3_SIGNATURE_TTL` small (default 300s). If minting fails the view falls back to
streaming, so a signing outage never takes recordings offline.

---

## 5. Retention: the app purges, the bucket is a backstop

`purge_expired_recordings` (beat, daily) stays **authoritative**. It does something a
lifecycle rule cannot: it flips `recording_status` to `expired` and stamps
`recording_deleted_at`.

If a bucket rule deletes the bytes on its own, the database still claims `verified` — and
then `verify_stored_objects` marks the row **`failed` / `object_missing`**, misreporting
routine retention as data loss. That is why the lifecycle window is `retention + 7 days`: in
normal operation the app always wins and the rule never fires; if beat is down for a week
the compliance ceiling still holds.

---

## 6. Cutover (zero downtime)

```bash
# 1. Dry run — counts and total bytes, writes nothing.
python manage.py migrate_media --direction local-to-s3

# 2. Copy while still SERVING from disk. Every object is re-read and sha256-verified;
#    the source is never deleted.
python manage.py migrate_media --direction local-to-s3 --execute --confirm=migrate

# 3. Set the env vars from §3 and redeploy the SAME image tag.
# 4. Verify:
curl -sH "Authorization: Bearer $STAFF" https://<host>/api/health/overview | jq '.components[] | select(.component=="object_storage")'
python manage.py verify_stored_objects --sample 200
#    …and play three recordings in the dashboard.

# 5. Only after a week of clean operation:
python manage.py migrate_media --prune-source --confirm=prune
```

### Rollback

Unset `RECORDINGS_S3_BUCKET`, set `ALLOW_LOCAL_MEDIA=True`, redeploy the same tag. The local
files are still present because step 5 has not run.

**If recordings were ingested during the S3 window they exist only in the bucket** — run
`migrate_media --direction s3-to-local --execute --confirm=migrate` *before* deleting
anything from it.

---

## 7. Verification checklist

- [ ] `GET /api/health/overview` shows `object_storage: healthy` with the **expected bucket**
      (staging must not report the production bucket).
- [ ] A recording plays end to end in the dashboard.
- [ ] `python manage.py verify_stored_objects --sample 200` reports 0 missing.
- [ ] The staging token gets `AccessDenied` against the production bucket.
- [ ] The lifecycle rule window is greater than `RECORDING_RETENTION_DAYS`.
- [ ] Versioning is off, or noncurrent expiration is ≤1 day.
