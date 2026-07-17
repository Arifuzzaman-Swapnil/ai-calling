# ম্যানুয়াল টেস্ট গাইড — Phase 0 থেকে Phase 6

এই গাইড দিয়ে আপনি নিজে হাতে one-by-one verify করতে পারবেন যে সব phase-এর কাজ ঠিক আছে কিনা।
প্রতিটা টেস্ট কেসে আছে: **টেস্ট স্টেপ → টেস্ট ডেটা → প্রত্যাশিত আউটপুট**।

প্রতিটা টেস্টের গায়ে একটা tier লেখা আছে:
- **[A] Automated** — এক কমান্ডে চলে, নিজে কিছু করা লাগে না
- **[B] Manual-local** — browser / curl / Django shell দিয়ে লোকালি করা যায়
- **[C] Live-call** — আসল ফোন কল / carrier লাগবে (একদম শেষের সেকশনে)

---

## সেটআপ (সব টেস্টের আগে একবার)

```powershell
cd "C:\Users\Swapnil\Desktop\New folder\ai-calling\backend"
.\venv\Scripts\activate
python manage.py migrate
python manage.py runserver          # টার্মিনাল ১ — Django API (port 8000)
```

```powershell
cd "C:\Users\Swapnil\Desktop\New folder\ai-calling\frontend"
npm run dev                          # টার্মিনাল ২ — Dashboard UI (port 5173)
```

`.env`-এ `OPENAI_API_KEY` থাকতে হবে (sandbox chat টেস্টগুলোর জন্য)। Twilio/Telnyx ছাড়াই ৯০% টেস্ট চলবে।

**টেস্ট অ্যাকাউন্ট বানান (একবার):**

```bash
curl -X POST http://localhost:8000/api/auth/signup -H "Content-Type: application/json" ^
  -d "{\"email\": \"qa@test.com\", \"password\": \"testpass123\", \"business_name\": \"QA Test Business\"}"
```

প্রত্যাশিত: `201` + `access` টোকেন + `tenant.slug` (যেমন `qa-test-business`)। এই দুটো নোট করে রাখুন।
পরের কমান্ডগুলোতে `<TOKEN>` = access টোকেন, `<SLUG>` = tenant slug।

**টেস্ট লিড বানান:**

```bash
curl -X POST http://localhost:8000/api/leads/intake -H "Content-Type: application/json" ^
  -d "{\"tenant\": \"<SLUG>\", \"first_name\": \"Rahim\", \"last_name\": \"Khan\", \"phone\": \"+12025550101\", \"email\": \"rahim@test.com\", \"voice_consent\": true, \"sms_consent\": true}"
```

প্রত্যাশিত: `201` + lead অবজেক্ট (id নোট করুন = `<LEAD_ID>`)।

**Django shell খুলতে:** `python manage.py shell` (নিচে যেখানে "shell-এ" বলা আছে)।

---

## Phase 0 — Foundation (recording, direction, scheduling, voice picker, lead delete)

### 0.1 [A] পুরো automated suite
- **স্টেপ:** `python manage.py test api crm tenants`
- **প্রত্যাশিত:** `Ran 171 tests ... OK` — একটাও fail নাই।
- এটা পাস মানে সব phase-এর core logic মেশিন-ভেরিফাইড। নিচের ম্যানুয়াল টেস্টগুলো চোখে দেখার জন্য।

### 0.2 [B] Recording player + seek (UI)
- **স্টেপ ১:** shell-এ একটা fake recording বসান:
```python
from crm.models import CallLog, Lead
from django.core.files.base import ContentFile
lead = Lead.objects.get(phone="+12025550101")
c = CallLog.objects.create(tenant=lead.tenant, lead=lead, call_type="qualify", status="ended",
                           transcript="user: hello\nassistant: hi there")
c.recording_file.save(f"{c.pk}.mp3", ContentFile(b"ID3" + b"\x00"*2000), save=False)
c.recording_status = "ready"; c.save()
print("calllog id:", c.id)
```
- **স্টেপ ২:** ব্রাউজারে `http://localhost:5173` → login → Leads → Rahim Khan → কল হিস্ট্রিতে recording player দেখুন।
- **প্রত্যাশিত:** player দেখা যাবে, play বাটন আছে (আওয়াজ আসবে না — bytes fake, সেটাই স্বাভাবিক)।

