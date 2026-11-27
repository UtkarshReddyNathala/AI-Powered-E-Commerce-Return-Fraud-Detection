/**
 * Reviewer actions on one case: claim it, approve, deny (with a confirm step) or ask
 * the customer a question.
 */
"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";

/** Reviewer buttons: claim, approve, deny (with confirm) and ask the customer. */
export function CaseActions({
  id,
  canAct,
  status,
  level,
  agentDecision,
  agentReason,
}: {
  id: string;
  canAct: boolean;
  status: string;
  level?: string;
  agentDecision?: string | null;
  agentReason?: string | null;
}) {
  const router = useRouter();
  const done = ["approved", "denied", "refunded"].includes(status);
  // At the `suggest` level, pre-fill the form with the agent's proposal. The case is
  // still escalated, as in `shadow`; the only difference is that the reviewer starts
  // from the agent's answer instead of an empty form.
  const suggest = level === "suggest" && !!agentDecision && !done;
  const [note, setNote] = useState(suggest ? (agentReason ?? "") : "");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");

  /** Send one action to the backend and refresh the page. */
  async function call(path: string, body?: object) {
    setBusy(true);
    setMsg("");
    const res = await fetch(`/api/rg/dashboard/returns/${id}/${path}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    setBusy(false);
    if (res.ok) router.refresh();
    else setMsg(`${res.status}: ${await res.text()}`);
  }

  if (!canAct) return null;
  /** Highlight the button that matches the agent's suggestion. */
  const hint = (d: string) =>
    suggest && agentDecision === d
      ? { outline: "2px solid var(--accent)", outlineOffset: 2 }
      : {};
  return (
    <div className="d-section d-actions">
      <h3>Actions</h3>
      {suggest && (
        <div className="d-suggest">
          ★ Agent suggests <strong>{agentDecision}</strong> — note pre-filled
          below. Confirm it or override.
        </div>
      )}
      <button
        className="btn secondary"
        disabled={busy}
        onClick={() => call("claim")}
      >
        Claim
      </button>
      <textarea
        className="input"
        rows={2}
        placeholder="decision note / question"
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />
      <div className="d-actions-row">
        <button
          className="btn"
          style={hint("approve")}
          disabled={busy || done}
          onClick={() => call("decide", { decision: "approve", note })}
        >
          Approve
        </button>
        <button
          className="btn"
          style={{ background: "#e5534b", color: "#fff", ...hint("deny") }}
          disabled={busy || done}
          onClick={() => {
            if (confirm("Confirm denial? This is the human confirm step."))
              call("decide", { decision: "deny", note, confirm: true });
          }}
        >
          Deny (confirm)
        </button>
      </div>
      <button
        className="btn secondary"
        disabled={busy || done || !note}
        onClick={() => call("request-info", { question: note })}
      >
        Request info from customer
      </button>
      {msg && <div className="d-error">{msg}</div>}
    </div>
  );
}
