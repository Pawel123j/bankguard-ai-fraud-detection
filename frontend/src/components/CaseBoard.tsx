import { useMemo, useState } from "react";

import type { CaseStatus, CaseUpdate, FraudCase } from "../api/client";
import CaseHistoryPanel from "./CaseHistoryPanel";
import RiskBadge from "./RiskBadge";

interface CaseBoardProps {
  cases: FraudCase[];
  /** Resolves to true when the change was saved. */
  onUpdate: (id: number, payload: CaseUpdate) => Promise<boolean>;
}

const statuses: CaseStatus[] = ["NEW", "INVESTIGATING", "RESOLVED", "FALSE_POSITIVE"];

export default function CaseBoard({ cases, onUpdate }: CaseBoardProps) {
  const [notesByCase, setNotesByCase] = useState<Record<number, string>>({});
  const [assigneeByCase, setAssigneeByCase] = useState<Record<number, string>>({});
  const [reasonByCase, setReasonByCase] = useState<Record<number, string>>({});
  const [savingCaseId, setSavingCaseId] = useState<number | null>(null);

  const grouped = useMemo(
    () =>
      statuses.map((status) => ({
        status,
        cases: cases.filter((fraudCase) => fraudCase.status === status),
      })),
    [cases],
  );

  function withReason(caseId: number, payload: CaseUpdate): CaseUpdate {
    const reason = reasonByCase[caseId]?.trim();
    return reason ? { ...payload, reason } : payload;
  }

  async function save(caseId: number, payload: CaseUpdate) {
    setSavingCaseId(caseId);
    try {
      if (await onUpdate(caseId, withReason(caseId, payload))) {
        // A saved reason belongs to that change; the next change starts without one.
        setReasonByCase((current) => ({ ...current, [caseId]: "" }));
      }
    } finally {
      setSavingCaseId(null);
    }
  }

  async function handleStatusChange(caseId: number, status: CaseStatus) {
    await save(caseId, { status });
  }

  async function saveChanges(caseId: number) {
    const currentCase = cases.find((item) => item.id === caseId);
    if (!currentCase) return;
    const payload: CaseUpdate = { notes: notesByCase[caseId] ?? currentCase.notes };
    const assignee = assigneeByCase[caseId]?.trim();
    if (assignee && assignee !== currentCase.assigned_to) payload.assigned_to = assignee;
    await save(caseId, payload);
  }

  return (
    <div className="case-board">
      {grouped.map((group) => (
        <section className="case-column" key={group.status}>
          <div className="case-column-header">
            <h2>{group.status.replace("_", " ")}</h2>
            <span>{group.cases.length}</span>
          </div>
          <div className="case-list">
            {group.cases.map((fraudCase) => (
              <article className="case-card" key={fraudCase.id}>
                <div className="case-card-header">
                  <div>
                    <span>Case #{fraudCase.id}</span>
                    <strong>{fraudCase.transaction?.transaction_id ?? `TX-${fraudCase.transaction_id}`}</strong>
                  </div>
                  <RiskBadge level={fraudCase.priority} />
                </div>
                <p>
                  {fraudCase.transaction?.merchant ?? "Unknown merchant"} ·{" "}
                  {fraudCase.transaction
                    ? `${fraudCase.transaction.currency} ${fraudCase.transaction.amount.toLocaleString()}`
                    : "No amount"}
                </p>
                <select
                  disabled={savingCaseId === fraudCase.id}
                  aria-label={`Update status for case ${fraudCase.id}`}
                  onChange={(event) => handleStatusChange(fraudCase.id, event.target.value as CaseStatus)}
                  value={fraudCase.status}
                >
                  {statuses.map((status) => (
                    <option key={status} value={status}>
                      {status.replace("_", " ")}
                    </option>
                  ))}
                </select>
                <input
                  aria-label={`Assignee for case ${fraudCase.id}`}
                  onChange={(event) =>
                    setAssigneeByCase((current) => ({ ...current, [fraudCase.id]: event.target.value }))
                  }
                  placeholder="Assigned to"
                  type="text"
                  value={assigneeByCase[fraudCase.id] ?? fraudCase.assigned_to}
                />
                <textarea
                  aria-label={`Notes for case ${fraudCase.id}`}
                  onChange={(event) =>
                    setNotesByCase((current) => ({ ...current, [fraudCase.id]: event.target.value }))
                  }
                  placeholder="Analyst notes"
                  value={notesByCase[fraudCase.id] ?? fraudCase.notes}
                />
                <input
                  aria-label={`Reason for change to case ${fraudCase.id}`}
                  maxLength={1000}
                  onChange={(event) =>
                    setReasonByCase((current) => ({ ...current, [fraudCase.id]: event.target.value }))
                  }
                  placeholder="Reason for the change (optional)"
                  type="text"
                  value={reasonByCase[fraudCase.id] ?? ""}
                />
                <button
                  className="secondary-button"
                  disabled={savingCaseId === fraudCase.id}
                  onClick={() => saveChanges(fraudCase.id)}
                  type="button"
                >
                  {savingCaseId === fraudCase.id ? "Saving" : "Save changes"}
                </button>
                <CaseHistoryPanel caseId={fraudCase.id} version={fraudCase.updated_at} />
              </article>
            ))}
            {group.cases.length === 0 && <p className="empty-state compact">No cases</p>}
          </div>
        </section>
      ))}
    </div>
  );
}