### 0.3 [B] Direction chip (inbound/outbound)
- **স্টেপ:** shell-এ: `CallLog.objects.filter(id=<উপরের id>).update(direction="inbound")` → LeadDetail পেজ refresh।
- **প্রত্যাশিত:** কল রো-তে **Inbound** চিপ/ব্যাজ দেখা যাবে।

### 0.4 [B] Business-timezone availability
- **স্টেপ:**
```bash
curl "http://localhost:8000/api/availability?days=7" -H "Authorization: Bearer <TOKEN>"
```
- **প্রত্যাশিত:** `timezone: "America/New_York"` + slots লিস্ট; প্রতিটা slot Eastern working hours-এর ভিতরে (10:00–18:00), শুধু weekday, আজ/কালকের কোনো slot নাই (minimum 2 দিন lead time)।

### 0.5 [B] Voice sample picker
- **স্টেপ:** Dashboard → Settings → Voice সেকশন।
- **প্রত্যাশিত:** provider-ভিত্তিক voice লিস্ট + প্রতিটার পাশে preview/play বাটন (Telnyx credentials না থাকলে sample generate হবে না — লিস্ট দেখা যাওয়াটাই যথেষ্ট)।

---

## Phase 1 — Tenant isolation, live-call state, job queue

### 1.1 [B] Cross-tenant isolation (সবচেয়ে গুরুত্বপূর্ণ সিকিউরিটি টেস্ট)
- **স্টেপ ১:** দ্বিতীয় অ্যাকাউন্ট বানান:
```bash
curl -X POST http://localhost:8000/api/auth/signup -H "Content-Type: application/json" ^
  -d "{\"email\": \"attacker@test.com\", \"password\": \"testpass123\", \"business_name\": \"Other Company\"}"
```
- **স্টেপ ২:** attacker-এর টোকেন দিয়ে Rahim-এর lead দেখার চেষ্টা:
```bash
curl http://localhost:8000/api/leads/<LEAD_ID> -H "Authorization: Bearer <ATTACKER_TOKEN>"
```
- **প্রত্যাশিত:** `404` — অন্য tenant-এর lead-এর অস্তিত্বও জানা যাবে না। নিজের টোকেন দিয়ে একই কল করলে `200`।

### 1.2 [B] Malformed tool arguments → structured error
- **স্টেপ:** shell-এ:
```python
from voice.state import Session
from voice.tools import run_tool
from tenants.models import Tenant
t = Tenant.objects.get(slug="<SLUG>")
s = Session(call_sid="qa1", tenant_id=t.id, phone="+12025550101")
print(run_tool(s, "check_availability", {"date": {"nested": "garbage"}}, tool_call_id="x1"))
```
- **প্রত্যাশিত:** JSON স্ট্রিং: `{"status": "invalid_request", "code": "malformed_arguments", ...}` — কোনো exception/crash না।

### 1.3 [B] লাইভ কল scheduler sweep থেকে বাঁচে
- **স্টেপ:** shell-এ:
```python
from django.utils import timezone as tz
from voice import state
from crm.models import CallLog, Lead
from crm.services.scheduler import _sweep_stale_calls
lead = Lead.objects.get(phone="+12025550101")
c = CallLog.objects.create(tenant=lead.tenant, lead=lead, call_type="qualify", status="ongoing", provider="twilio")
s = state.Session(call_sid="live1", lead_id=lead.id, tenant_id=lead.tenant_id, provider="twilio")
state.save(s)                      # active session + fresh heartbeat
_sweep_stale_calls(tz.now())
c.refresh_from_db(); print(c.status)
```
- **প্রত্যাশিত:** `ongoing` — sweep কলটাকে no-answer মার্ক করে নাই।

### 1.4 [B] Worker health check
- **স্টেপ:** `curl http://localhost:8000/api/health/workers`
- **প্রত্যাশিত:** JSON-এ celery/status ফিল্ড (dev-এ eager mode → সেটাই রিপোর্ট হবে, `200`)।

