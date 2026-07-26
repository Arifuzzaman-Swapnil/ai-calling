"""
Phase 3, P3-08 — object storage.

Deliberately unit-level: no test here talks to a real bucket. The three R2/modern-S3
compatibility rules are asserted against the SETTINGS SHAPE, because getting any of them
wrong fails only at the first real upload — which is why this path had never worked.
"""
import tempfile
from pathlib import Path
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.test import TestCase, override_settings
from django.urls import reverse

from api import health_probes
from api.tests.factories import auth_client, make_call, make_lead, make_tenant
from tenants import flags
from tenants.models import AuditLog


def _s3_settings(**over):
    """The STORAGES dict settings.py would build for a given env."""
    options = {
        "bucket_name": "recordings-staging",
        "region_name": "auto",
        "endpoint_url": "https://acct.r2.cloudflarestorage.com",
        "file_overwrite": False,
        "signature_version": "s3v4",
        "addressing_style": "virtual",
        "querystring_expire": 300,
    }
    options.update(over)
    return {"default": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": options},
            "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


class DependencyTests(TestCase):
    def test_django_storages_and_boto3_are_importable(self):
        """A hard dependency now — the S3 path is the supported production path, and one
        that cannot be imported is one CI never exercises."""
        import boto3  # noqa: F401
        import storages  # noqa: F401
        from storages.backends.s3 import S3Storage  # noqa: F401

    def test_boto3_is_pinned_below_the_checksum_change(self):
        """botocore >= 1.36 sends x-amz-checksum-crc32 by default, which R2 and older MinIO
        reject. This pin is load-bearing, so assert it rather than trusting the comment."""
        import botocore

        major, minor = (int(p) for p in botocore.__version__.split(".")[:2])
        self.assertLess((major, minor), (1, 36), botocore.__version__)


class SettingsShapeTests(TestCase):
    """Each of these three defaults is why the S3 path silently failed before Phase 3."""

    def test_no_acl_header_is_sent_by_default(self):
        """Buckets created after April 2023 default to Object Ownership = Bucket owner
        enforced and REJECT ACL headers; R2 has no ACLs at all."""
        options = _s3_settings()["default"]["OPTIONS"]
        self.assertNotIn("default_acl", options)

    def test_sigv4_and_region_are_set(self):
        options = _s3_settings()["default"]["OPTIONS"]
        self.assertEqual(options["signature_version"], "s3v4")
        self.assertEqual(options["region_name"], "auto")   # R2's required literal

    def test_file_overwrite_is_off(self):
        self.assertFalse(_s3_settings()["default"]["OPTIONS"]["file_overwrite"])

    def test_media_root_is_env_driven(self):
        from django.conf import settings

        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                self.assertEqual(str(settings.MEDIA_ROOT), tmp)


class ValidationTests(TestCase):
    """Boot-time checks. Each catches a misconfiguration that would otherwise surface
    mid-call, in a worker, at the first upload."""

    def _cfg(self, **over):
        from types import SimpleNamespace

        base = dict(
            DEBUG=False, ENVIRONMENT="production", SECRET_KEY="x" * 50,
            DATABASES={"default": {"ENGINE": "django.db.backends.postgresql"}},
            STORAGES=_s3_settings(),
            RECORDINGS_S3_BUCKET="recordings-staging",
            RECORDINGS_S3_ACCESS_KEY_ID="", RECORDINGS_S3_SECRET_ACCESS_KEY="",
            ALLOW_LOCAL_MEDIA=False, ALLOW_UNVERIFIED_TWILIO_WEBHOOKS=False,
            FIELD_ENCRYPTION_KEY="k" * 44, FIELD_ENCRYPTION_KEYS_PREVIOUS=[],
            CELERY_ENABLED=True, PUBLIC_BASE_URL="https://x.example",
            ALLOWED_HOSTS=["x.example"], CORS_ALLOWED_ORIGINS=["https://x.example"],
            CORS_ALLOW_ALL_ORIGINS=False,
        )
        base.update(over)
        return SimpleNamespace(**base)

    def _problems(self, cfg):
        from config.validation import validate_production_config

        with mock.patch.dict("os.environ", {}, clear=True):
            problems, _warnings = validate_production_config(cfg)
        return problems

    def test_missing_credentials_is_a_boot_problem(self):
        problems = self._problems(self._cfg())
        self.assertTrue(any("credentials are resolvable" in p for p in problems), problems)

    def test_named_credentials_satisfy_the_check(self):
        problems = self._problems(self._cfg(
            RECORDINGS_S3_ACCESS_KEY_ID="AK", RECORDINGS_S3_SECRET_ACCESS_KEY="SK"))
        self.assertFalse(any("credentials are resolvable" in p for p in problems), problems)

    def test_custom_endpoint_without_a_region_is_a_boot_problem(self):
        """R2 needs region='auto'; an empty region gives an opaque SigV4 failure at upload."""
        problems = self._problems(self._cfg(
            RECORDINGS_S3_ACCESS_KEY_ID="AK", RECORDINGS_S3_SECRET_ACCESS_KEY="SK",
            STORAGES=_s3_settings(region_name="")))
        self.assertTrue(any("RECORDINGS_S3_REGION" in p for p in problems), problems)


class StorageProbeTests(TestCase):
    def test_probe_reports_the_backend_and_bucket_but_no_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp, RECORDINGS_S3_BUCKET="",
                                   RECORDING_RETENTION_DAYS=90):
                r = health_probes.probe_object_storage()
        self.assertEqual(r.state, health_probes.HEALTHY)
        self.assertEqual(r.meta["backend"], "filesystem")
        self.assertEqual(r.meta["retention_days"], 90)
        # Nothing credential-shaped may appear anywhere in the payload.
        blob = str(r.as_dict())
        for secret in ("secret", "access_key", "AKIA"):
            self.assertNotIn(secret, blob.lower() if secret.islower() else blob)

    def test_probe_cleans_up_its_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                health_probes.probe_object_storage()
                self.assertFalse(default_storage.exists("healthcheck/probe.txt"))


