/**
 * Derivation of the AI core's state from real application data.
 *
 * Kept out of the component file so the component module exports only a
 * component (fast refresh), and so the derivation can be reasoned about — and
 * tested — without rendering anything.
 *
 * The single rule: never invent activity. Every branch below is a fact the
 * store already knows. When nothing is happening, the core says "idle".
 *
 * Priority is deliberate. The most urgent truth wins, and "blocked on a human"
 * outranks "a run finished a while ago", because the former needs you.
 */

import { useMemo } from "react";
import { useAppDataOptional } from "../data/store";
import { isExpired, isLive } from "./status";
import { useNow } from "./hooks";

export type CoreState =
  | "idle"
  | "connecting"
  | "processing"
  | "waiting"
  | "success"
  | "failed"
  | "interrupted"
  | "offline";

export type CoreDerivation = {
  state: CoreState;
  label: string;
  detail: string;
};

/** How long a completed execution keeps the core in its "success" pose. */
export const SUCCESS_WINDOW_MS = 60_000;

const EMPTY: never[] = [];

export function useCoreState(): CoreDerivation {
  const data = useAppDataOptional();
  const now = useNow(5_000);

  const status = data?.status ?? null;
  const approvals = data?.approvals ?? EMPTY;
  const executions = data?.executions ?? EMPTY;
  const connection = data?.connection ?? "idle";
  const error = data?.error ?? null;
  const readiness = data?.readiness ?? null;

  return useMemo<CoreDerivation>(() => {
    // No provider at all: the sign-in screen. There is no session, so there is
    // no stream to be "connected" to — say exactly that.
    if (!data) {
      return {
        state: "offline",
        label: "Not signed in",
        detail: "Sign in to connect to the agent on this machine.",
      };
    }

    const running = executions.filter((execution) => isLive(execution.status));
    // Only unexpired approvals actually block work; expired ones are history.
    const blocking = approvals.filter((approval) => !isExpired(approval.expires_at));

    // 1. A failed request is the most urgent truth on the screen.
    if (error) {
      return {
        state: "failed",
        label: "Degraded",
        detail:
          error.status === 0
            ? "The laptop is unreachable. Showing the last known state."
            : `Last request failed: ${error.code}.`,
      };
    }

    // 2. Offline: the stream is down, or OpenCode is genuinely absent.
    if (connection === "down" || status?.opencode.available === false) {
      return {
        state: "offline",
        label: "Offline",
        detail:
          status?.opencode.available === false
            ? status.opencode.reason ?? "OpenCode is not running."
            : "No connection to the agent.",
      };
    }

    // 3. Connecting: a real, observable transition, not a decorative spinner.
    if (connection === "connecting" || connection === "degraded" || !status) {
      return {
        state: "connecting",
        label: "Connecting",
        detail: "Re-establishing the live event stream with replay.",
      };
    }

    // 4. Real work in flight always leads.
    if (running.length > 0) {
      return {
        state: "processing",
        label: "Processing",
        detail: `${running.length} execution${running.length === 1 ? "" : "s"} in flight · schema v${
          status.schema_version
        }.`,
      };
    }

    // 5. Blocked on a human decision; current approvals outrank old run history.
    if (blocking.length > 0) {
      return {
        state: "waiting",
        label: "Awaiting approval",
        detail: `${blocking.length} operation${blocking.length === 1 ? "" : "s"} cannot proceed without you.`,
      };
    }

    // 6. An interrupted run is a fact worth surfacing before "idle".
    const interrupted = executions.find((execution) => execution.status === "INTERRUPTED");
    if (interrupted) {
      return {
        state: "interrupted",
        label: "Interrupted",
        detail: "The last run was interrupted and may need resubmitting.",
      };
    }

    // 7. Success only while a completion is genuinely recent, not future-dated.
    const recentlyDone = executions.find((execution) => {
      if (execution.status !== "COMPLETED") return false;
      const stamp = execution.finished_at ?? execution.created_at;
      const at = Date.parse(stamp);
      const age = now - at;
      return !Number.isNaN(at) && age >= 0 && age < SUCCESS_WINDOW_MS;
    });
    if (recentlyDone) {
      return {
        state: "success",
        label: "Complete",
        detail: "The last execution finished successfully.",
      };
    }

    // 8. Idle, with the real database integrity so it is still informative.
    return {
      state: "idle",
      label: "Idle",
      detail: readiness
        ? `Agent idle · database ${readiness.database.integrity} · schema v${readiness.database.schema_version}.`
        : "Agent idle and accepting work.",
    };
  }, [data, status, approvals, executions, connection, error, readiness, now]);
}