### 1.5 [B] Production boot guard
- **স্টেপ:** নতুন টার্মিনালে: `set DJANGO_DEBUG=False` তারপর `python manage.py check`
- **প্রত্যাশিত:** `ImproperlyConfigured` error (insecure key / Celery disabled) — production মোডে অনিরাপদ কনফিগে boot **হবে না**। (`set DJANGO_DEBUG=` দিয়ে আবার আগের অবস্থায় ফিরুন।)

---

## Phase 2 — Scheduling accuracy (Test Agent sandbox দিয়ে)

Dashboard-এর **Test Agent** পেজ খুলুন — `http://localhost:5173/test-agent` (আসল AI brain +
আসল tools চলে, ফোন লাগে না)। Start-এ নাম দিন `Karim`, phone `+12025550202`।

### 2.1 [B] Dhaka caller — dual timezone
- **স্টেপ:** chat-এ লিখুন: `I am in Dhaka, Bangladesh. Can we meet at 9 PM my time?`
- **প্রত্যাশিত:** এজেন্ট **Eastern Time-এ কনভার্ট করে** বলবে (যেমন "9 PM your time is 11 AM Eastern Time")। শুধু "9 PM" ধরে বুক করার চেষ্টা করবে না, আর "EST" এর মতো raw offset বলবে না — বলবে "Eastern Time"।

### 2.2 [B] "Not Monday" — exclude তারপর restore
- **স্টেপ ১:** `I want to book a consultation but never on Mondays.` → তারপর `What times do you have?`
- **প্রত্যাশিত ১:** অফার করা কোনো সময় সোমবার হবে না।
- **স্টেপ ২:** `Actually Monday works fine now.`
- **প্রত্যাশিত ২:** এজেন্ট acknowledge করবে, এরপরের অফারে সোমবার আবার আসতে পারবে।

### 2.3 [B] Hold → read-back → confirm → book (সবচেয়ে গুরুত্বপূর্ণ ফ্লো)
- **স্টেপ:** একটা দিন-সময় বলুন (যেমন `next Wednesday at 2 PM`) → এজেন্ট availability চেক করবে → hold করবে → **পুরো তারিখ-সময় পড়ে শোনাবে** → আপনি `yes` বলার **আগে** shell-এ চেক করুন:
```python
from crm.models import Appointment, SlotHold
print("appointments:", Appointment.objects.filter(lead__phone="+12025550202").count())
print("active holds:", SlotHold.objects.filter(status="active").count())
```
- **প্রত্যাশিত (yes বলার আগে):** appointments `0`, active holds `1` — hold হয়েছে, বুক হয় নাই।
- **স্টেপ ২:** chat-এ `yes, confirmed` বলুন → আবার shell চেক।
- **প্রত্যাশিত ২:** appointments `1`, hold status `finalized`। explicit yes ছাড়া বুকিং অসম্ভব।

### 2.4 [B] দুইজন কলার, এক slot — একজনই জিতবে
- **স্টেপ:** shell-এ:
```python
from crm.services import booking, scheduling
from crm.services.scheduling import EventType
from crm.models import Lead
from django.utils import timezone as tz
from datetime import timedelta
t = Lead.objects.get(phone="+12025550101").tenant
a = Lead.objects.get(phone="+12025550101")
b = Lead.objects.create(tenant=t, phone="+12025550303", voice_consent=True)
slot = scheduling.get_slots(EventType.GENERAL, "America/New_York", tz.now(), tz.now()+timedelta(days=10), limit=1, tenant=t)[0]
h1 = booking.hold_appointment_slot(lead=a, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
h2 = booking.hold_appointment_slot(lead=b, start=slot, event_type=EventType.GENERAL, tz="America/New_York")
booking.finalize_appointment(h1, is_test=False); print("first: booked")
booking.finalize_appointment(h2, is_test=False)   # এটা fail করবে
```
- **প্রত্যাশিত:** first booked; দ্বিতীয়টায় `BookingError: slot already booked` — ডাবল বুকিং অসম্ভব।

### 2.5 [B] Per-tenant scheduling policy
- **স্টেপ:** shell-এ শুক্রবার বন্ধ করুন:
```python
from tenants.models import TenantConfig, Tenant
cfg, _ = TenantConfig.objects.get_or_create(tenant=Tenant.objects.get(slug="<SLUG>"))
cfg.workdays = [0,1,2,3]; cfg.save()    # Mon-Thu only
```
তারপর আবার `curl .../api/availability?days=10`।
- **প্রত্যাশিত:** কোনো Friday slot নাই। (`cfg.workdays = None; cfg.save()` দিয়ে reset করুন।)

