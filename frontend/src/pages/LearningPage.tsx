import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type LearningAssessment, type LearningPlan, type LearningRevision, type LearningSkill } from "../api";
import { useAppData } from "../data/store";
import { Banner, Button, Card, CardBody, CardHead, EmptyState, Field } from "../components/ui";

export function LearningPage() {
  const { projects, tasks, refresh } = useAppData();
  const [projectId, setProjectId] = useState("");
  const [skills, setSkills] = useState<LearningSkill[]>([]);
  const [plans, setPlans] = useState<LearningPlan[]>([]);
  const [revisions, setRevisions] = useState<LearningRevision[]>([]);
  const [assessments, setAssessments] = useState<LearningAssessment[]>([]);
  const [skillName, setSkillName] = useState("");
  const [planTitle, setPlanTitle] = useState("");
  const [objective, setObjective] = useState("");
  const [selectedStepPlan, setSelectedStepPlan] = useState("");
  const [selectedRevisionPlan, setSelectedRevisionPlan] = useState("");
  const [stepTitle, setStepTitle] = useState("");
  const [stepResource, setStepResource] = useState("");
  const [selectedSkill, setSelectedSkill] = useState("");
  const [revisionTitle, setRevisionTitle] = useState("");
  const [revisionDue, setRevisionDue] = useState("");
  const [assessmentPlan, setAssessmentPlan] = useState("");
  const [assessmentTask, setAssessmentTask] = useState("");
  const [assessmentScore, setAssessmentScore] = useState("50");
  const [assessmentSummary, setAssessmentSummary] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [nextSkills, nextPlans, nextRevisions, nextAssessments] = await Promise.all([
        api.skills(projectId || undefined),
        api.learningPlans(projectId || undefined),
        api.learningRevisions(projectId || undefined),
        api.learningAssessments(projectId || undefined),
      ]);
      const detailed = await Promise.all(nextPlans.map((plan) => api.learningPlan(plan.id)));
      setSkills(nextSkills);
      setPlans(detailed);
      setRevisions(nextRevisions);
      setAssessments(nextAssessments);
      setSelectedSkill((value) => nextSkills.some((skill) => skill.id === value) ? value : nextSkills[0]?.id ?? "");
      setError(null);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Learning data could not be loaded.");
    }
  }, [projectId]);

  useEffect(() => {
    if (!projectId && projects[0]) setProjectId(projects[0].id);
  }, [projects, projectId]);
  useEffect(() => { void load(); }, [load]);

  const run = async (operation: () => Promise<unknown>, success: () => void) => {
    setBusy(true);
    setError(null);
    try {
      await operation();
      success();
      await load();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "The learning change could not be saved.");
    } finally {
      setBusy(false);
    }
  };

  const saveSkill = () => run(
    () => api.createSkill({ name: skillName, project_id: projectId || null, level: 0, notes: "" }),
    () => setSkillName(""),
  );
  const savePlan = () => run(
    async () => {
      const plan = await api.createLearningPlan({ title: planTitle, objective, project_id: projectId || null });
      setSelectedStepPlan(plan.id);
    },
    () => { setPlanTitle(""); setObjective(""); },
  );
  const addStep = () => {
    if (!selectedStepPlan) return;
    return run(
      () => api.addLearningStep(selectedStepPlan, stepTitle, { resource_url: stepResource.trim() || undefined }),
      () => { setStepTitle(""); setStepResource(""); },
    );
  };
  const completeStep = (stepId: string) => run(() => api.updateLearningStep(stepId, "COMPLETED"), () => undefined);
  const createRevision = () => {
    if (!selectedSkill) return;
    return run(
      () => api.createLearningRevision({ skill_id: selectedSkill, plan_id: selectedRevisionPlan || undefined, title: revisionTitle, due_at: revisionDue }),
      () => { setRevisionTitle(""); setRevisionDue(""); },
    );
  };
  const closeRevision = (revision: LearningRevision, status: "COMPLETED" | "SKIPPED") =>
    run(() => api.updateLearningRevision(revision.id, status), () => undefined);
  const createAssessment = () => {
    if (!selectedSkill) return;
    return run(
      () => api.createLearningAssessment({ skill_id: selectedSkill, plan_id: assessmentPlan || undefined, task_id: assessmentTask || undefined, score: Number(assessmentScore), summary: assessmentSummary }),
      () => { setAssessmentSummary(""); setAssessmentTask(""); },
    );
  };
  const scheduleSpacedReview = (assessment: LearningAssessment) =>
    run(() => api.scheduleLearningReview(assessment.id), () => undefined);

  const scopedPlans = plans.filter((plan) => !plan.skill_id || plan.skill_id === selectedSkill);
  const completedTasks = tasks.filter((task) => task.status === "COMPLETED" && (!projectId || task.project_id === projectId));

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <div className="eyebrow">M12 / PERSONAL PROGRESS</div>
          <h1>Learning</h1>
          <p className="text-sm text-muted">Plan focused practice, schedule recall, and record evidence from completed work.</p>
        </div>
        <label className="field">
          <span className="field-label">Project scope</span>
          <select className="input" value={projectId} onChange={(event) => setProjectId(event.target.value)}>
            <option value="">Personal</option>
            {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
          </select>
        </label>
      </header>

      {error ? <Banner tone="danger" title="Learning request failed">{error}</Banner> : null}

      <div className="grid grid-2">
        <Card>
          <CardHead title="Skills" subtitle="Levels are user-managed; assessments are stored as evidence." />
          <CardBody>
            <div className="row">
              <input className="input" aria-label="New skill" placeholder="e.g. Rust" value={skillName} onChange={(event) => setSkillName(event.target.value)} maxLength={120} />
              <Button variant="primary" loading={busy} disabled={!skillName.trim()} onClick={() => void saveSkill()}>Add skill</Button>
            </div>
            <div className="list" style={{ marginTop: 12 }}>
              {skills.map((skill) => <div className="list-item" key={skill.id}>
                <div className="list-item-main"><div className="list-item-title">{skill.name}</div><div className="text-xs text-muted">Level {skill.level} / 5 · {assessments.filter((assessment) => assessment.skill_id === skill.id).length} assessments</div></div>
                <button type="button" className="button button-quiet button-sm" aria-pressed={selectedSkill === skill.id} onClick={() => setSelectedSkill(skill.id)}>Track</button>
              </div>)}
              {skills.length === 0 ? <EmptyState title="No skills recorded" body="Add a skill to create revision reminders and assessments." /> : null}
            </div>
          </CardBody>
        </Card>

        <Card>
          <CardHead title="Learning plan" subtitle="Create a goal and break it into checkable practice steps." />
          <CardBody>
            <div className="stack">
              <Field label="Title"><input className="input" value={planTitle} onChange={(event) => setPlanTitle(event.target.value)} maxLength={200} /></Field>
              <Field label="Objective"><textarea className="input" rows={2} value={objective} onChange={(event) => setObjective(event.target.value)} maxLength={4000} /></Field>
              <Button variant="primary" loading={busy} disabled={!planTitle.trim() || !objective.trim()} onClick={() => void savePlan()}>Save plan</Button>
            </div>
          </CardBody>
        </Card>

        <Card style={{ gridColumn: "1 / -1" }}>
          <CardHead title="Plans & practice" subtitle="Resource URLs are user-supplied and are not checked for price or quality." />
          <CardBody>
            {plans.map((plan) => <section key={plan.id} className="list-item" style={{ alignItems: "flex-start" }}>
              <div className="list-item-main">
                <div className="list-item-title">{plan.title}</div>
                <div className="text-xs text-muted">{plan.objective}</div>
                {plan.progress ? <div className="text-xs text-muted">{plan.progress.steps.COMPLETED}/{plan.progress.steps.total} steps complete · {plan.progress.steps.completion_percent}% · {plan.progress.assessments.total} assessments{plan.progress.assessments.latest_score !== null ? ` · latest ${plan.progress.assessments.latest_score}/100` : ""}{plan.progress.reviews.next_due_at ? ` · next review ${plan.progress.reviews.next_due_at}` : ""}</div> : null}
                <div className="list" style={{ marginTop: 8 }}>
              {(plan.steps ?? []).map((step) => <div className="list-item" key={step.id}>
                    <div className="list-item-main">{step.title}<div className="text-xs text-muted">{step.status}{step.due_at ? ` · due ${step.due_at}` : ""}</div>
                      {step.resource_url ? <a className="text-xs" href={step.resource_url} target="_blank" rel="noreferrer">Open user-supplied resource</a> : null}
                      {step.task_id ? <div className="text-xs text-muted">Linked task {step.task_id}</div> : null}
                    </div>
                    <div className="row">
                      {plan.project_id && !step.task_id ? <Button size="sm" disabled={busy} onClick={() => void run(async () => { await api.createTaskFromLearningStep(step.id); await refresh(); }, () => undefined)}>Create task</Button> : null}
                      {step.status !== "COMPLETED" ? <Button size="sm" disabled={busy} onClick={() => void completeStep(step.id)}>Complete</Button> : null}
                    </div>
                  </div>)}
                </div>
              </div>
            </section>)}
            {plans.length === 0 ? <EmptyState title="No learning plans yet" body="Save a goal, then add practical steps." /> : null}
            <div className="stack" style={{ marginTop: 12 }}>
              <div className="row">
                <select className="input" aria-label="Choose a plan for a step" value={selectedStepPlan} onChange={(event) => setSelectedStepPlan(event.target.value)}>
                  <option value="">Choose plan</option>{plans.map((plan) => <option key={plan.id} value={plan.id}>{plan.title}</option>)}
                </select>
                <input className="input" aria-label="New learning step" placeholder="New practice step" value={stepTitle} onChange={(event) => setStepTitle(event.target.value)} maxLength={200} />
                <Button disabled={busy || !selectedStepPlan || !stepTitle.trim()} onClick={() => void addStep()}>Add step</Button>
              </div>
                <Field label="Resource URL" hint="Optional HTTPS link you already trust; the app does not discover or verify external courses.">
                <input className="input" type="url" value={stepResource} onChange={(event) => setStepResource(event.target.value)} placeholder="https://…" maxLength={2048} />
              </Field>
            </div>
          </CardBody>
        </Card>

        <Card>
          <CardHead title="Revision schedule" subtitle="A future review date also schedules a local 09:00 reminder; completing or skipping it cancels that reminder." />
          <CardBody>
            <div className="stack">
              <Field label="Skill"><select className="input" value={selectedSkill} onChange={(event) => setSelectedSkill(event.target.value)}><option value="">Choose skill</option>{skills.map((skill) => <option key={skill.id} value={skill.id}>{skill.name}</option>)}</select></Field>
              <Field label="Plan (optional)"><select className="input" value={selectedRevisionPlan} onChange={(event) => setSelectedRevisionPlan(event.target.value)}><option value="">No plan link</option>{scopedPlans.map((plan) => <option key={plan.id} value={plan.id}>{plan.title}</option>)}</select></Field>
              <Field label="Review topic"><input className="input" value={revisionTitle} onChange={(event) => setRevisionTitle(event.target.value)} maxLength={200} /></Field>
              <Field label="Review date" hint="Reminder time uses this device's local time zone. Delivery needs the Developer OS backend running."><input className="input" type="date" value={revisionDue} onChange={(event) => setRevisionDue(event.target.value)} /></Field>
              <Button disabled={busy || !selectedSkill || !revisionTitle.trim() || !revisionDue} onClick={() => void createRevision()}>Schedule review</Button>
            </div>
            <div className="list" style={{ marginTop: 12 }}>
              {revisions.map((revision) => <div className="list-item" key={revision.id}><div className="list-item-main"><div className="list-item-title">{revision.title}</div><div className="text-xs text-muted">{revision.skill_name} · {revision.due_at} · {revision.status}{revision.reminder_id ? " · reminder scheduled" : ""}</div></div>{revision.status === "SCHEDULED" ? <div className="row"><Button size="sm" disabled={busy} onClick={() => void closeRevision(revision, "COMPLETED")}>Done</Button><Button size="sm" variant="ghost" disabled={busy} onClick={() => void closeRevision(revision, "SKIPPED")}>Skip</Button></div> : null}</div>)}
              {revisions.length === 0 ? <div className="text-xs text-muted">No revisions scheduled.</div> : null}
            </div>
          </CardBody>
        </Card>

        <Card>
          <CardHead title="Skill assessment" subtitle="Record a self-assessment, then schedule an evidence-based recall review." />
          <CardBody>
            <div className="stack">
              <Field label="Skill"><select className="input" value={selectedSkill} onChange={(event) => setSelectedSkill(event.target.value)}><option value="">Choose skill</option>{skills.map((skill) => <option key={skill.id} value={skill.id}>{skill.name}</option>)}</select></Field>
              <Field label="Plan (optional)"><select className="input" value={assessmentPlan} onChange={(event) => setAssessmentPlan(event.target.value)}><option value="">No plan link</option>{scopedPlans.map((plan) => <option key={plan.id} value={plan.id}>{plan.title}</option>)}</select></Field>
              <Field label="Completed task evidence (optional)"><select className="input" value={assessmentTask} onChange={(event) => setAssessmentTask(event.target.value)}><option value="">No task linked</option>{completedTasks.map((task) => <option key={task.id} value={task.id}>{task.title}</option>)}</select></Field>
              <Field label="Score (0–100)"><input className="input" type="number" min={0} max={100} value={assessmentScore} onChange={(event) => setAssessmentScore(event.target.value)} /></Field>
              <Field label="Evidence and reflection"><textarea className="input" rows={3} value={assessmentSummary} onChange={(event) => setAssessmentSummary(event.target.value)} maxLength={4000} /></Field>
              <Button disabled={busy || !selectedSkill || !assessmentSummary.trim()} onClick={() => void createAssessment()}>Record assessment</Button>
            </div>
            <p className="text-xs text-muted" style={{ marginTop: 12 }}>
              Spaced reviews use SM-2 intervals. Scores map to recall quality 0–5 (0–34, 35–49, 50–64, 65–79, 80–89, 90–100); quality below 3 resets the interval to one day. Close an open review before scheduling another for the same skill.
            </p>
            <div className="list" style={{ marginTop: 12 }}>
              {assessments.slice(0, 8).map((assessment) => <div className="list-item" key={assessment.id}>
                <div className="list-item-main">
                  <div className="list-item-title">{assessment.skill_name} · {assessment.score}/100</div>
                  <div className="text-xs text-muted">{assessment.summary}{assessment.task_title ? ` · evidence: ${assessment.task_title}` : ""}</div>
                  <div className="text-xs text-muted">{assessment.assessed_at.slice(0, 10)}{assessment.is_latest ? " · latest evidence" : " · superseded"}</div>
                </div>
                {assessment.revision_id ? <span className="text-xs text-muted">Review {assessment.review_status?.toLowerCase()} · due {assessment.review_due_at}</span> : assessment.is_latest ? <Button size="sm" disabled={busy} onClick={() => void scheduleSpacedReview(assessment)}>Schedule spaced review</Button> : <span className="text-xs text-muted">Newer assessment exists</span>}
              </div>)}
              {assessments.length === 0 ? <div className="text-xs text-muted">No assessments recorded.</div> : null}
            </div>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