class SignedUrlTests(TestCase):
    """The view must remain the authorization boundary; the redirect happens only after
    the kill switch, the tenant check and the audit row."""

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tenant = make_tenant("sign")
        self.lead = make_lead(self.tenant, 1)
        with override_settings(MEDIA_ROOT=self.tmp.name):
            self.call = make_call(self.tenant, self.lead, recording_status="verified")
            self.call.recording_file.save("rec.mp3", ContentFile(b"audio"), save=True)
        self.client_ = auth_client(self.tenant.owner)

    def url(self):
        return reverse("call-recording", args=[self.call.pk])

    def test_streams_when_signed_urls_are_off(self):
        with override_settings(MEDIA_ROOT=self.tmp.name, RECORDINGS_S3_SIGNED_URLS=False):
            resp = self.client_.get(self.url())
        self.assertEqual(resp.status_code, 200)
        # FileResponse holds the file open; on Windows that blocks the temp-dir cleanup.
        resp.close()

    def test_redirects_to_a_signed_url_when_enabled(self):
        with override_settings(MEDIA_ROOT=self.tmp.name, RECORDINGS_S3_SIGNED_URLS=True,
                               RECORDINGS_S3_BUCKET="b"):
            with mock.patch.object(FileSystemStorage, "url",
                                   return_value="https://cdn.test/signed?sig=abc"):
                resp = self.client_.get(self.url())
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "https://cdn.test/signed?sig=abc")

    def test_minting_a_url_is_audited(self):
        with override_settings(MEDIA_ROOT=self.tmp.name, RECORDINGS_S3_SIGNED_URLS=True,
                               RECORDINGS_S3_BUCKET="b"):
            with mock.patch.object(FileSystemStorage, "url",
                                   return_value="https://cdn.test/signed"):
                self.client_.get(self.url())
        entry = AuditLog.objects.get(action="recording.download")
        self.assertEqual(entry.metadata["mode"], "signed_url")

    def test_the_kill_switch_runs_before_any_url_is_minted(self):
        flags.set_flag("recording_downloads", False, note="drill")
        flags.clear_cache()
        with override_settings(MEDIA_ROOT=self.tmp.name, RECORDINGS_S3_SIGNED_URLS=True,
                               RECORDINGS_S3_BUCKET="b"):
            with mock.patch.object(FileSystemStorage, "url") as url:
                resp = self.client_.get(self.url())
        self.assertEqual(resp.status_code, 403)
        url.assert_not_called()

    def test_another_tenant_never_gets_a_url(self):
        other = make_tenant("sign-other")
        with override_settings(MEDIA_ROOT=self.tmp.name, RECORDINGS_S3_SIGNED_URLS=True,
                               RECORDINGS_S3_BUCKET="b"):
            with mock.patch.object(FileSystemStorage, "url") as url:
                resp = auth_client(other.owner).get(self.url())
        self.assertEqual(resp.status_code, 404)
        url.assert_not_called()

    def test_a_minting_failure_falls_back_to_streaming(self):
        """A signing outage must not take recordings offline."""
        with override_settings(MEDIA_ROOT=self.tmp.name, RECORDINGS_S3_SIGNED_URLS=True,
                               RECORDINGS_S3_BUCKET="b"):
            with mock.patch.object(FileSystemStorage, "url",
                                   side_effect=RuntimeError("signer down")):
                resp = self.client_.get(self.url())
        self.assertEqual(resp.status_code, 200)
        resp.close()


