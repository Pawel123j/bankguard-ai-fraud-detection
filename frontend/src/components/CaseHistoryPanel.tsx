import { useEffect, useState } from "react";

import { api, type CaseEvent, type CaseHistory } from "../api/client";

interface CaseHistoryPanelProps {
  caseId: number;
  /** Changes whenever the case is saved, so an open panel reloads its history. */
  version: string;
}

function label(value: string | null) {
  return value ? value.replace("_", " ") : "—";
}

function describe(event: CaseEvent) {
  if (event.event_type === "CREATED") {
    if (!event.recorded) return "Case created (details not recorded: the case predates the history log)";
    return `Case opened as ${label(event.new_status)}, assigned to ${event.new_assignee ?? "—"}`;
  }
  const parts: string[] = [];
  if (event.previous_status !== event.new_status) {
    parts.push(`Status ${label(event.previous_status)} → ${label(event.new_status)}`);
  }
  if (event.previous_assignee !== event.new_assignee) {
    parts.push(`Handed over ${event.previous_assignee ?? "—"} → ${event.new_assignee ?? "—"}`);
  }
  if (event.notes !== null) parts.push("Notes updated");
  return parts.join(" · ") || "Case updated";
}

export default function CaseHistoryPanel({ caseId, version }: CaseHistoryPanelProps) {
  const [open, setOpen] = useState(false);
  const [history, setHistory] = useState<CaseHistory | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setError("");
    api
      .getCaseHistory(caseId)
      .then((result) => {
        if (!cancelled) setHistory(result);
      })
      .catch((requestError) => {
        if (!cancelled) setError(requestError instanceof Error ? requestError.message : "Unable to load history");
      });
    return () => {
      cancelled = true;
    };
  }, [open, caseId, version]);

  return (
    <details className="case-history" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>History</summary>
      {error && <p className="form-error">{error}</p>}
      {open && !history && !error && <p className="empty-state compact">Loading history</p>}
      {history && (
        <>
          {!history.complete && (
            <p className="case-history-note">Changes made before the history log started were not recorded.</p>
          )}
          <ol aria-label={`History of case ${caseId}`}>
            {history.events.map((event, index) => (
              <li key={event.id ?? `legacy-${index}`}>
                <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString()}</time>
                <span className="case-history-actor">{event.actor ?? "unknown author"}</span>
                <span>{describe(event)}</span>
                {event.reason && <span className="case-history-reason">Reason: {event.reason}</span>}
              </li>
            ))}
          </ol>
        </>
      )}
    </details>
  );
}