### 2.6 [B] ভুয়া তারিখ reject
- **স্টেপ:** shell-এ: `from crm.services.datetime_resolver import validate_date_string; print(validate_date_string("2020-01-01"))` এবং `print(validate_date_string("banana"))`
- **প্রত্যাশিত:** দুটোই `(False, "<কারণ>")` — অতীত/আজেবাজে তারিখ বুকিং পর্যন্ত পৌঁছাতেই পারে না।

---

## Phase 3 — Operational tools (sandbox + shell)

### 3.1 [B] mark_dnc — "আর কল দিও না"
- **স্টেপ:** Test Agent-এ নতুন সেশন (নাম `Salma`, phone `+12025550404`) → লিখুন: `Stop calling me. Remove my number from your list.`
- **প্রত্যাশিত (chat):** এজেন্ট ভদ্রভাবে acknowledge করবে, sales pitch **বন্ধ** করবে।
- **প্রত্যাশিত (shell):**
```python
l = Lead.objects.get(phone="+12025550404")
print(l.is_dnc, l.voice_consent, l.sms_consent)   # True False False
print(l.consents.filter(action="revoked").count()) # 3 (voice+sms+email audit রো)
```

### 3.2 [B] Transfer number না থাকলে মিথ্যা বলবে না
- **স্টেপ:** shell-এ আগে নিশ্চিত করুন transfer number খালি (`cfg.transfer_number = ""; cfg.save()`), `.env`-এ `TRANSFER_NUMBER_DEFAULT` খালি রাখুন → sandbox-এ: `I want to talk to a real human right now.`
- **প্রত্যাশিত:** এজেন্ট **"transferring you now" বলবে না** — বলবে কেউ available নাই, callback বা appointment অফার করবে।

### 3.3 [B] schedule_callback
- **স্টেপ:** sandbox-এ: `Call me back next Tuesday at 3 PM.` → shell:
```python
l = Lead.objects.get(phone="+12025550202")   # আপনার sandbox লিডের ফোন
print(l.status, l.callback_datetime)
```
- **প্রত্যাশিত:** status `callback`, callback_datetime সেট (Eastern-এ interpreted)।

### 3.4 [B] cancel_appointment slot খালি করে
- **স্টেপ:** 2.3-এ বুক করা লিডের sandbox-এ: `I need to cancel my appointment.` → confirm করুন।
- **প্রত্যাশিত (shell):** `Appointment.objects.filter(lead__phone="+12025550202").first().status` → `cancelled`; সেই slot-এ `scheduling.is_free(...)` → `True`।

### 3.5 [B] create_human_followup → Task
- **স্টেপ:** sandbox-এ: `I have a complaint about your service and I want a manager to contact me about pricing.` → shell: `from crm.models import Task; print(Task.objects.latest("id").title, "|", Task.objects.latest("id").notes[:120])`
- **প্রত্যাশিত:** নতুন Task, title-এ লিডের নাম/ফোন, notes-এ complaint-এর সারমর্ম — মানুষকে আর গল্প রিপিট করা লাগবে না।

### 3.6 [B] Duplicate tool call → এক সাইড-এফেক্ট
- **স্টেপ:** shell-এ:
```python
from voice.state import Session
from voice.tools import run_tool
from crm.models import Lead, Consent
l = Lead.objects.create(tenant=Lead.objects.get(phone="+12025550101").tenant, phone="+12025550505", voice_consent=True)
s = Session(call_sid="dup1", lead_id=l.id, tenant_id=l.tenant_id, phone=l.phone)
run_tool(s, "mark_dnc", {"reason": "test"}, tool_call_id="SAME-ID")
run_tool(s, "mark_dnc", {"reason": "test"}, tool_call_id="SAME-ID")   # duplicate!
print(Consent.objects.filter(lead=l).count())
```
- **প্রত্যাশিত:** `3` (৬ না!) — একই tool_call_id দ্বিতীয়বার এলে cached result replay হয়, কাজ দুইবার হয় না।

