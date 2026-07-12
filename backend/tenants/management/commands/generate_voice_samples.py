"""
Generate real-carrier voice preview samples for the Settings voice picker.

Places one short outbound call per curated voice (backend/tenants/voices.py), speaking a
fixed line via a plain `<Say>` (no ConversationRelay — this is a one-shot announcement, not
a conversation, see api.views.sample_twiml), records it, and stores the audio on a
VoiceSample row. The preview button in Settings then plays back the EXACT carrier audio a
real caller would hear for that voice — not an approximation from an unrelated TTS engine.

This is a one-time (or "whenever the curated voice list changes") manual step: it requires
briefly answering N short calls at --to, one per voice. Uses the platform's own Twilio/Telnyx
account (settings.TWILIO / settings.TELNYX) — a voice sample isn't tenant-specific.

    python manage.py generate_voice_samples --to +15551234567
    python manage.py generate_voice_samples --to +15551234567 --provider twilio
    python manage.py generate_voice_samples --to +15551234567 --provider telnyx --voice Telnyx.Natural.abbie
"""
import time

import requests
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError

from tenants.models import VoiceSample
from tenants.voices import TELNYX_VOICES, VOICES

SAMPLE_TEXT = (
    "Hi, this is your AI assistant. I can help answer questions and schedule an "
    "appointment. What can I help you with today?"
)
POLL_INTERVAL_S = 3
POLL_TIMEOUT_S = 60


