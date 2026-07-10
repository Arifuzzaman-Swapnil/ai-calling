# AICalling - Customer Onboarding SOP

**Goal:** Take a customer from "Closed-Won" to a fully live, tested AI agent in under 24 hours.

## Phase 1: Account Creation & Intake (Day 0)
1. [] Create the `Tenant` in the Django Admin.
2. [] Assign the customer's User account to the `TenantMembership` as `Owner`.
3. [] Apply the purchased `Subscription` plan (Starter/Pro/Elite).
4. [] Send the **Intake Form** to the customer requesting:
   - Business Name & standard greeting (e.g., "Thanks for calling Smith Plumbing...")
   - Key FAQs (Pricing, Operating Hours, Service Area)
   - Links to their website or PDFs for the Knowledge Base.
   - Their Cal.com or Google Calendar link.

## Phase 2: Technical Configuration (Day 1 - Morning)
1. [] **Telephony:** Provision a Twilio or Telnyx phone number with the customer's local area code.
2. [] Add the number to `TenantConfig` and configure the Webhook URL to point to `/api/webhooks/voice/twiml`.
3. [] **Knowledge Base:** Upload the customer's PDFs/Website URLs via the Knowledge Base tab. Run the `ingest_knowledge` job to chunk and vectorize.
4. [] **Prompt Engineering:** Write the custom `agent_prompt`. Include specific guardrails (e.g., "Never promise exact pricing, only estimates. Always try to book a consultation.").
5. [] **Calendar:** Paste the customer's Cal.com link into the prompt instructions, or authorize their Google Calendar in the integrations tab.

## Phase 3: Internal Testing (Day 1 - Afternoon)
1. [] Call the newly provisioned phone number.
2. [] Test **Scenario A (Happy Path):** Ask basic questions and agree to book an appointment. Verify the meeting appears on the calendar.
3. [] Test **Scenario B (Edge Case):** Ask an off-topic question or interrupt the AI. Ensure it recovers gracefully.
4. [] Check the CRM dashboard: Verify the `CallLog`, transcript, AI summary, and disposition correctly populated.
5. [] Tweak the `agent_prompt` if the AI hallucinated or sounded robotic.

## Phase 4: Customer Handoff & Go-Live (Day 2)
1. [] Schedule a 30-minute Zoom call with the customer.
2. [] Walk them through their new dashboard. Show them where Leads and Call Logs appear.
3. [] Have the customer call their new AI number live on the Zoom call.
4. [] Provide instructions on how to **forward their existing business number** to the new AI number (or use it exclusively for web-lead outbound webhooks).
5. [] Share the Support Email / Help Center link.
