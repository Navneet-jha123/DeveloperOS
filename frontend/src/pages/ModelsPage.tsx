import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api, type ModelCatalog, type ModelInfo } from "../api";
import { useAppData } from "../data/store";
import { agoEpoch, plural, shortId } from "../lib/format";
import { Icon } from "../components/Icons";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState } from "../components/ui";

export function ModelsPage() {
  const { sessions, status, refresh, busy, loaded } = useAppData();
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [savingSession, setSavingSession] = useState<string | null>(null);
  const [pending, setPending] = useState<Record<string, string>>({});
  const load = useCallback(async () => {
    try { setCatalog(await api.modelCatalog()); setError(null); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "OpenCode's model catalogue could not be loaded."); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const models = useMemo(() => catalog?.providers.flatMap((provider) => provider.models.map((model) => ({ provider, model }))) ?? [], [catalog]);
  const selectModel = async (sessionId: string) => {
    const selection = pending[sessionId];
    if (!selection) return;
    const [providerId, modelId] = selection.split("::");
    setSavingSession(sessionId); setError(null); setNotice(null);
    try {
      await api.switchSessionModel(sessionId, providerId, modelId);
      setNotice(`Model changed for session ${shortId(sessionId)}. It applies to the next model call.`);
      await Promise.all([load(), refresh()]);
    } catch (cause) { setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause)); }
    finally { setSavingSession(null); }
  };
  const modelKey = (model: ModelInfo) => `${model.id}`;

  return <div className="page">
    <header className="page-head"><div><div className="eyebrow">M03 / LIVE OPENCODE CATALOGUE</div><h1>Models & Providers</h1><p className="text-sm text-muted">Inventory comes from the running OpenCode service. Credentials and provider settings are never returned to this dashboard.</p></div><Button size="sm" variant="ghost" onClick={() => void load()} loading={busy}>Refresh catalogue</Button></header>
    {status && !status.opencode.available ? <Banner tone="warn" title="OpenCode is not reachable">Model availability cannot be checked while the local service is offline.</Banner> : null}
    {error ? <Banner tone="danger" title="Catalogue or model selection failed">{error}</Banner> : null}
    {notice ? <Banner tone="ok" title="Session model updated">{notice}</Banner> : null}
    {!catalog && !error ? <Card><CardBody><EmptyState icon={<Icon.models size={18}/>} title="Loading OpenCode catalogue" body="Waiting for the authenticated local service."/></CardBody></Card> : null}
    {catalog ? <>
      <div className="grid grid-3">
        <Card><CardHead title="Providers" icon={<Icon.models size={15}/>} /><CardBody><div className="metric-value">{catalog.providers.length}</div><div className="text-xs text-muted">reported in current OpenCode snapshot</div></CardBody></Card>
        <Card><CardHead title="Models" icon={<Icon.layers size={15}/>} /><CardBody><div className="metric-value">{models.filter(({model}) => model.enabled).length}</div><div className="text-xs text-muted">enabled catalogue entries</div></CardBody></Card>
        <Card><CardHead title="Default model" icon={<Icon.activity size={15}/>} /><CardBody><div className="mono text-sm">{catalog.default.providerID && catalog.default.modelID ? `${catalog.default.providerID}/${catalog.default.modelID}` : "Not reported"}</div><div className="text-xs text-muted">resolved by OpenCode</div></CardBody></Card>
      </div>
      {catalog.providers.length === 0 ? <Card><CardBody><EmptyState icon={<Icon.models size={18}/>} title="No active providers" body="Connect or configure a provider in OpenCode, then refresh this snapshot."/></CardBody></Card> : <div className="grid grid-2 stagger">{catalog.providers.map((provider) => <Card key={provider.id}><CardHead title={provider.name} subtitle={`${provider.models.length} ${plural(provider.models.length, "model")}`} icon={<Icon.models size={15}/>} actions={<Badge value={provider.connected ? "CONNECTED" : provider.activation.toUpperCase()} tone={provider.connected ? "ok" : "info"}/>} /><CardBody><p className="text-xs text-muted">Provider is listed by OpenCode. The catalogue is not an inference health check.</p><div className="list">{provider.models.map((model) => <div className="list-item" key={model.id}><div className="list-item-main"><div className="list-item-title">{model.name}</div><div className="list-item-meta mono">{provider.id}/{model.id} · {model.context_limit ? `${model.context_limit.toLocaleString()} context` : "context limit unknown"}</div><div className="list-item-meta">{model.capabilities.tools ? "Tool use" : "No tool capability reported"} · {model.capabilities.input.join(", ") || "input unknown"}</div></div><Badge value={model.enabled ? model.status.toUpperCase() : "DISABLED"} tone={model.enabled ? "ok" : "idle"}/></div>)}</div></CardBody></Card>)}</div>}
      <Card><CardHead title="Change a session model" subtitle="OpenCode applies the selection on that session's next model call." icon={<Icon.activity size={15}/>} /><CardBody>{sessions.length === 0 ? <EmptyState title={!loaded ? "Loading sessions" : "No sessions available"} body="Create an OpenCode session from the Controller before changing its model."/> : <div className="list">{sessions.map((session) => { const current = `${session.model_provider ?? ""}::${session.model_id ?? ""}`; const value = pending[session.id] ?? current; return <div className="list-item" key={session.id}><div className="list-item-main"><div className="list-item-title">{session.title}</div><div className="list-item-meta">{session.model_provider && session.model_id ? `${session.model_provider}/${session.model_id}` : "Model not reported"} · updated {agoEpoch(session.updated_at)}</div></div><select className="input" aria-label={`Model for ${session.title}`} value={value} onChange={(event) => setPending((old) => ({...old, [session.id]: event.target.value}))}><option value={current} disabled={!current}>Current model</option>{models.filter(({model}) => model.enabled).map(({provider, model}) => <option key={`${provider.id}/${modelKey(model)}`} value={`${provider.id}::${model.id}`}>{provider.name} / {model.name}</option>)}</select><Button size="sm" variant="primary" loading={savingSession === session.id} disabled={!value || value === current || savingSession !== null} onClick={() => void selectModel(session.id)}>Apply</Button></div>; })}</div>}</CardBody></Card>
      <div className="text-xs text-muted">Catalog source: {catalog.source} · refreshed {new Date(catalog.checked_at).toLocaleTimeString()} · last observed session {sessions[0] ? agoEpoch(sessions[0].updated_at) : "never"}</div>
    </> : null}
  </div>;
}