### 3.7 [B] /voice/action TwiML (transfer/hangup মেকানিজম)
- **স্টেপ:** টার্মিনাল ৩-এ relay চালান: `uvicorn voice.relay_server:app --port 8001` → তারপর:
```bash
curl "http://localhost:8001/voice/action?HandoffData={\"reason\":\"transfer\",\"to\":\"+12025551234\"}"
curl "http://localhost:8001/voice/action?HandoffData={\"reason\":\"hangup\"}"
curl "http://localhost:8001/voice/action?HandoffData=garbage"
```
- **প্রত্যাশিত:** ১ম → `<Dial>+12025551234</Dial>`; ২য় → `<Hangup/>`; ৩য় (garbage) → `<Hangup/>` (নিরাপদ ডিফল্ট)।

---

## Phase 4 — Archive/purge, recording hardening, SMS routing

### 4.1 [B] Delete = Archive (history বাঁচে)
- **স্টেপ:** UI-তে Leads → Rahim Khan → **Archive** বাটন → confirm।
- **প্রত্যাশিত:** লিস্ট থেকে গায়েব; কিন্তু shell-এ `Lead.objects.get(phone="+12025550101").is_archived` → `True`, আর তার CallLog/Consent সব রয়ে গেছে। `curl ".../api/leads?archived=1"` → লিডটা দেখাবে।

### 4.2 [B] Restore
- **স্টেপ:** archived লিডের detail পেজে **Restore** বাটন।
- **প্রত্যাশিত:** লিড আবার active লিস্টে; `is_archived` → `False`।

### 4.3 [B] Purge — typed confirmation + suppression + re-import টেস্ট
- **স্টেপ ১ (ভুল confirm):**
```bash
curl -X POST http://localhost:8000/api/leads/<LEAD_ID>/purge -H "Authorization: Bearer <TOKEN>" -H "Content-Type: application/json" -d "{\"confirm\": \"wrong\"}"
```
- **প্রত্যাশিত ১:** `400` `confirmation_required` — ভুল কনফার্মে ডিলিট হয় না।
- **স্টেপ ২:** আগে লিডকে DNC করুন (UI-র Mark DNC বাটন), তারপর সঠিক confirm (`"confirm": "+12025550101"`)।
- **প্রত্যাশিত ২:** `204`; shell-এ `SuppressedNumber.objects.count()` ≥ 1।
- **স্টেপ ৩:** একই নাম্বার আবার intake দিয়ে import করুন (সেটআপ সেকশনের intake কমান্ড, `voice_consent: true` সহ)।
- **প্রত্যাশিত ৩:** নতুন লিড তৈরি হবে কিন্তু `is_dnc=True`, সব consent `False`, `call: {"started": false, "reason": "number is on the suppression list"}` — **purge করা DNC নাম্বারে আর কোনোদিন কল যাবে না।**

### 4.4 [B] Duplicate recording webhook → এক ফাইল
- **স্টেপ:** shell-এ:
```python
from unittest.mock import patch, MagicMock
from voice.recording import store_recording
from crm.models import CallLog, Lead
l = Lead.objects.filter(is_archived=False).first()
c = CallLog.objects.create(tenant=l.tenant, lead=l, call_type="qualify", status="ended")
r = MagicMock(content=b"audio-bytes", headers={"Content-Type": "audio/mpeg"})
with patch("voice.recording.requests.get", return_value=r): store_recording(c, "https://x/1.mp3")
c.refresh_from_db(); name1 = c.recording_file.name
with patch("voice.recording.requests.get", side_effect=AssertionError("re-download!")): print(store_recording(c, "https://x/1.mp3"))
c.refresh_from_db(); print(name1 == c.recording_file.name, "| sha256:", c.recording_sha256[:16])
```
- **প্রত্যাশিত:** দ্বিতীয় কলে download-ই হয় না (`True` প্রিন্ট), ফাইল একটাই, checksum রেকর্ডেড।

### 4.5 [B] Recording seek (HTTP Range)
- **স্টেপ:** `curl -H "Authorization: Bearer <TOKEN>" -H "Range: bytes=0-3" -i http://localhost:8000/api/calls/<CALLLOG_ID>/recording`
- **প্রত্যাশিত:** `206 Partial Content` + `Content-Range: bytes 0-3/...` — লম্বা রেকর্ডিং এ seek করা যায়।

