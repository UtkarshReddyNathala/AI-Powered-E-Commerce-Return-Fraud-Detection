/**
 * Dashboard layout: checks the user is a reviewer or admin and shows the dashboard menu.
 */
import Link from "next/link";
import { redirect } from "next/navigation";
import { auth } from "@/auth";
import { getRoles } from "@/app/lib/session";
import "./dashboard.css";

/** Dashboard frame: lets in only reviewers and admins, and shows the menu. */
export default async function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const session = await auth();
  const roles = getRoles(session);
  if (!session || !(roles.includes("reviewer") || roles.includes("admin"))) {
    redirect("/");
  }
  const admin = roles.includes("admin");
  return (
    <div className="d-shell">
      <nav className="d-nav">
        <Link href="/dashboard">Queue</Link>
        <Link href="/dashboard/analytics">Analytics</Link>
        <Link href="/dashboard/appeals">Appeals</Link>
        {admin && (
          <Link href="/dashboard/governance" className="admin">
            Governance
          </Link>
        )}
        {admin && (
          <Link href="/dashboard/policy" className="admin">
            Policy
          </Link>
        )}
      </nav>
      {children}
    </div>
  );
}
