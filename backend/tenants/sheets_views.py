"""
Per-tenant Google Sheets lead-source settings (dashboard Settings page).

A connected sheet is polled by the scheduler (~every 5 min): new rows become leads
(deduped by phone) and, when `auto_call` is on, the AI dials them immediately.
The service-account JSON is write-only (encrypted at rest, never echoed back).
"""
import json

from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from crm.models import SheetSource
from tenants.utils import require_tenant


class SheetSourceSerializer(serializers.ModelSerializer):
    has_credentials = serializers.SerializerMethodField()

    class Meta:
        model = SheetSource
        fields = (
            "id", "name", "spreadsheet_id", "worksheet", "header_row",
            "default_service_interest", "auto_call", "voice_consent", "enabled",
            "last_row", "last_synced", "has_credentials", "created_at",
        )
        read_only_fields = ("id", "last_row", "last_synced", "created_at")

    def get_has_credentials(self, obj) -> bool:
        return bool(obj.service_account_json)


def _payload(tenant):
    qs = SheetSource.objects.filter(tenant=tenant).order_by("-created_at")
    return {"sources": SheetSourceSerializer(qs, many=True).data}


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def sheets(request):
    """GET → list connected sheets. POST → connect a new sheet."""
    tenant = require_tenant(request)
    if request.method == "POST":
        data = request.data or {}
        spreadsheet_id = (data.get("spreadsheet_id") or "").strip()
        raw_creds = (data.get("service_account_json") or "").strip()
        if not spreadsheet_id:
            return Response({"error": "spreadsheet_id is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        if not raw_creds:
            return Response({"error": "Paste the Google service-account JSON."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            parsed = json.loads(raw_creds)
            client_email = parsed.get("client_email", "")
            if not (parsed.get("type") == "service_account" and client_email):
                raise ValueError
        except Exception:
            return Response(
                {"error": "That doesn't look like a valid service-account JSON key "
                          "(needs \"type\": \"service_account\" and a client_email)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Validated before create() so a bad value persists nothing. Rejected rather than
        # defaulted: this is stored config the sync later acts on, so silently storing 1
        # when someone typed "abc" means every import misreads their sheet with no signal.
        raw_header = data.get("header_row", 1)
        try:
            header_row = int(raw_header if raw_header not in ("", None) else 1)
        except (TypeError, ValueError):
            return Response({"error": "header_row must be a whole number (1 = first row)."},
                            status=status.HTTP_400_BAD_REQUEST)
        if not 1 <= header_row <= 1000:
            # 0/negative is not just invalid, it corrupts: sheets_sync reads values[hr-1],
            # so header_row=0 silently makes the sheet's LAST row the header.
            return Response({"error": "header_row must be between 1 and 1000."},
                            status=status.HTTP_400_BAD_REQUEST)
        source = SheetSource.objects.create(
            tenant=tenant,
            name=(data.get("name") or "").strip() or f"Sheet {spreadsheet_id[:8]}…",
            spreadsheet_id=spreadsheet_id,
            worksheet=(data.get("worksheet") or "Sheet1").strip() or "Sheet1",
            service_account_json=raw_creds,
            header_row=header_row,
            auto_call=bool(data.get("auto_call", True)),
            voice_consent=bool(data.get("voice_consent", True)),
            enabled=True,
        )
        from tenants import audit

        audit.log("settings.sheet_connected", request=request, tenant=tenant,
                  target_type="sheet", target_id=source.id)
        return Response(
            {**_payload(tenant), "share_with": client_email,
             "hint": f"Share the Google Sheet with {client_email} (Viewer is enough)."},
            status=status.HTTP_201_CREATED,
        )
    return Response(_payload(tenant))


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def sheet_delete(request, pk):
    tenant = require_tenant(request)
    source = SheetSource.objects.filter(tenant=tenant, pk=pk).first()
    if not source:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    source.delete()
    return Response({"ok": True, **_payload(tenant)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def sheet_sync(request, pk):
    """Sync one sheet now (also runs automatically ~every 5 minutes)."""
    tenant = require_tenant(request)
    source = SheetSource.objects.filter(tenant=tenant, pk=pk).first()
    if not source:
        return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
    try:
        from crm.services.sheets_sync import sync_source

        result = sync_source(source)
    except Exception:
        # Redacted (Phase 2, 2F): Google API error detail stays in server logs.
        import logging as _logging

        from utils.correlation import get_correlation_id

        cid = get_correlation_id()
        _logging.getLogger(__name__).exception(
            "Sheet sync failed for source %s (correlation_id=%s)", source.id, cid)
        return Response({"error": "Sync failed — see logs", "correlation_id": cid},
                        status=status.HTTP_400_BAD_REQUEST)
    return Response({**result, **_payload(tenant)})