### 4.6 [B] Disposition-ভিত্তিক SMS routing
- **স্টেপ:** shell-এ DNC কেস:
```python
from crm.models import Message, Lead
before = Message.objects.count()
# 3.1-এর Salma (DNC) — তার শেষ কলের পরে recap SMS গেছে কিনা:
print(Message.objects.filter(lead__phone="+12025550404", kind="post_call").count())
```
- **প্রত্যাশিত:** `0` — DNC/wrong-number কে sales recap **যায় না**। (Booked লিডের বেলায় `post_call` kind-এর Message রো থাকবে — 2.3-এর লিড দিয়ে চেক করুন; Twilio কনফিগ না থাকলে status `failed` হবে, রো তৈরি হওয়াটাই প্রমাণ।)

### 4.7 [B] SMS delivery webhook (Twilio)
- **স্টেপ:** shell-এ একটা Message-এ `provider_sid="SMtest1"` সেট করুন, তারপর:
```bash
curl -X POST http://localhost:8000/api/webhooks/sms-status/twilio -d "MessageSid=SMtest1&MessageStatus=delivered"
```
- **প্রত্যাশিত:** `200`; সেই Message-এর status → `delivered` (dev-এ signature check open থাকে)।

---

## Phase 5 — Trace, call-quality, privacy

### 5.1 [B] Decision trace
- **স্টেপ:** Test Agent-এ ছোট একটা কথোপকথন করে End করুন... **নোট:** sandbox সেশন post-call save করে না, তাই trace দেখতে shell দিয়ে:
```python
from voice.state import Session
from voice import agent
from voice.postcall import save_call
from crm.models import CallLog, Lead
l = Lead.objects.filter(is_archived=False, is_dnc=False).first()
s = Session(call_sid="trace1", lead_id=l.id, tenant_id=l.tenant_id, phone=l.phone, provider="twilio")
s.transcript = [("user", "hello"), ("assistant", "hi")]
s.tool_events.append({"tool": "check_availability", "status": "success", "code": "slot_available", "latency_ms": 12, "ts": 1.0})
s.llm_meta.update({"model": "gpt-4o-mini", "prompt_version": "abc123", "turns": 2})
save_call(s)
c = CallLog.objects.filter(lead=l).latest("id")
print(c.prompt_version, "|", c.trace["tool_events"], "|", c.trace["llm"])
```
- **প্রত্যাশিত:** `prompt_version` + tool events + LLM metadata সব CallLog.trace-এ সেভড — support এখন লগ না ঘেঁটেই কল ডায়াগনোস করতে পারবে।

### 5.2 [B] Call-quality score (CallAnalysis)
- **স্টেপ:** উপরের CallLog দিয়ে: `from crm.services.call_evaluator import analyze_call; a = analyze_call(c.id); print(a.score, a.flags, a.rules)`
- **প্রত্যাশিত:** 0–100 score + প্রতিটা rule-এর passed/evidence — fail করা rule **কারণসহ** ব্যাখ্যা করে।

### 5.3 [B] Inbound caller = অটো মার্কেটিং consent না (বাগ ফিক্স)
- **স্টেপ:** shell-এ:
```python
from voice.state import Session
from voice.tools import get_lead
from crm.utils.consent import can_call
s = Session(call_sid="in1", tenant_id=l.tenant_id, phone="+12025550606", direction="inbound", is_test=False)
new = get_lead(s); print(new.voice_consent, can_call(new))
```
- **প্রত্যাশিত:** `False (False, 'no voice consent on record')` — শুধু কল করেছে বলে outbound মার্কেটিং কনসেন্ট পায় না।

### 5.4 [B] লগে ফোন নাম্বার মাস্ক
- **স্টেপ:** runserver-এর টার্মিনালে যেকোনো SMS/dial লগ লাইন দেখুন (4.7-এর webhook কলের পর)।
- **প্রত্যাশিত:** পুরো নাম্বারের বদলে `+12*********01`-এর মতো মাস্কড দেখাবে।

### 5.5 [B] Recording disclosure greeting-এর আগে
- **স্টেপ:** shell-এ:
```python
cfg.recording_disclosure = "This call may be recorded for quality purposes"; cfg.save()
from voice.tenancy import greeting
print(greeting(cfg.tenant, None))
```
- **প্রত্যাশিত:** greeting শুরুই হবে disclosure দিয়ে। (খালি করে দিলে আবার সরাসরি "Hi..." দিয়ে শুরু।)

