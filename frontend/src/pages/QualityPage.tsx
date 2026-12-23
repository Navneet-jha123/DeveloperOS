import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type QualityProfile, type QualityReport, type QualityRun } from "../api";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState } from "../components/ui";
import { Icon } from "../components/Icons";

export function QualityPage() {
  const [profiles, setProfiles] = useState<QualityProfile[]>([]);
  const [runs, setRuns] = useState<QualityRun[]>([]);
  const [report, setReport] = useState<QualityReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState<string | null>(null);
  const [selected, setSelected] = useState<QualityRun | null>(null);
  const load = useCallback(async () => {
    try { const [profileList, runPage, readiness] = await Promise.all([api.qualityProfiles(), api.qualityRuns(), api.qualityReport()]); setProfiles(profileList); setRuns(runPage.items); setReport(readiness); setError(null); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Quality centre data could not be loaded."); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const run = async (profile: string) => {
    setRunning(profile); setError(null); setSelected(null);
    try { const result = await api.startQualityRun(profile); setSelected(result); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause)); await load(); }
    finally { setRunning(null); }
  };
  return <div className="page">
    <header className="page-head"><div><div className="eyebrow">M05 / LOCAL QUALITY GATES</div><h1>Testing & Quality</h1><p className="text-sm text-muted">Run only the built-in local checks. Build files go to the private runtime temp folder, not the project repository.</p></div><Button size="sm" variant="ghost" onClick={() => void load()}>Refresh history</Button></header>
    {error ? <Banner tone="danger" title="Quality check request failed">{error}</Banner> : null}
    {report ? <Card><CardHead title={report.ready ? "Release checks ready" : "Release checks incomplete"} subtitle={`Based on ${report.basis} · ${report.generated_at}`} actions={<Badge value={report.ready ? "READY" : "NOT READY"} tone={report.ready ? "ok" : "warn"} />} /><CardBody><div className="list">{report.checks.map((check) => <div className="list-item" key={check.profile}><span className="list-item-main"><span className="list-item-title">{check.label}</span><span className="list-item-meta">{check.started_at ?? "No result yet"}</span></span><Badge value={check.status} tone={check.status === "PASSED" ? "ok" : check.status === "FAILED" ? "danger" : "warn"} /></div>)}</div></CardBody></Card> : null}
    <div className="grid grid-3">{profiles.map((profile) => <Card key={profile.id}><CardHead title={profile.label} icon={<Icon.activity size={15}/>} /><CardBody><Button variant="primary" block loading={running === profile.id} disabled={running !== null} onClick={() => void run(profile.id)}>Run check</Button></CardBody></Card>)}</div>
    {selected ? <Card><CardHead title={selected.command_label} subtitle={`${selected.status} · ${(selected.duration_ms / 1000).toFixed(1)}s`} actions={<Badge value={selected.status} tone={selected.status === "PASSED" ? "ok" : selected.status === "FAILED" ? "danger" : "warn"}/>} /><CardBody><section role="status" aria-live="polite"><p className="text-sm"><strong>{selected.diagnostics.summary}</strong></p><p className="text-xs text-muted">Run comparison: {selected.comparison.change.replaceAll("_", " ")}{selected.comparison.previous_status ? ` · previous ${selected.comparison.previous_status}` : " · no earlier run for this profile"}</p>{selected.diagnostics.findings.length ? <ul className="text-xs">{selected.diagnostics.findings.map((finding, index) => <li className="mono" key={`${index}-${finding}`}>{finding}</li>)}</ul> : null}{selected.diagnostics.next_step ? <p className="text-xs text-muted">{selected.diagnostics.next_step}</p> : null}<p className="text-xs text-muted">Findings are extracted from this run’s saved output; no automatic cause or fix is generated.</p></section><pre className="mono text-xs" style={{ maxHeight: 360, overflow: "auto", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{selected.output_text || "No output returned."}</pre></CardBody></Card> : null}
    <Card><CardHead title="Run history" subtitle="Persisted locally; each run is compared with the prior run of the same profile." icon={<Icon.terminal size={15}/>} /><CardBody>{runs.length ? <div className="list">{runs.map((item) => <button type="button" className="list-item" key={item.id} onClick={() => setSelected(item)} style={{ width: "100%", textAlign: "left", cursor: "pointer" }}><span className="list-item-main"><span className="list-item-title">{item.command_label}</span><span className="list-item-meta mono">{item.started_at} · {(item.duration_ms / 1000).toFixed(1)}s · exit {item.exit_code ?? "—"}</span></span><span className="row"><Badge value={item.comparison.change.replaceAll("_", " ")} tone={item.comparison.change === "REGRESSION" ? "danger" : item.comparison.change === "RECOVERED" ? "ok" : item.comparison.change === "CONTINUING_FAILURE" ? "warn" : "info"}/><Badge value={item.status} tone={item.status === "PASSED" ? "ok" : item.status === "FAILED" ? "danger" : item.status === "RUNNING" ? "info" : "warn"}/></span></button>)}</div> : <EmptyState icon={<Icon.check size={18}/>} title="No quality runs yet" body="Start a local test, lint or production-build check to create the first verified record."/>}</CardBody></Card>
  </div>;
}
