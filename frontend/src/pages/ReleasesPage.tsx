import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type QualityReport, type ReleaseRecord } from "../api";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState, Field } from "../components/ui";
import { Icon } from "../components/Icons";

export function ReleasesPage() {
  const [items, setItems] = useState<ReleaseRecord[]>([]);
  const [report, setReport] = useState<QualityReport | null>(null);
  const [version, setVersion] = useState("");
  const [selected, setSelected] = useState<ReleaseRecord | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      const [history, readiness] = await Promise.all([api.releases(), api.qualityReport()]);
      setItems(history.items); setReport(readiness); setError(null);
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Release data could not be loaded."); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const build = async () => {
    setBusy(true); setError(null); setSelected(null);
    try { const result = await api.createRelease(version.trim() || undefined); setSelected(result); setVersion(""); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause)); await load(); }
    finally { setBusy(false); }
  };
  const inspect = async (item: ReleaseRecord) => {
    try { setSelected(await api.release(item.id)); setError(null); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Release detail unavailable."); }
  };
  const download = async (item: ReleaseRecord) => {
    try {
      const blob = await api.releaseArtifact(item.id);
      const url = URL.createObjectURL(blob); const anchor = document.createElement("a");
      anchor.href = url; anchor.download = `developer-os-${item.version}.zip`; anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Artifact download failed."); }
  };
  return <div className="page">
    <header className="page-head"><div><div className="eyebrow">M07 / LOCAL BUILD & RELEASE</div><h1>Build & Releases</h1><p className="text-sm text-muted">Package the web client locally after all required quality checks pass. Artifacts remain on this device; no external publishing is configured.</p></div><Button size="sm" variant="ghost" onClick={() => void load()}>Refresh</Button></header>
    {error ? <Banner tone="danger" title="Release request failed">{error}</Banner> : null}
    <div className="grid grid-2">
      <Card><CardHead title="Release gate" icon={<Icon.shield size={15} />} actions={report ? <Badge value={report.ready ? "READY" : "BLOCKED"} tone={report.ready ? "ok" : "warn"} /> : null} /><CardBody>
        {report ? <><p className="text-xs text-muted">Every latest local quality profile must pass.</p><div className="list" style={{ marginTop: 12 }}>{report.checks.map((check) => <div className="list-item" key={check.profile}><span className="list-item-title">{check.label}</span><Badge value={check.status} tone={check.status === "PASSED" ? "ok" : check.status === "FAILED" ? "danger" : "warn"} /></div>)}</div></> : <p className="text-sm text-muted">Checking quality readiness…</p>}
      </CardBody></Card>
      <Card><CardHead title="Create local package" icon={<Icon.terminal size={15} />} /><CardBody><div className="stack"><Field label="Version label" hint="Optional. Leave blank to generate a timestamped local version."><input className="input" value={version} onChange={(event) => setVersion(event.target.value)} maxLength={40} placeholder="e.g. 1.2.0" /></Field><Button variant="primary" loading={busy} disabled={!report?.ready || busy || Boolean(version.trim() && !/^[A-Za-z0-9][A-Za-z0-9._+-]{0,39}$/.test(version.trim()))} onClick={() => void build()}>Build & package</Button></div></CardBody></Card>
    </div>
    {selected ? <Card><CardHead title={`Release ${selected.version}`} subtitle={`${selected.status} · ${selected.sha256 ?? "No artifact hash"}`} actions={<Badge value={selected.status} tone={selected.status === "BUILT" ? "ok" : selected.status === "FAILED" ? "danger" : "warn"} />} /><CardBody><p className="text-sm text-muted">{selected.rollback_note}</p>{selected.output_text ? <pre className="mono text-xs" style={{ marginTop: 12, maxHeight: 240, overflow: "auto", whiteSpace: "pre-wrap" }}>{selected.output_text}</pre> : null}</CardBody></Card> : null}
    <Card><CardHead title="Release history" subtitle="Artifacts and their checksums are retained in the local runtime folder." icon={<Icon.database size={15} />} /><CardBody>{items.length ? <div className="list">{items.map((item) => <div className="list-item" key={item.id}><button type="button" className="list-item-main" onClick={() => void inspect(item)} style={{ border: 0, background: "transparent", color: "inherit", textAlign: "left", cursor: "pointer" }}><span className="list-item-title">{item.version}</span><span className="list-item-meta mono">{item.started_at} · {item.sha256 ?? "no checksum"}</span></button><Badge value={item.status} tone={item.status === "BUILT" ? "ok" : item.status === "FAILED" ? "danger" : "warn"} />{item.artifact_available ? <Button size="sm" variant="ghost" onClick={() => void download(item)}>Download</Button> : null}</div>)}</div> : <EmptyState icon={<Icon.database size={18} />} title="No releases yet" body="Run the required quality checks, then create a local versioned package." />}</CardBody></Card>
  </div>;
}
