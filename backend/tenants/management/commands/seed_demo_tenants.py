import datetime
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.utils import timezone
from tenants.models import Tenant, TenantConfig, Subscription
from crm.models import Lead, CallLog, Appointment

User = get_user_model()

ICPS = [
    {
        "slug": "demo-realestate",
        "name": "Acme Real Estate",
        "prompt": "You are Hailey, a real estate assistant. Qualify leads by asking about their budget, pre-approval status, and timeline to move. Try to book a consultation.",
    },
    {
        "slug": "demo-mortgage",
        "name": "Pioneer Mortgage Brokers",
        "prompt": "You are Hailey, a mortgage assistant. Ask leads if they are looking to buy or refinance, their credit score, and desired loan amount. Book a call with a loan officer.",
    },
    {
        "slug": "demo-clinic",
        "name": "Radiance Med Spa",
        "prompt": "You are Hailey, a receptionist for Radiance Med Spa. Ask the caller what treatment they are interested in (Botox, fillers, laser) and try to book a free consultation.",
    },
    {
        "slug": "demo-homeservices",
        "name": "Reliable Rooter Plumbing",
        "prompt": "You are Hailey, a dispatch assistant. Ask the caller if they have an emergency, what the issue is, and quote a $50 dispatch fee. Book a time window for the technician.",
    },
    {
        "slug": "demo-legal",
        "name": "Smith & Associates Law",
        "prompt": "You are Hailey, a legal intake assistant. Ask the caller what type of legal issue they are facing (Personal Injury, Family Law, Criminal) and book a free case evaluation.",
    },
    {
        "slug": "demo-education",
        "name": "Global Study Consultants",
        "prompt": "You are Hailey, an admissions assistant. Ask the student what degree they want to pursue, which country they want to study in, and book a counseling session.",
    },
]

class Command(BaseCommand):
    help = 'Seeds the database with fully populated demo tenants for each ICP.'

    def handle(self, *args, **kwargs):
        now = timezone.now()

        for icp in ICPS:
            # Create a unique owner user for this tenant
            owner, _ = User.objects.get_or_create(
                username=f"demo_{icp['slug']}",
                defaults={"email": f"demo_{icp['slug']}@example.com", "is_active": True}
            )
            owner.set_password("demo123")
            owner.save()

            # 1. Tenant
            tenant, created = Tenant.objects.get_or_create(
                slug=icp["slug"],
                defaults={
                    "name": icp["name"],
                    "owner": owner,
                    "status": Tenant.Status.ACTIVE
                }
            )
            
            if not created:
                self.stdout.write(self.style.WARNING(f"Tenant {icp['slug']} already exists. Skipping."))
                continue

            # 2. Config
            TenantConfig.objects.create(
                tenant=tenant,
                agent_name="Hailey",
                business_name=icp["name"],
                agent_prompt=icp["prompt"],
                twilio_from_number="+15550000000"  # dummy
            )

            # 3. Subscription
            Subscription.objects.create(
                tenant=tenant,
                plan=Subscription.Plan.PRO,
                status=Subscription.Status.ACTIVE,
                monthly_call_minutes=2000
            )

            # 4. Leads
            l1 = Lead.objects.create(tenant=tenant, first_name="John", last_name="Doe", phone="+15551112222", status="new", urgency_score=50, service_interest="General Inquiry")
            l2 = Lead.objects.create(tenant=tenant, first_name="Jane", last_name="Smith", phone="+15553334444", status="contacted", urgency_score=80, service_interest="Urgent Booking")
            l3 = Lead.objects.create(tenant=tenant, first_name="Bob", last_name="Johnson", phone="+15555556666", status="booked", urgency_score=100, service_interest="Consultation")

            # 5. Call Log for the contacted lead
            CallLog.objects.create(
                tenant=tenant,
                lead=l2,
                call_type="qualify",
                status="ended",
                disposition="callback",
                duration_seconds=145,
                summary="Caller wants to know more about pricing but was driving. Asked for a callback tomorrow.",
                transcript="agent: Hi! \nuser: Can you call me back?",
                created_at=now - datetime.timedelta(days=1)
            )

            # 6. Call Log & Appointment for the booked lead
            CallLog.objects.create(
                tenant=tenant,
                lead=l3,
                call_type="qualify",
                status="ended",
                disposition="booked",
                duration_seconds=320,
                summary="Qualified caller. Booked consultation.",
                transcript="agent: Hi! \nuser: Let's book.",
                created_at=now - datetime.timedelta(hours=2)
            )
            Appointment.objects.create(
                tenant=tenant,
                lead=l3,
                start_time=now + datetime.timedelta(days=1),
                status="booked",
                event_type="Consultation"
            )

            self.stdout.write(self.style.SUCCESS(f"Created demo tenant: {icp['name']}"))

        self.stdout.write(self.style.SUCCESS('Successfully seeded all demo tenants!'))
