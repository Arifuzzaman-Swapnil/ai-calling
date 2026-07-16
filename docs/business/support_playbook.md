# AICalling - Tier 1 Support Playbook & Escalations

This playbook defines standard operating procedures for resolving the most common customer issues without requiring developer intervention.

## 1. Issue: AI is Hallucinating or Giving Wrong Answers
**Symptom:** Customer complains the AI quoted the wrong price or promised a service they don't offer.
**Investigation:**
1. Open Django Admin -> CRM -> `CallLog`.
2. Find the exact call and read the `transcript`.
3. Identify exactly what the user said that prompted the hallucination.
**Resolution:**
- Go to `TenantConfig` -> `agent_prompt`.
- Add a strict negative constraint. (e.g., `"CRITICAL: NEVER quote exact prices. Always say 'Prices vary depending on the job, I can book a technician to give you a free estimate.'"`).
- Tell the customer to test the agent again.

## 2. Issue: AI isn't answering calls (Phone just rings)
**Symptom:** Inbound calls fail to connect to the agent.
**Investigation:**
1. Check Django Admin -> `TenantConfig`. Verify `twilio_configured` is True.
2. Check `Subscription`. Is the tenant `Suspended` due to unpaid bills or exceeding usage limits?
3. Check `django-celery-results` (if applicable) or Django Error Logs for the `/api/webhooks/voice/twiml` endpoint.
**Resolution:**
- If suspended, inform the customer to update their billing.
- If Twilio creds are missing/wrong, re-provision the number or update the tokens.

## 3. Issue: CRM Webhooks aren't firing
**Symptom:** AI completes a call, but the customer's external CRM (e.g., HubSpot/GoHighLevel) isn't getting the data.
**Investigation:**
1. Check Django Admin -> `TenantWebhook`. Verify `is_active=True`.
2. Check the URL for typos.
3. Check if the external system is returning 4xx or 5xx errors.
**Resolution:**
- Go to `TenantWebhookAdmin` or `CallLogAdmin`.
- Select the affected Call Log and use the custom action: **"Re-fire Webhook"**.
- Advise the customer to check their Zapier/Make.com catch hook logs.

## 4. Escalation Policy (When to involve Tier 2 / Developers)
Escalate to engineering if:
- You see 500 Internal Server Errors in the logs.
- Multiple tenants are complaining about the same issue simultaneously (Platform Outage).
- Voice latency (delay between user speaking and AI responding) exceeds 4-5 seconds consistently, indicating a potential Retell/OpenAI API bottleneck.