### 5.6 [A] CI
- **স্টেপ:** GitHub-এ repo → Actions ট্যাব → `swapnil/v1.2`-এর সর্বশেষ push-এর run দেখুন।
- **প্রত্যাশিত:** **CI** workflow-এ backend + frontend দুটো job-ই সবুজ।

---

## Phase 6 — Telnyx delivery, nudge cap, search router

### 6.1 [B] Telnyx SMS delivery webhook
- **স্টেপ:** shell-এ কোনো Message-এ `provider_sid="tlx-qa-1"` সেট করে:
```bash
curl -X POST http://localhost:8000/api/webhooks/sms-status/telnyx -H "Content-Type: application/json" ^
  -d "{\"data\": {\"event_type\": \"message.finalized\", \"payload\": {\"id\": \"tlx-qa-1\", \"status\": \"delivered\"}}}"
```
- **প্রত্যাশিত:** `200`; Message status → `delivered` — Twilio আর Telnyx দুটোই এক helper দিয়ে আপডেট হয়।

### 6.2 [B] Nudge cap — দ্বিতীয়বার জোরাজুরি নাই
- **স্টেপ:** Test Agent-এ booking অফার এলে: ১ম বার `Hmm, I'm not sure, let me think about it.` → এজেন্ট একটা soft nudge দেবে → ২য় বার আবার `I still need to think about it.`
- **প্রত্যাশিত:** দ্বিতীয় hesitation-এর পর এজেন্ট **আর কোনো সময় প্রস্তাব করবে না** — callback/follow-up অফার করে সসম্মানে ছেড়ে দেবে।

### 6.3 [B] বাইরের প্রশ্নে সৎ উত্তর (hallucination না)
- **স্টেপ:** Test Agent-এ: `What are today's mortgage interest rates?`
- **প্রত্যাশিত:** এজেন্ট **কোনো বানানো রেট বলবে না** — বলবে live তথ্যে access নাই, Jahid-এর টিম follow-up করবে (search provider এখনো wired হয়নি, এটাই সঠিক আচরণ)।

---

## Tier C — শুধু আসল কলে প্রমাণ হয় (optional)

Twilio/Telnyx credentials + `uvicorn ... --port 8001` + `ngrok http 8001` + `.env`-এ `VOICE_PUBLIC_BASE` সেট করে (বিস্তারিত RUNBOOK.md):

| টেস্ট | কী দেখবেন |
|---|---|
| C.1 আসল কলে `end_call` | এজেন্ট goodbye বলার **পরে** লাইন কাটে (গলার মাঝখানে না) |
| C.2 আসল কলে `transfer_call` (নাম্বার কনফিগ করে) | goodbye-র পর সত্যিকারের Dial হয়ে মানুষের নাম্বারে কল যায় — **Telnyx-এ এটা এখনো unverified (flagged)** |
| C.3 আসল কথার মাঝে interrupt | এজেন্ট থেমে যায়, পরের উত্তরে শুধু আপনার শোনা অংশটুকুই তার "মনে" থাকে |
| C.4 আসল SMS delivery receipt | Message status `sent` → `delivered` অটো আপডেট |
| C.5 আসল রেকর্ডিং | কল শেষে recording ফাইল + player-এ শোনা যায় + checksum |

---

## সব শেষে এক নজরে

| যাচাই | কমান্ড | প্রত্যাশিত |
|---|---|---|
| সব automated টেস্ট | `python manage.py test api crm tenants` | `Ran 171 tests ... OK` |
| শুধু ১২টা demo scenario | `python manage.py test api.tests.test_regression_scenarios` | 10 tests, OK |
| Django config | `python manage.py check` | no issues |
| Migration drift | `python manage.py makemigrations --check --dry-run` | No changes detected |
| Frontend | `cd frontend && npm run build` | built, no errors |

এই পাঁচটা সবুজ + উপরের ম্যানুয়াল টেস্টগুলো মিললে Phase 0–6-এর পুরো কাজ verified। কোনো টেস্টে অন্যরকম ফল পেলে সেই নাম্বারটা জানালেই হবে।
