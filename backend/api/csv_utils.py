"""
Shared CSV streaming (Phase 3, P3-06).

Extracted so the logs export and the existing entity export cannot drift in how they stream,
quote or signal truncation — or, since the S6 remediation, in how they neutralise formula
injection.
"""
import csv

from django.http import StreamingHttpResponse

# Excel, LibreOffice and Google Sheets all evaluate a cell whose text begins with one of
# these. A log row is attacker-influenced data (a lead's name, a webhook payload, an error
# string), so an export can carry `=cmd|'/c calc'!A1` or `=HYPERLINK(...)` straight into an
# operator's spreadsheet — CSV injection, and the operator opening an "export" has no reason
# to suspect it. Tab and CR are here because a leading one lets the real payload follow.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_cell(value):
    """Neutralise a spreadsheet formula trigger without altering the value's meaning.

    Prefixing with an apostrophe is the conventional fix, but it becomes part of the text for
    every non-spreadsheet consumer. A leading single quote is what Excel itself writes to
    escape such cells, so it round-trips there; `csv` still quotes the field as needed.

    Negative numbers are deliberately NOT mangled: `-5` is data, not a formula, so bare
    numerics are passed through.
    """
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    if not text.startswith(_FORMULA_PREFIXES):
        return text
    try:
        float(text)          # "-5", "-1.2e3" — a number, not a formula.
        return text
    except ValueError:
        return "'" + text


class Echo:
    """A file-like object whose `write` just returns the value, so csv.writer can be used as
    a row formatter for a streaming response instead of buffering the whole file."""

    def write(self, value):
        return value


def csv_response(filename: str, header: list[str], rows_iter, *, truncated: bool = False):
    """Stream rows as a CSV attachment.

    Truncation is signalled with an `X-Export-Truncated` HEADER, deliberately not a trailing
    marker row: a sentinel row would corrupt the file for every downstream consumer that
    parses it (Excel, pandas, a load script), which is a worse outcome than a caller who
    misses a header.
    """
    writer = csv.writer(Echo())

    def stream():
        yield writer.writerow(header)
        for row in rows_iter:
            # Sanitise here, in the ONE place every export funnels through, rather than at
            # each call site — a new export must not be able to forget it.
            yield writer.writerow([sanitize_cell(cell) for cell in row])

    response = StreamingHttpResponse(stream(), content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    if truncated:
        response["X-Export-Truncated"] = "1"
    return response
