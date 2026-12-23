/** Session helpers used by the account menu, settings and the palette. */

import { api, getToken, setToken } from "../api";

/**
 * Sign out: revoke the token server-side, then clear it locally.
 *
 * A failed request still clears local state — the server session expires on its
 * own, and leaving a stale token in localStorage would be worse than an error
 * the user cannot act on.
 */
export async function endSession(): Promise<void> {
  try {
    if (getToken()) await api.logout();
  } catch {
    // Intentionally ignored; see the doc comment.
  }
  setToken(null);
}
