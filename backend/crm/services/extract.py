"""
Map a structured `collected` dict (from a call analyzer) onto a Lead's qualification
fields. Shared by the legacy Retell webhook (api.views) and the OpenAI voice post-call
extraction task (crm.tasks_analysis.extract_lead_fields) so both flows write leads the
same way.
"""


def apply_collected_to_lead(lead, collected: dict) -> None:
    """Copy known qualification fields from `collected` onto `lead` (in memory; caller saves).

    Only non-empty values overwrite existing data, so a sparse extraction never blanks a
    field the lead already had. Text fields are clamped to the column width; budgets are
    coerced to int and ignored unless numeric.
    """
    collected = collected or {}
    field_map = {
        "target_locations": "target_locations",
        "property_type": "property_type",
        "timeline": "timeline",
        "financing_status": "financing_status",
    }
    for src, dst in field_map.items():
        val = collected.get(src)
        if val:
            setattr(lead, dst, str(val)[:255])
    for src, dst in (("budget_min", "budget_min"), ("budget_max", "budget_max")):
        raw = collected.get(src)
        if isinstance(raw, bool):
            continue
        if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.strip().isdigit()):
            setattr(lead, dst, int(raw))