class Command(BaseCommand):
    help = "Place one short real call per curated voice, record it, and store it as a VoiceSample."

    def add_arguments(self, parser):
        parser.add_argument("--to", required=True, help="Phone number to call, e.g. +15551234567")
        parser.add_argument("--provider", choices=["twilio", "telnyx", "both"], default="both")
        parser.add_argument("--voice", help="Only generate this one voice id (skips the rest)")

    def handle(self, *args, **opts):
        to = opts["to"]
        provider_filter = opts["provider"]
        voice_filter = opts.get("voice")

        jobs = []
        if provider_filter in ("twilio", "both"):
            jobs += [("twilio", v) for v in VOICES]
        if provider_filter in ("telnyx", "both"):
            jobs += [("telnyx", v) for v in TELNYX_VOICES]
        if voice_filter:
            jobs = [(p, v) for p, v in jobs if v["id"] == voice_filter]
        if not jobs:
            raise CommandError("No matching voices to generate.")

        self.stdout.write(f"Generating {len(jobs)} voice sample(s) — {to} will ring briefly for each.")
        ok, failed = 0, 0
        for provider, voice in jobs:
            self.stdout.write(f"\n[{provider}] {voice['id']} ({voice['label']}) …")
            try:
                if provider == "twilio":
                    audio = self._twilio_sample(to, voice["id"])
                else:
                    audio = self._telnyx_sample(to, voice["id"])
                if audio is None:
                    self.stdout.write(self.style.WARNING("  no recording appeared before timeout — skipped"))
                    failed += 1
                    continue
                VoiceSample.objects.update_or_create(
                    provider=provider, voice_id=voice["id"],
                    defaults={"sample_text": SAMPLE_TEXT,
                             "audio_file": ContentFile(audio, name=f"{provider}_{voice['id']}.mp3")},
                )
                self.stdout.write(self.style.SUCCESS("  saved"))
                ok += 1
            except Exception as exc:
                self.stdout.write(self.style.ERROR(f"  failed: {exc}"))
                failed += 1

        self.stdout.write(f"\nDone — {ok} saved, {failed} failed/skipped.")

    # ── Twilio ──

    def _twilio_sample(self, to: str, voice_id: str) -> bytes | None:
        from twilio.rest import Client

        cfg = settings.TWILIO
        if not (cfg.get("ACCOUNT_SID") and cfg.get("AUTH_TOKEN") and cfg.get("FROM_NUMBER")):
            raise CommandError("TWILIO_ACCOUNT_SID/AUTH_TOKEN/FROM_NUMBER not configured")
        client = Client(cfg["ACCOUNT_SID"], cfg["AUTH_TOKEN"])
        call = client.calls.create(
            to=to, from_=cfg["FROM_NUMBER"], url=self._twiml_url(voice_id), record=True,
        )
        deadline = time.time() + POLL_TIMEOUT_S
        while time.time() < deadline:
            time.sleep(POLL_INTERVAL_S)
            recs = client.recordings.list(call_sid=call.sid, limit=1)
            if recs and recs[0].status == "completed":
                media_url = f"https://api.twilio.com{recs[0].uri.replace('.json', '.mp3')}"
                resp = requests.get(media_url, auth=(cfg["ACCOUNT_SID"], cfg["AUTH_TOKEN"]), timeout=30)
                resp.raise_for_status()
                return resp.content
        return None

    # ── Telnyx ──

    def _telnyx_sample(self, to: str, voice_id: str) -> bytes | None:
        cfg = settings.TELNYX
        if not (cfg.get("API_KEY") and cfg.get("FROM_NUMBER") and cfg.get("TEXML_APP_ID")):
            raise CommandError("TELNYX_API_KEY/FROM_NUMBER/TEXML_APP_ID not configured")
        if not cfg.get("ACCOUNT_SID"):
            raise CommandError(
                "TELNYX_ACCOUNT_SID not configured — this is your Telnyx ACCOUNT sid, not the "
                "TeXML app/connection id. Find it in the AccountSid field of any TeXML fetch "
                "request, or in the Telnyx portal."
            )
        headers = {"Authorization": f"Bearer {cfg['API_KEY']}", "Content-Type": "application/json"}
        resp = requests.post(
            f"https://api.telnyx.com/v2/texml/calls/{cfg['TEXML_APP_ID']}",
            headers=headers,
            json={"From": cfg["FROM_NUMBER"], "To": to, "Url": self._twiml_url(voice_id)},
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json() or {}
        payload = body.get("data", body)
        call_sid = payload.get("call_sid") or payload.get("call_control_id") or payload.get("sid") or ""
        if not call_sid:
            raise CommandError(f"Telnyx call creation response missing call id: {body}")

        recordings_url = (
            f"https://api.telnyx.com/v2/texml/Accounts/{cfg['ACCOUNT_SID']}/Calls/{call_sid}/Recordings.json"
        )
        # Recording is started by sample_twiml itself (voice/relay_server.py /
        # api/views.py), synchronously, the moment it receives Telnyx's TeXML fetch — that's
        # the one reliable signal the call is genuinely answered (Telnyx only fetches TeXML for
        # an in-progress call). Trying to also start it from here would race that same window
        # from a separate process with no way to know the real answer time — just poll for the
        # result once ready.
        deadline = time.time() + POLL_TIMEOUT_S
        last_poll = ""
        while time.time() < deadline:
            time.sleep(POLL_INTERVAL_S)
            r = requests.get(recordings_url, headers=headers, timeout=15)
            if r.status_code != 200:
                last_poll = f"{r.status_code}: {r.text[:300]}"
                continue
            items = (r.json() or {}).get("recordings") or (r.json() or {}).get("data") or []
            if items:
                media_url = items[0].get("recording_urls", {}).get("mp3") or items[0].get("media_url", "")
                if media_url:
                    # This is a pre-signed S3 URL (self-authenticating via its query string) —
                    # sending our Telnyx Bearer header alongside it makes S3 reject the request
                    # with 400 (conflicting auth), so no headers here.
                    dl = requests.get(media_url, timeout=30)
                    dl.raise_for_status()
                    return dl.content
            last_poll = f"200 but no recordings yet: {r.text[:200]}"
        if last_poll:
            self.stdout.write(self.style.WARNING(f"  last poll response: {last_poll}"))
        return None

    def _twiml_url(self, voice_id: str) -> str:
        from urllib.parse import quote

        # Prefer the relay's public base (VOICE_PUBLIC_BASE) over the Django API's
        # (PUBLIC_BASE_URL) — in a typical single-tunnel dev setup only the relay is
        # actually exposed. See voice/relay_server.py's sample_twiml (same endpoint,
        # mirrored on the Django side at api.views.sample_twiml for a two-tunnel setup).
        relay_base = (settings.VOICE.get("PUBLIC_BASE") or "").rstrip("/")
        if relay_base:
            url = f"{relay_base}/voice/sample-twiml"
        else:
            url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/voice/sample-twiml"
        return f"{url}?voice={quote(voice_id)}&text={quote(SAMPLE_TEXT)}"
