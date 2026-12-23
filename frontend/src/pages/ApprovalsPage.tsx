/** Approval Centre: the only screen where a pending operation can be decided. */

import { useMemo, useState } from "react";
import { ApiError, api, type Approval } from "../api";
import { useAppData } from "../data/store";
import { ago, humanise, until } from "../lib/format";
import { isExpired } from "../lib/status";
import { Icon } from "../components/Icons";
import {
  Badge,
  Banner,
  Button,
  Card,
  CardHead,
  Dialog,
  EmptyState,
  Field,
  Segmented,
} from "../components/ui";

type Decision = "approve" | "reject" | "cancel";

export function ApprovalsPage({
  notify,
}: {
  notify: (toast: { tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }) => void;
}) {
  const { approvals, applyApproval, refresh, loaded } = useAppData();
  const [statusFilter, setStatusFilter] = useState<"PENDING" | "DECIDED">("PENDING");
  const [history, setHistory] = useState<Approval[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [target, setTarget] = useState<{ approval: Approval; decision: Decision } | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  const loadHistory = async () => {
    try {
      const page = await api.approvals();
      setHistory(page.items.filter((item) => item.status !== "PENDING"));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : String(cause));
    }
  };

  const list = statusFilter === "PENDING" ? approvals : history;

  const decide = async () => {
    if (!target) return;
    const { approval, decision } = target;
    setBusyId(approval.id);
    setError(null);
    try {
      const result =
        decision === "approve"
          ? await api.approve(approval.id, note)
          : decision === "reject"
            ? await api.reject(approval.id, note)
            : await api.cancelApproval(approval.id, note);
      applyApproval(result);
      if (statusFilter === "PENDING") {
        setHistory((previous) => [result, ...previous]);
      }
      notify({
        tone: decision === "approve" ? "ok" : decision === "reject" ? "warn" : "info",
        title: `Approval ${humanise(result.status).toLowerCase()}`,
        body: decision === "approve" ? "The operation can now be resubmitted." : "This request cannot authorise work.",
      });
      setTarget(null);
      setNote("");
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusyId(null);
    }
  };

  const expiredPending = useMemo(() => approvals.filter((item) => isExpired(item.expires_at)), [approvals]);

  return (
    <div className="page">
      <Banner tone="info" title="How approvals work">
        An approval is bound to the exact parameters it was created for and can be used once. Editing the
        prompt, or resubmitting from a different workspace, invalidates it — the request is refused rather
        than silently re-approved.
      </Banner>

      {expiredPending.length > 0 ? (
        <Banner tone="warn" title={`${expiredPending.length} pending request(s) have expired`}>
          They can no longer authorise work. Rejected or expired requests cannot be revived; submit the
          action again to get a fresh one.
        </Banner>
      ) : null}

      {error ? (
        <Banner tone="danger" title="Action failed">
          {error}
        </Banner>
      ) : null}

      <Card>
        <CardHead
          title="Approvals"
          subtitle={
            statusFilter === "PENDING"
              ? `${approvals.length} waiting for a decision`
              : `${history.length} decided`
          }
          icon={<Icon.shield size={15} />}
          actions={
            <Segmented
              label="Approval filter"
              value={statusFilter}
              onChange={(next) => {
                setStatusFilter(next);
                // Re-read every time the tab is opened: a decision just made in
                // the Pending tab would otherwise never show up in history.
                if (next === "DECIDED") void loadHistory();
              }}
              options={[
                { value: "PENDING", label: "Pending", count: approvals.length },
                { value: "DECIDED", label: "Decided" },
              ]}
            />
          }
        />

        {list.length === 0 ? (
          <EmptyState
            icon={<Icon.shield size={18} />}
            title={
              !loaded
                ? "Loading approvals"
                : statusFilter === "PENDING"
                  ? "Nothing waiting"
                  : "No decided approvals"
            }
            body={
              statusFilter === "PENDING"
                ? "Any operation that writes files or spends model tokens asks here first."
                : "Approved, rejected and expired requests appear here once decided."
            }
          />
        ) : (
          <ul className="list">
            {list.map((approval) => {
              const expired = isExpired(approval.expires_at);
              const pending = approval.status === "PENDING";
              return (
                <li key={approval.id}>
                  <div className="approval" data-expired={expired ? "true" : undefined}>
                    <div className="approval-top">
                      <span className="approval-op">{approval.operation ?? approval.action}</span>
                      <Badge value={approval.risk_level} />
                      <Badge value={approval.status} />
                    </div>

                    <div className="list-item-meta">
                      <span>requested {ago(approval.created_at)}</span>
                      <span>·</span>
                      <span>{until(approval.expires_at)}</span>
                      {approval.device_id ? (
                        <>
                          <span>·</span>
                          <span>from a paired device</span>
                        </>
                      ) : null}
                    </div>

                    <div className="text-xs text-muted">{approval.reason}</div>

                    <dl className="approval-params" aria-label="Approval parameters">
                      {Object.entries(approval.parameters).length === 0 ? (
                        <div className="approval-param">
                          <dt>parameters</dt>
                          <dd>none recorded</dd>
                        </div>
                      ) : (
                        Object.entries(approval.parameters).map(([paramKey, value]) => (
                          <div className="approval-param" key={paramKey}>
                            <dt title={paramKey}>{paramKey}</dt>
                            <dd>
                              {typeof value === "string"
                                ? value
                                : value === null
                                  ? "null"
                                  : JSON.stringify(value)}
                            </dd>
                          </div>
                        ))
                      )}
                    </dl>

                    <div className="approval-actions">
                      {pending ? (
                        <>
                          <Button
                            variant="ok"
                            size="sm"
                            icon={<Icon.check size={13} />}
                            disabled={expired || busyId === approval.id}
                            onClick={() => {
                              setTarget({ approval, decision: "approve" });
                              setNote("");
                            }}
                          >
                            {expired ? "Expired" : "Approve"}
                          </Button>
                          <Button
                            variant="danger"
                            size="sm"
                            icon={<Icon.close size={13} />}
                            disabled={busyId === approval.id}
                            onClick={() => {
                              setTarget({ approval, decision: "reject" });
                              setNote("");
                            }}
                          >
                            Reject
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={busyId === approval.id}
                            onClick={() => {
                              setTarget({ approval, decision: "cancel" });
                              setNote("");
                            }}
                          >
                            Withdraw
                          </Button>
                        </>
                      ) : (
                        <span className="text-xs text-muted">
                          {approval.decision_note ? `Note: ${approval.decision_note}` : "No note recorded"}
                          {approval.decided_at ? ` · decided ${ago(approval.decided_at)}` : ""}
                        </span>
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Card>

      <Dialog
        open={target !== null}
        onClose={() => {
          setTarget(null);
          setNote("");
        }}
        title={
          target?.decision === "approve"
            ? "Approve this operation?"
            : target?.decision === "reject"
              ? "Reject this operation?"
              : "Withdraw this request?"
        }
        footer={
          <>
            <Button
              variant={target?.decision === "approve" ? "ok" : target?.decision === "reject" ? "danger" : "default"}
              icon={target?.decision === "approve" ? <Icon.check size={14} /> : <Icon.close size={14} />}
              onClick={() => void decide()}
              loading={busyId !== null}
            >
              {target?.decision === "approve" ? "Approve" : target?.decision === "reject" ? "Reject" : "Withdraw"}
            </Button>
            <span className="spacer" />
            <Button
              variant="ghost"
              onClick={() => {
                setTarget(null);
                setNote("");
              }}
            >
              Back
            </Button>
          </>
        }
      >
        {target ? (
          <div className="confirm-body">
            <div className="row-wrap">
              <Badge value={target.approval.risk_level} />
              <span className="mono text-sm">{target.approval.operation ?? target.approval.action}</span>
            </div>
            <p>{target.approval.reason}</p>
            <div className="text-xs text-muted">
              This approval is single use. Approving only permits the exact operation that requested it.
            </div>
            <Field label="Note (optional)" htmlFor="decision-note">
              <textarea
                id="decision-note"
                rows={2}
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="Why you decided this"
                maxLength={1000}
              />
            </Field>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
