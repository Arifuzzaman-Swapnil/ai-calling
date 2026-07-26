"""
Move stored media between local disk and object storage (Phase 3, P3-08).

    python manage.py migrate_media --direction local-to-s3            # dry run (default)
    python manage.py migrate_media --direction local-to-s3 --execute --confirm=migrate
    python manage.py migrate_media --direction s3-to-local --execute --confirm=migrate
    python manage.py migrate_media --prune-source --confirm=prune     # only after verifying

Design rules, each of which exists because the obvious alternative loses data:

  * BIDIRECTIONAL. This is also the rollback tool. A one-way migration means a bad cutover
    can only be undone by hand.
  * VERIFIED. Every copy is re-read from the target and sha256-compared before it counts;
    for recordings the digest is also checked against the stored `recording_sha256`.
  * NEVER DELETES THE SOURCE. Pruning is a separate, later, explicitly-confirmed pass.
  * IDEMPOTENT AND RESUMABLE. An object already present at the target with a matching hash
    is skipped, so an interrupted run can simply be re-run.
  * ALL THREE FileFields, not just recordings. CallLog.recording_file is the obvious one;
    KnowledgeDocument.file and VoiceSample.audio_file are easy to forget and their loss
    silently breaks the knowledge base and the voice-preview UI.
"""
import hashlib

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError


def _sha(fh) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: fh.read(1024 * 256), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _targets():
    """(model, field_name, label) for every FileField that holds tenant media."""
    from crm.models import CallLog

    out = [(CallLog, "recording_file", "recordings")]
    try:
        from tenants.models import KnowledgeDocument

        out.append((KnowledgeDocument, "file", "knowledge documents"))
    except (ImportError, AttributeError):
        pass
    try:
        from tenants.models import VoiceSample

        out.append((VoiceSample, "audio_file", "voice samples"))
    except (ImportError, AttributeError):
        pass
    return out


class Command(BaseCommand):
    help = "Copy stored media between local disk and object storage, with verification."

    def add_arguments(self, parser):
        parser.add_argument("--direction", choices=["local-to-s3", "s3-to-local"],
                            default="local-to-s3")
        parser.add_argument("--execute", action="store_true",
                            help="Actually copy. Without this the command is a dry run.")
        parser.add_argument("--confirm", default="",
                            help='Must be "migrate" with --execute, or "prune" with --prune-source.')
        parser.add_argument("--prune-source", action="store_true",
                            help="Delete verified source objects. Run only after a verified copy.")

    def _storages(self, direction):
        """(source, target). Built explicitly rather than relying on default_storage, so the
        direction is unambiguous regardless of how the process happens to be configured."""
        from django.core.files.storage import FileSystemStorage

        local = FileSystemStorage(location=str(settings.MEDIA_ROOT))
        if not getattr(settings, "RECORDINGS_S3_BUCKET", ""):
            raise CommandError(
                "RECORDINGS_S3_BUCKET is not configured — there is no object store to move "
                "to or from. Set it (and its credentials) first.")
        try:
            from storages.backends.s3 import S3Storage
        except ImportError as exc:  # pragma: no cover
            raise CommandError("django-storages is not installed") from exc

        options = settings.STORAGES["default"]["OPTIONS"]
        remote = S3Storage(**options)
        return (local, remote) if direction == "local-to-s3" else (remote, local)

    def handle(self, *args, **opts):
        execute = opts["execute"]
        prune = opts["prune_source"]

        if prune and opts["confirm"] != "prune":
            raise CommandError('Pruning deletes data — pass --confirm=prune to proceed.')
        if execute and not prune and opts["confirm"] != "migrate":
            raise CommandError('Pass --confirm=migrate to actually copy.')

        source, target = self._storages(opts["direction"])
        totals = {"checked": 0, "copied": 0, "skipped": 0, "failed": 0, "pruned": 0}

        for model, field_name, label in _targets():
            qs = model.objects.exclude(**{field_name: ""})
            self.stdout.write(self.style.MIGRATE_HEADING(f"\n{label}: {qs.count()} row(s)"))
            for obj in qs.iterator():
                name = getattr(obj, field_name).name
                if not name:
                    continue
                totals["checked"] += 1
                try:
                    self._one(obj, name, source, target, execute, prune, totals, model,
                              field_name)
                except Exception as exc:
                    totals["failed"] += 1
                    self.stderr.write(f"  {name}: {type(exc).__name__}: {exc}")

        mode = "EXECUTED" if (execute or prune) else "DRY RUN — nothing was written"
        self.stdout.write(self.style.SUCCESS(f"\n{mode}: {totals}"))
        if not execute and not prune:
            self.stdout.write("Re-run with --execute --confirm=migrate to copy.")

    def _one(self, obj, name, source, target, execute, prune, totals, model, field_name):
        if prune:
            # Only ever prune what is verifiably present at the target.
            if not target.exists(name):
                self.stderr.write(f"  {name}: not at target — refusing to prune")
                totals["failed"] += 1
                return
            if execute:
                source.delete(name)
            totals["pruned"] += 1
            return

        if not source.exists(name):
            self.stderr.write(f"  {name}: missing at source")
            totals["failed"] += 1
            return

        with source.open(name, "rb") as fh:
            expected = _sha(fh)

        if target.exists(name):
            with target.open(name, "rb") as fh:
                if _sha(fh) == expected:
                    totals["skipped"] += 1      # already there and identical → resumable
                    return

        # A recording carries its own recorded digest; if the source no longer matches it,
        # copying would propagate a corrupted object.
        stored_sha = getattr(obj, "recording_sha256", "") if model.__name__ == "CallLog" else ""
        if stored_sha and stored_sha != expected:
            self.stderr.write(f"  {name}: source hash != recording_sha256 — skipping")
            totals["failed"] += 1
            return

        if not execute:
            self.stdout.write(f"  would copy {name}")
            totals["copied"] += 1
            return

        with source.open(name, "rb") as fh:
            target.save(name, ContentFile(fh.read()))
        with target.open(name, "rb") as fh:
            if _sha(fh) != expected:
                target.delete(name)     # never leave a half-written object behind
                raise RuntimeError("verification failed after copy")
        totals["copied"] += 1
        self.stdout.write(f"  copied {name}")