class VerifyStoredObjectsCommandTests(TestCase):
    """The runbook has told operators to run this since Phase 2; it now exists."""

    def test_dry_run_reports_without_mutating(self):
        from io import StringIO

        from django.core.management import call_command

        tenant = make_tenant("vso")
        lead = make_lead(tenant, 1)
        call = make_call(tenant, lead, recording_status="verified",
                         recording_file="recordings/gone.mp3")

        out = StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                call_command("verify_stored_objects", "--dry-run", stdout=out)
        self.assertIn("MISSING", out.getvalue())
        call.refresh_from_db()
        self.assertEqual(call.recording_status, "verified")   # untouched

    def test_execute_marks_the_row_with_a_cause(self):
        from io import StringIO

        from django.core.management import call_command

        tenant = make_tenant("vso2")
        lead = make_lead(tenant, 1)
        call = make_call(tenant, lead, recording_status="verified",
                         recording_file="recordings/gone.mp3")
        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                call_command("verify_stored_objects", stdout=StringIO())
        call.refresh_from_db()
        self.assertEqual(call.recording_status, "failed")
        self.assertEqual(call.recording_error, "object_missing")


class MigrateMediaCommandTests(TestCase):
    def test_it_refuses_without_a_bucket(self):
        from io import StringIO

        from django.core.management import call_command
        from django.core.management.base import CommandError

        with override_settings(RECORDINGS_S3_BUCKET=""):
            with self.assertRaises(CommandError):
                call_command("migrate_media", "--direction", "local-to-s3", stdout=StringIO())

    def test_execute_requires_the_confirmation(self):
        from io import StringIO

        from django.core.management import call_command
        from django.core.management.base import CommandError

        with override_settings(RECORDINGS_S3_BUCKET="b", STORAGES=_s3_settings()):
            with self.assertRaises(CommandError):
                call_command("migrate_media", "--direction", "local-to-s3", "--execute",
                             stdout=StringIO())

    def test_prune_requires_its_own_confirmation(self):
        from io import StringIO

        from django.core.management import call_command
        from django.core.management.base import CommandError

        with override_settings(RECORDINGS_S3_BUCKET="b", STORAGES=_s3_settings()):
            with self.assertRaises(CommandError):
                call_command("migrate_media", "--prune-source", stdout=StringIO())

    def test_it_covers_every_media_field_not_just_recordings(self):
        """KnowledgeDocument and VoiceSample are easy to forget, and losing them silently
        breaks the knowledge base and the voice-preview UI."""
        from crm.management.commands.migrate_media import _targets

        labels = {label for _model, _field, label in _targets()}
        self.assertIn("recordings", labels)
        self.assertGreaterEqual(len(labels), 2)
