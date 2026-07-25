/**
 * Offset/limit pager — extracted verbatim from Logs.tsx so the ops pages share one
 * implementation. Props are unchanged from the original so the Logs diff is import-only.
 *
 * NOT unified with the Leads.tsx pager: that one drives DRF page-number pagination
 * (page/next/previous), which is a different model, not a styling variant.
 */
export default function Pager({
  count,
  limit,
  offset,
  setOffset,
}: {
  count: number;
  limit: number;
  offset: number;
  setOffset: (n: number) => void;
}) {
  const from = count === 0 ? 0 : offset + 1;
  const to = Math.min(offset + limit, count);
  return (
    <div className="flex items-center justify-between px-1 py-2 text-xs text-muted">
      <span className="tabular-nums">
        {from}–{to} of {count}
      </span>
      <div className="flex gap-2">
        <button
          className="btn-outline btn-sm"
          disabled={offset === 0}
          onClick={() => setOffset(Math.max(0, offset - limit))}
        >
          Prev
        </button>
        <button
          className="btn-outline btn-sm"
          disabled={to >= count}
          onClick={() => setOffset(offset + limit)}
        >
          Next
        </button>
      </div>
    </div>
  );
}
