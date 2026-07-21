"""
Team invites (tenants/team_views.py), wired in Tier-4. The parked module bound to a
`tenants.models.TenantInvite` that didn't exist and `settings.FRONTEND_URL` that wasn't defined.
These pin generate → accept → list against the now-added model + setting (email send mocked).

Run with:  python manage.py test api.tests.test_team
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from api.tests.test_isolation import _auth_client, _make_tenant
from tenants.models import TenantInvite, TenantMembership


class GenerateInviteTests(TestCase):
    def setUp(self):
        self.tenant, self.owner = _make_tenant("team_gen")   # owner membership
        self.client = _auth_client(self.owner)

    def test_admin_creates_invite_and_emails(self):
        with patch("tenants.team_views.send_mail") as mail:
            resp = self.client.post("/api/team/invite",
                                   {"email": "new@example.com", "role": "member"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("token", resp.data)
        inv = TenantInvite.objects.get(email="new@example.com")
        self.assertEqual(inv.tenant, self.tenant)
        self.assertEqual(inv.role, "member")
        self.assertTrue(inv.token)
        mail.assert_called_once()

    def test_email_required(self):
        self.assertEqual(self.client.post("/api/team/invite", {}, format="json").status_code, 400)

    def test_non_admin_forbidden(self):
        member = User.objects.create_user("member@example.com", password="x")
        TenantMembership.objects.create(tenant=self.tenant, user=member,
                                        role=TenantMembership.Role.MEMBER)
        resp = _auth_client(member).get("/api/team/members")
        self.assertEqual(resp.status_code, 403)

    def test_requires_auth(self):
        self.assertIn(APIClient().get("/api/team/members").status_code, (401, 403))


class AcceptInviteTests(TestCase):
    def setUp(self):
        self.tenant, self.owner = _make_tenant("team_acc")
        # A brand-new user with NO membership (the invitee).
        self.invitee = User.objects.create_user("invitee@example.com", password="x")
        self.client = _auth_client(self.invitee)

    def _invite(self, **over):
        base = dict(tenant=self.tenant, email="invitee@example.com",
                    role=TenantMembership.Role.MEMBER,
                    expires_at=timezone.now() + timedelta(days=7), created_by=self.owner)
        base.update(over)
        return TenantInvite.objects.create(**base)

    def test_valid_token_joins_tenant_and_consumes_invite(self):
        inv = self._invite()
        resp = self.client.post("/api/team/invite/accept", {"token": inv.token}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(TenantMembership.objects.filter(
            tenant=self.tenant, user=self.invitee, role="member").exists())
        self.assertFalse(TenantInvite.objects.filter(id=inv.id).exists())   # consumed

    def test_expired_token_rejected(self):
        inv = self._invite(expires_at=timezone.now() - timedelta(minutes=1))
        resp = self.client.post("/api/team/invite/accept", {"token": inv.token}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(TenantMembership.objects.filter(user=self.invitee).exists())

    def test_invalid_token_rejected(self):
        self.assertEqual(self.client.post("/api/team/invite/accept",
                                          {"token": "nope"}, format="json").status_code, 400)

    def test_already_a_member_rejected(self):
        inv = self._invite(email="owner-ish")
        resp = _auth_client(self.owner).post("/api/team/invite/accept",
                                             {"token": inv.token}, format="json")
        self.assertEqual(resp.status_code, 400)   # owner already belongs to a tenant


class ListMembersTests(TestCase):
    def test_lists_tenant_members(self):
        tenant, owner = _make_tenant("team_list")
        resp = _auth_client(owner).get("/api/team/members")
        self.assertEqual(resp.status_code, 200)
        emails = {m["email"] for m in resp.data["members"]}
        self.assertIn(owner.email, emails)
