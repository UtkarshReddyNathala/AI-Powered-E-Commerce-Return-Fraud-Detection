/**
 * Small helpers to read the login token and the user's roles from the session.
 * auth.ts stores both on the session; these read them back in one place.
 */
import type { Session } from "next-auth";

/** The Keycloak access token saved on the session, or undefined if not logged in. */
export function getAccessToken(session: Session | null): string | undefined {
  const withToken = session as unknown as { accessToken?: string } | null;
  return withToken?.accessToken;
}

/** The user's Keycloak roles (for example "reviewer"), or an empty list. */
export function getRoles(session: Session | null): string[] {
  const user = session?.user as unknown as { roles?: string[] } | undefined;
  return user?.roles ?? [];
}
