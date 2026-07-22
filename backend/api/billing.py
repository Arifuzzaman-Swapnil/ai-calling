import stripe
import logging
from django.conf import settings
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from django.http import HttpResponse

from tenants.models import Subscription
from tenants.permissions import IsTenantAdmin

logger = logging.getLogger(__name__)

if hasattr(settings, "STRIPE_SECRET_KEY"):
    stripe.api_key = settings.STRIPE_SECRET_KEY


def _tenant_and_subscription(request):
    """Resolve the caller's tenant + subscription, or (None, error-Response). Billing actions require
    an owner/admin (enforced by IsTenantAdmin) AND an existing subscription row."""
    membership = request.user.memberships.first()
    if not membership:
        return None, None, Response({"error": "no tenant membership"}, status=403)
    tenant = membership.tenant
    sub = getattr(tenant, "subscription", None)
    if sub is None:
        return None, None, Response({"error": "no subscription for this workspace"}, status=400)
    return tenant, sub, None


@api_view(["POST"])
@permission_classes([IsTenantAdmin])
def checkout_session(request):
    if not settings.STRIPE_SECRET_KEY:
        return Response({"error": "Stripe is not configured"}, status=503)

    tenant, subscription, err = _tenant_and_subscription(request)
    if err:
        return err
    price_id = request.data.get("price_id")

    if not price_id:
        return Response({"error": "price_id required"}, status=400)

    try:
        checkout_session = stripe.checkout.Session.create(
            customer=subscription.stripe_customer_id or None,
            customer_email=request.user.email if not subscription.stripe_customer_id else None,
            payment_method_types=["card"],
            line_items=[{"price": price_id, "quantity": 1}],
            mode="subscription",
            success_url=settings.FRONTEND_URL + "/dashboard/billing?success=true",
            cancel_url=settings.FRONTEND_URL + "/dashboard/billing?canceled=true",
            client_reference_id=str(tenant.id),
        )
        return Response({"url": checkout_session.url})
    except Exception as e:
        logger.exception("checkout session creation failed")
        return Response({"error": str(e)}, status=500)


@api_view(["POST"])
@permission_classes([IsTenantAdmin])
def customer_portal(request):
    if not settings.STRIPE_SECRET_KEY:
        return Response({"error": "Stripe is not configured"}, status=503)

    tenant, subscription, err = _tenant_and_subscription(request)
    if err:
        return err
    customer_id = subscription.stripe_customer_id
    if not customer_id:
        return Response({"error": "no active stripe customer"}, status=400)

    try:
        portal_session = stripe.billing_portal.Session.create(
            customer=customer_id,
            return_url=settings.FRONTEND_URL + "/dashboard/billing",
        )
        return Response({"url": portal_session.url})
    except Exception as e:
        logger.exception("portal session creation failed")
        return Response({"error": str(e)}, status=500)


@api_view(["POST"])
@authentication_classes([])  # provider webhook: verified by Stripe signature, never JWT
@permission_classes([AllowAny])
def stripe_webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse(status=200)

    payload = request.body
    sig_header = request.META.get("HTTP_STRIPE_SIGNATURE")

    if not sig_header:
        return HttpResponse(status=400)

    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, settings.STRIPE_WEBHOOK_SECRET
        )
    except (ValueError, stripe.error.SignatureVerificationError):
        return HttpResponse(status=400)

    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        tenant_id = session.get("client_reference_id")
        if tenant_id:
            try:
                sub = Subscription.objects.get(tenant_id=tenant_id)
                sub.stripe_customer_id = session.get("customer")
                sub.stripe_subscription_id = session.get("subscription")
                sub.save(update_fields=["stripe_customer_id", "stripe_subscription_id"])
            except Subscription.DoesNotExist:
                pass

    elif event["type"] in ["customer.subscription.updated", "customer.subscription.deleted"]:
        stripe_sub = event["data"]["object"]
        try:
            sub = Subscription.objects.get(stripe_subscription_id=stripe_sub.id)
            sub.status = stripe_sub.status

            plan_name = "free"
            for item in stripe_sub.get("items", {}).get("data", []):
                price_id = item.get("price", {}).get("id")
                if price_id == settings.STRIPE_STARTER_PRICE_ID:
                    plan_name = "starter"
                elif price_id == settings.STRIPE_PRO_PRICE_ID:
                    plan_name = "pro"

            if sub.status == "active":
                sub.apply_plan(plan_name)
            elif sub.status in ("canceled", "unpaid"):
                sub.apply_plan("free")
            
            sub.save()
        except Subscription.DoesNotExist:
            pass

    return HttpResponse(status=200)
