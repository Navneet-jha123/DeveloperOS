import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type CreatorAccount, type CreatorContent } from "../api";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState, Field } from "../components/ui";
import { Icon } from "../components/Icons";

const PLATFORMS = ["YOUTUBE", "INSTAGRAM", "TIKTOK", "LINKEDIN", "GITHUB", "OTHER"];

export function CreatorPage() {
  const [accounts, setAccounts] = useState<CreatorAccount[]>([]);
  const [content, setContent] = useState<CreatorContent[]>([]);
  const [platform, setPlatform] = useState("YOUTUBE");
  const [displayName, setDisplayName] = useState("");
  const [handle, setHandle] = useState("");
  const [profileUrl, setProfileUrl] = useState("");
  const [accountId, setAccountId] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [schedule, setSchedule] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [accountList, contentList] = await Promise.all([api.creatorAccounts(), api.creatorContent()]);
      setAccounts(accountList); setContent(contentList.items); setError(null);
      if (!accountId && accountList[0]) setAccountId(accountList[0].id);
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Creator workspace could not be loaded."); }
  }, [accountId]);
  useEffect(() => { void load(); }, [load]);
  const addAccount = async () => {
    setBusy(true); setError(null);
    try {
      const account = await api.createCreatorAccount({ platform, display_name: displayName, handle, profile_url: profileUrl, notes: "" });
      setDisplayName(""); setHandle(""); setProfileUrl(""); setAccountId(account.id); await load();
    } catch (cause) { setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : "Account reference could not be saved."); }
    finally { setBusy(false); }
  };
  const saveDraft = async () => {
    if (!accountId) return;
    setBusy(true); setError(null);
    try {
      await api.createCreatorContent({ account_id: accountId, title, body, scheduled_at: schedule ? new Date(schedule).toISOString() : null });
      setTitle(""); setBody(""); setSchedule(""); await load();
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Draft could not be saved."); }
    finally { setBusy(false); }
  };
  const requestApproval = async (item: CreatorContent) => {
    setBusy(true); setError(null);
    try { await api.requestPublishApproval(item.id); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : "Approval request failed."); }
    finally { setBusy(false); }
  };
  return <div className="page">
    <header className="page-head"><div><div className="eyebrow">M09 / ACCOUNT & CONTENT PLANNING</div><h1>Creator Workspace</h1><p className="text-sm text-muted">Keep non-secret account references, content drafts and schedules. Review requests go through approvals; no external platform connector is available, so nothing is published.</p></div><Button size="sm" variant="ghost" onClick={() => void load()}>Refresh</Button></header>
    {error ? <Banner tone="danger" title="Creator workspace action failed">{error}</Banner> : null}
    <div className="grid grid-2">
      <Card><CardHead title="Add account reference" subtitle="Passwords, API keys and session tokens are not accepted or stored." icon={<Icon.user size={15} />} /><CardBody><div className="stack"><Field label="Platform"><select className="input" value={platform} onChange={(event) => setPlatform(event.target.value)}>{PLATFORMS.map((value) => <option key={value}>{value}</option>)}</select></Field><Field label="Display name"><input className="input" value={displayName} onChange={(event) => setDisplayName(event.target.value)} maxLength={160} /></Field><Field label="Handle"><input className="input" value={handle} onChange={(event) => setHandle(event.target.value)} maxLength={120} /></Field><Field label="Public profile URL" hint="HTTPS link only; no sign-in fields or credentials."><input className="input" type="url" value={profileUrl} onChange={(event) => setProfileUrl(event.target.value)} maxLength={2048} /></Field><Button loading={busy} disabled={!displayName.trim()} onClick={() => void addAccount()}>Save reference</Button></div>
        <div className="list" style={{ marginTop: 16 }}>{accounts.map((account) => <div className="list-item" key={account.id}><span className="list-item-main"><span className="list-item-title">{account.display_name}</span><span className="list-item-meta">{account.platform} · {account.handle || "No handle"}</span></span><Badge value="REFERENCE ONLY" tone="warn" /></div>)}{accounts.length === 0 ? <div className="text-xs text-muted">No account references saved.</div> : null}</div>
      </CardBody></Card>
      <Card><CardHead title="Draft & schedule" subtitle="A scheduled time creates a local review reminder; publishing still requires a manual action." icon={<Icon.book size={15} />} /><CardBody>{accounts.length ? <div className="stack"><Field label="Account"><select className="input" value={accountId} onChange={(event) => setAccountId(event.target.value)}>{accounts.map((account) => <option key={account.id} value={account.id}>{account.display_name} · {account.platform}</option>)}</select></Field><Field label="Title"><input className="input" value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} /></Field><Field label="Draft content"><textarea className="input" rows={6} value={body} onChange={(event) => setBody(event.target.value)} maxLength={12000} /></Field><Field label="Planned publish time" hint="Stored with the current time zone. No automatic publishing."><input className="input" type="datetime-local" value={schedule} onChange={(event) => setSchedule(event.target.value)} /></Field><Button variant="primary" loading={busy} disabled={!title.trim() || !body.trim() || !accountId} onClick={() => void saveDraft()}>Save content plan</Button></div> : <EmptyState title="Add an account reference first" body="Account records are labels and public URLs only; no credentials are stored." />}</CardBody></Card>
    </div>
    <Card><CardHead title="Content plans" subtitle="Approval means reviewed and approved for a future manual action; it does not publish content." icon={<Icon.activity size={15} />} /><CardBody>{content.length ? <div className="list">{content.map((item) => <div className="list-item" key={item.id} style={{ alignItems: "flex-start" }}><span className="list-item-main"><span className="list-item-title">{item.title}</span><span className="list-item-meta">{item.account_name} · {item.platform} · {item.scheduled_at ?? "Draft, not scheduled"}</span><span className="text-xs text-muted">{item.body}</span>{item.approval_id ? <span className="list-item-meta mono">Review {item.approval_id} · {item.approval_status ?? "unknown"}</span> : null}</span><div className="stack"><Badge value={item.approval_status === "APPROVED" ? "APPROVED · MANUAL ONLY" : item.status} tone={item.approval_status === "APPROVED" ? "ok" : item.status === "AWAITING_APPROVAL" ? "warn" : "info"} />{item.status !== "AWAITING_APPROVAL" ? <Button size="sm" variant="ghost" loading={busy} onClick={() => void requestApproval(item)}>Request publish review</Button> : null}</div></div>)}</div> : <EmptyState icon={<Icon.book size={18} />} title="No content drafts" body="Save a draft first, then request a parameter-bound review when it is ready." />}</CardBody></Card>
  </div>;
}
