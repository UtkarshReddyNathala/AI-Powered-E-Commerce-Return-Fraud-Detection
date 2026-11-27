/**
 * Governance page (admins only): loads the current settings and shows the form.
 */
import { redirect } from "next/navigation";
import { auth } from "@/auth";
import { getAccessToken } from "@/app/lib/session";
import { GovernanceForm } from "./GovernanceForm";

const BACKEND = process.env.BACKEND_URL ?? "http://localhost:8000";

/** Governance page: one settings form per scope (global or a category). */
export default async function GovernancePage() {
  const session = await auth();
  if (!session) redirect("/");
  const token = getAccessToken(session);
  const flags = await fetch(`${BACKEND}/dashboard/governance`, {
    headers: { authorization: `Bearer ${token}` },
    cache: "no-store",
  }).then((r) => r.json());

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="d-head">
        <h1>Governance</h1>
        <p>
          shadow → suggest → assist → auto. Every deployment starts in shadow;
          moving up is a deliberate act, justified by the agreement trend. The
          kill switch forces every case to a human regardless of level.
        </p>
      </div>
      {flags.map((f: Record<string, unknown>) => (
        <GovernanceForm key={f.scope as string} flag={f} />
      ))}
    </div>
  );
}
