from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from tenants.models import Tenant, TenantMembership, TenantConfig, Subscription, PLAN_LIMITS
from crm.models import Lead

class Command(BaseCommand):
    help = 'Seeds the database with a test tenant and sample leads.'

    def handle(self, *args, **kwargs):
        # 1. Create User
        user, created = User.objects.get_or_create(
            username='qa_test_user@example.com',
            defaults={
                'email': 'qa_test_user@example.com',
                'is_staff': True,
                'is_superuser': True
            }
        )
        if created:
            user.set_password('password123')
            user.save()
            self.stdout.write(self.style.SUCCESS('Created QA User.'))

        # 2. Create Tenant
        tenant, created = Tenant.objects.get_or_create(
            slug='qa-tenant-1',
            defaults={
                'name': 'QA Test Business',
                'owner': user
            }
        )
        if created:
            self.stdout.write(self.style.SUCCESS('Created QA Tenant.'))

        # 3. Create Tenant Membership & Config
        TenantMembership.objects.get_or_create(tenant=tenant, user=user, role=TenantMembership.Role.OWNER)
        
        TenantConfig.objects.get_or_create(
            tenant=tenant,
            defaults={
                'business_name': 'QA Test Business',
                'agent_name': 'Alex',
                'welcome_greeting': 'Hi, I am {name} calling from QA Test Business.',
                'agent_prompt': 'You are a helpful AI assistant. Answer questions concisely.'
            }
        )

        Subscription.objects.get_or_create(
            tenant=tenant,
            defaults={
                'plan': Subscription.Plan.PRO,
                'status': Subscription.Status.ACTIVE,
                'monthly_call_minutes': PLAN_LIMITS["pro"]["call_minutes"],
                'monthly_sms': PLAN_LIMITS["pro"]["sms"],
            }
        )

        # 4. Create Mock Leads
        mock_leads = [
            {'first_name': 'Alice', 'last_name': 'Smith', 'phone': '+15550000001', 'email': 'alice@example.com', 'timezone': 'America/New_York'},
            {'first_name': 'Bob', 'last_name': 'Jones', 'phone': '+15550000002', 'email': 'bob@example.com', 'timezone': 'America/Los_Angeles'},
            {'first_name': 'Charlie', 'last_name': 'Brown', 'phone': '+15550000003', 'email': 'charlie@example.com', 'timezone': 'America/Chicago'},
        ]

        count = 0
        for lead_data in mock_leads:
            _, c = Lead.objects.get_or_create(
                tenant=tenant,
                phone=lead_data['phone'],
                defaults={
                    'first_name': lead_data['first_name'],
                    'last_name': lead_data['last_name'],
                    'email': lead_data['email'],
                    'timezone': lead_data['timezone'],
                    'voice_consent': True,
                    'lead_source': 'test_seed'
                }
            )
            if c:
                count += 1

        self.stdout.write(self.style.SUCCESS(f'Successfully seeded {count} new test leads for QA Tenant.'))
