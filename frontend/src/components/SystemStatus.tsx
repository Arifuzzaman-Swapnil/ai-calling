import { useQuery } from "@tanstack/react-query";
import { PhoneCall } from "lucide-react";

import { api } from "../api/client";

const PROVIDER_LABEL: Record<string, string> = {
  twilio: "Twilio",
  telnyx: "Telnyx",
  retell: "Retell",
};

/** Compact live indicator: API reachability + the active voice provider. */
export default function SystemStatus() {
  const q = useQuery({
    queryKey: ["telephony", "status"],
    queryFn: () => api.getTelephony(),
    refetchInterval: 60_000,
    retry: 0,
  });

  const ok = q.isSuccess;
  const provider = q.data?.provider ? PROVIDER_LABEL[q.data.provider] ?? q.data.provider : null;

  return (
    <div className="chip" title={ok ? "Backend reachable" : "Backend unreachable"}>
      <span className={`dot ${q.isLoading ? "bg-warning" : ok ? "bg-success animate-pulse" : "bg-danger"}`} />
      <span className="hidden sm:inline">{q.isLoading ? "Connecting" : ok ? "Live" : "Offline"}</span>
      {provider && (
        <>
          <span className="text-line-strong">·</span>
          <PhoneCall className="h-3 w-3" />
          <span>{provider}</span>
        </>
      )}
    </div>
  );
}
