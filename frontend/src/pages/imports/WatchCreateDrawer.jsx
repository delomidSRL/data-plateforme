import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Drawer } from "../../components/ui/Drawer.jsx";
import { Field, Input } from "../../components/ui/Input.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Icon } from "../../components/icons.jsx";
import * as sourcesApi from "../../api/sources.js";
import * as fileWatchApi from "../../api/fileWatch.js";

const CADENCE_PRESETS = [
  { value: 60, label: "1 min" },
  { value: 300, label: "5 min" },
  { value: 900, label: "15 min" },
  { value: 3600, label: "1 h" },
];

export default function WatchCreateDrawer({ fileImport, onClose, onCreated }) {
  const { t } = useTranslation();
  const [minioSources, setMinioSources] = useState([]);
  const [name, setName] = useState(t("watches.drawer.defaultName", { name: fileImport.name }));
  // §7 extension — un import en write_mode="create" ne peut être rejoué qu'une fois (la table
  // existe déjà au 2e passage) ; une surveillance en déclenche par nature plusieurs, donc on le
  // bascule durablement vers append/replace dès la création de la surveillance, au lieu de
  // bloquer purement et simplement (même rationale que force_write_mode, run-preflight). Dans
  // tous les autres cas, ce mode reste figé sur celui déjà en place (lecture seule plus bas).
  const [writeMode, setWriteMode] = useState(fileImport.write_mode === "create" ? "append" : fileImport.write_mode);
  const [transport, setTransport] = useState("minio");
  const [sourceId, setSourceId] = useState("");
  const [bucket, setBucket] = useState("");
  const [prefix, setPrefix] = useState("");
  const [localPath, setLocalPath] = useState("");
  const [pattern, setPattern] = useState("");
  const [patternType, setPatternType] = useState("glob");
  const [pollIntervalSeconds, setPollIntervalSeconds] = useState(300);
  const [postProcess, setPostProcess] = useState("record_only");
  const [doneTarget, setDoneTarget] = useState("");
  const [triggerPipelineRun, setTriggerPipelineRun] = useState(false);
  const [relaunchTargetKind, setRelaunchTargetKind] = useState("project");
  const [relaunchFlowId, setRelaunchFlowId] = useState("");
  const [relaunchDomainId, setRelaunchDomainId] = useState("");
  const [relaunchAllowProd, setRelaunchAllowProd] = useState(false);
  const [targetOptions, setTargetOptions] = useState({ project: null, flows: [], domains: [] });
  const [completeness, setCompleteness] = useState("stable_size");
  const [stableDelay, setStableDelay] = useState(30);
  const [controlSuffix, setControlSuffix] = useState(".done");
  const [slaEnabled, setSlaEnabled] = useState(false);
  const [slaMode, setSlaMode] = useState("daily"); // daily | custom
  const [dailyTime, setDailyTime] = useState("08:00");
  const [customCron, setCustomCron] = useState("");
  const [graceMinutes, setGraceMinutes] = useState(30);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [testing, setTesting] = useState(false);
  const [testResults, setTestResults] = useState(null);

  useEffect(() => { sourcesApi.listSources().then((all) => setMinioSources(all.filter((s) => s.type === "minio"))); }, []);
  useEffect(() => { fileWatchApi.resolveWatchTarget(fileImport.id).then(setTargetOptions).catch(() => {}); }, [fileImport.id]);

  const location = transport === "minio" ? { source_id: sourceId, bucket, prefix } : { path: localPath };
  const relaunchTargetValid = !triggerPipelineRun || relaunchTargetKind === "project"
    || (relaunchTargetKind === "flow" && relaunchFlowId) || (relaunchTargetKind === "domain" && relaunchDomainId);
  const valid = name.trim() && pattern.trim() && (transport === "minio" ? sourceId && bucket : localPath.trim())
    && (!slaEnabled || slaMode === "daily" || customCron.trim()) && relaunchTargetValid;

  const effectiveCron = () => {
    if (!slaEnabled) return null;
    if (slaMode === "daily") {
      const [h, m] = dailyTime.split(":").map(Number);
      return `${m} ${h} * * *`;
    }
    return customCron.trim();
  };

  const draft = () => ({
    transport, location, pattern, pattern_type: patternType,
    completeness_strategy: completeness, stable_size_delay_seconds: stableDelay, control_file_suffix: controlSuffix,
  });

  const runTest = async () => {
    setTesting(true);
    setError("");
    setTestResults(null);
    try {
      const out = await fileWatchApi.testWatchDraft(draft());
      setTestResults(out.candidates);
    } catch (err) {
      setError(err.message || t("watches.drawer.testFailed"));
    } finally {
      setTesting(false);
    }
  };

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const created = await fileWatchApi.createWatch({
        name: name.trim(), file_import_id: fileImport.id, write_mode: writeMode,
        transport, location, pattern, pattern_type: patternType,
        poll_interval_seconds: pollIntervalSeconds,
        completeness_strategy: completeness, stable_size_delay_seconds: stableDelay, control_file_suffix: controlSuffix,
        post_process: postProcess, done_target: postProcess === "move" ? doneTarget.trim() || null : null,
        arrival_cron: effectiveCron(), arrival_grace_minutes: slaEnabled ? graceMinutes : null,
        trigger_pipeline_run: triggerPipelineRun,
        relaunch_target_kind: relaunchTargetKind,
        relaunch_flow_id: relaunchTargetKind === "flow" ? Number(relaunchFlowId) : null,
        relaunch_domain_id: relaunchTargetKind === "domain" ? Number(relaunchDomainId) : null,
        relaunch_allow_prod: relaunchTargetKind === "domain" ? relaunchAllowProd : false,
      });
      onCreated(created);
    } catch (err) {
      setError(err.message || t("watches.drawer.createFailed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Drawer title={t("watches.drawer.title")} description={t("watches.drawer.description", { target: `${fileImport.target_schema}.${fileImport.target_table}` })} onClose={onClose}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}

      <Field label={t("watches.drawer.name")}>
        <Input value={name} onChange={(e) => setName(e.target.value)} />
      </Field>

      <Field label={t("watches.drawer.transport")}>
        <div className="seg">
          <button type="button" className={"seg-opt" + (transport === "minio" ? " selected" : "")} onClick={() => setTransport("minio")}>
            <div className="seg-role">{transport === "minio" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}MinIO</div>
          </button>
          <button type="button" className={"seg-opt" + (transport === "local" ? " selected" : "")} onClick={() => setTransport("local")}>
            <div className="seg-role">{transport === "local" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.localTransport")}</div>
          </button>
        </div>
      </Field>

      {transport === "minio" ? (
        <>
          <Field label={t("watches.drawer.source")}>
            <select className="input" value={sourceId} onChange={(e) => setSourceId(e.target.value)}>
              <option value="">{t("imports.wizard.chooseSource")}</option>
              {minioSources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </Field>
          <div style={{ display: "flex", gap: 12 }}>
            <div style={{ flex: 1 }}>
              <Field label={t("watches.drawer.bucket")}>
                <Input value={bucket} onChange={(e) => setBucket(e.target.value)} placeholder="incoming" />
              </Field>
            </div>
            <div style={{ flex: 1 }}>
              <Field label={t("watches.drawer.prefix")}>
                <Input value={prefix} onChange={(e) => setPrefix(e.target.value)} placeholder="admissions/" />
              </Field>
            </div>
          </div>
        </>
      ) : (
        <Field label={t("watches.drawer.localPath")}>
          <Input value={localPath} onChange={(e) => setLocalPath(e.target.value)} placeholder="/data/incoming/admissions" style={{ fontFamily: "var(--font-m)" }} />
          <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>{t("watches.drawer.localPathHint")}</div>
        </Field>
      )}

      <Field label={t("watches.drawer.pattern")}>
        <div style={{ display: "flex", gap: 8 }}>
          <Input value={pattern} onChange={(e) => setPattern(e.target.value)} placeholder="admissions_*.csv" style={{ fontFamily: "var(--font-m)", flex: 1 }} />
          <select className="input" style={{ width: 110 }} value={patternType} onChange={(e) => setPatternType(e.target.value)}>
            <option value="glob">glob</option>
            <option value="regex">regex</option>
          </select>
        </div>
      </Field>

      <Field label={t("watches.drawer.cadence")}>
        <div className="seg" style={{ flexWrap: "wrap" }}>
          {CADENCE_PRESETS.map((p) => (
            <button key={p.value} type="button" className={"seg-opt" + (pollIntervalSeconds === p.value ? " selected" : "")} style={{ flex: "1 1 22%" }} onClick={() => setPollIntervalSeconds(p.value)}>
              <div className="seg-role">{pollIntervalSeconds === p.value && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{p.label}</div>
            </button>
          ))}
        </div>
        <Input type="number" min={60} value={pollIntervalSeconds} onChange={(e) => setPollIntervalSeconds(Number(e.target.value))} style={{ marginTop: 8, maxWidth: 160 }} />
      </Field>

      <Field label={t("watches.drawer.completeness")}>
        <select className="input" value={completeness} onChange={(e) => setCompleteness(e.target.value)}>
          <option value="stable_size">{t("watches.drawer.completenessStableSize")}</option>
          <option value="control_file">{t("watches.drawer.completenessControlFile")}</option>
          <option value="none">{t("watches.drawer.completenessNone")}</option>
        </select>
      </Field>
      {completeness === "stable_size" && (
        <Field label={t("watches.drawer.stableDelay")}>
          <Input type="number" min={1} value={stableDelay} onChange={(e) => setStableDelay(Number(e.target.value))} style={{ maxWidth: 160 }} />
        </Field>
      )}
      {completeness === "control_file" && (
        <Field label={t("watches.drawer.controlSuffix")}>
          <Input value={controlSuffix} onChange={(e) => setControlSuffix(e.target.value)} style={{ maxWidth: 160, fontFamily: "var(--font-m)" }} />
        </Field>
      )}

      <Field label={fileImport.write_mode === "create" ? t("watches.drawer.writeModeChoose") : t("watches.drawer.writeMode")}>
        {fileImport.write_mode === "create" ? (
          <>
            <select className="input" value={writeMode} onChange={(e) => setWriteMode(e.target.value)} style={{ maxWidth: 220 }}>
              <option value="append">{t("imports.modal.writeModeAppend")}</option>
              <option value="replace">{t("imports.modal.writeModeReplace")}</option>
            </select>
            <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>{t("watches.drawer.writeModeCreateNotice")}</div>
          </>
        ) : (
          <div style={{ fontFamily: "var(--font-m)", fontSize: 13, color: "var(--text-muted)" }}>{fileImport.write_mode}</div>
        )}
      </Field>

      <Field label={t("watches.drawer.postProcess")}>
        <div className="seg">
          <button type="button" className={"seg-opt" + (postProcess === "record_only" ? " selected" : "")} onClick={() => setPostProcess("record_only")}>
            <div className="seg-role">{postProcess === "record_only" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.postProcessKeep")}</div>
          </button>
          <button type="button" className={"seg-opt" + (postProcess === "move" ? " selected" : "")} onClick={() => setPostProcess("move")}>
            <div className="seg-role">{postProcess === "move" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.postProcessMove")}</div>
          </button>
          <button type="button" className={"seg-opt" + (postProcess === "delete" ? " selected" : "")} onClick={() => setPostProcess("delete")}>
            <div className="seg-role">{postProcess === "delete" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.postProcessDelete")}</div>
          </button>
        </div>
        {postProcess === "move" && (
          <Input value={doneTarget} onChange={(e) => setDoneTarget(e.target.value)} placeholder="done" style={{ marginTop: 8, maxWidth: 220, fontFamily: "var(--font-m)" }} />
        )}
        {postProcess === "delete" && (
          <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>{t("watches.drawer.postProcessDeleteHint")}</div>
        )}
      </Field>

      <div className="field" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <input type="checkbox" checked={triggerPipelineRun} onChange={(e) => setTriggerPipelineRun(e.target.checked)} />
        <label style={{ fontSize: 13.5 }}>{t("watches.drawer.triggerPipelineRun")}</label>
      </div>

      {triggerPipelineRun && (
        <Field label={t("watches.drawer.relaunchTarget")}>
          <div className="seg">
            <button type="button" className={"seg-opt" + (relaunchTargetKind === "project" ? " selected" : "")} onClick={() => setRelaunchTargetKind("project")}>
              <div className="seg-role">{relaunchTargetKind === "project" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.relaunchTargetProject")}</div>
            </button>
            <button type="button" className={"seg-opt" + (relaunchTargetKind === "flow" ? " selected" : "")} disabled={!targetOptions.flows.length} onClick={() => setRelaunchTargetKind("flow")}>
              <div className="seg-role">{relaunchTargetKind === "flow" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.relaunchTargetFlow")}</div>
            </button>
            <button type="button" className={"seg-opt" + (relaunchTargetKind === "domain" ? " selected" : "")} disabled={!targetOptions.domains.length} onClick={() => setRelaunchTargetKind("domain")}>
              <div className="seg-role">{relaunchTargetKind === "domain" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.relaunchTargetDomain")}</div>
            </button>
          </div>
          <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>
            {relaunchTargetKind === "project" && t("watches.drawer.relaunchTargetProjectHint", { name: targetOptions.project?.name || "—" })}
          </div>
          {relaunchTargetKind === "flow" && (
            <select className="input" style={{ marginTop: 8 }} value={relaunchFlowId} onChange={(e) => setRelaunchFlowId(e.target.value)}>
              <option value="">{t("watches.drawer.relaunchTargetChoose")}</option>
              {targetOptions.flows.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
            </select>
          )}
          {relaunchTargetKind === "domain" && (
            <>
              <select className="input" style={{ marginTop: 8 }} value={relaunchDomainId} onChange={(e) => setRelaunchDomainId(e.target.value)}>
                <option value="">{t("watches.drawer.relaunchTargetChoose")}</option>
                {targetOptions.domains.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </select>
              <div className="field" style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 8 }}>
                <input type="checkbox" checked={relaunchAllowProd} onChange={(e) => setRelaunchAllowProd(e.target.checked)} />
                <label style={{ fontSize: 13 }}>{t("watches.drawer.relaunchAllowProd")}</label>
              </div>
            </>
          )}
        </Field>
      )}

      <div className="field" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <input type="checkbox" checked={slaEnabled} onChange={(e) => setSlaEnabled(e.target.checked)} />
        <label style={{ fontSize: 13.5 }}>{t("watches.drawer.slaEnable")}</label>
      </div>
      {slaEnabled && (
        <>
          <Field label={t("watches.drawer.slaMode")}>
            <div className="seg">
              <button type="button" className={"seg-opt" + (slaMode === "daily" ? " selected" : "")} onClick={() => setSlaMode("daily")}>
                <div className="seg-role">{slaMode === "daily" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.slaDailyPreset")}</div>
              </button>
              <button type="button" className={"seg-opt" + (slaMode === "custom" ? " selected" : "")} onClick={() => setSlaMode("custom")}>
                <div className="seg-role">{slaMode === "custom" && <span style={{ color: "var(--ember)" }}>{Icon.check({ width: 14, height: 14 })}</span>}{t("watches.drawer.slaCustomCron")}</div>
              </button>
            </div>
          </Field>
          {slaMode === "daily" ? (
            <Field label={t("watches.drawer.slaDailyTime")}>
              <input type="time" className="input" value={dailyTime} onChange={(e) => setDailyTime(e.target.value)} style={{ maxWidth: 160 }} />
            </Field>
          ) : (
            <Field label={t("watches.drawer.slaCronLabel")}>
              <Input value={customCron} onChange={(e) => setCustomCron(e.target.value)} placeholder="0 8 * * *" style={{ fontFamily: "var(--font-m)" }} />
            </Field>
          )}
          <Field label={t("watches.drawer.slaGrace")}>
            <Input type="number" min={0} max={1440} value={graceMinutes} onChange={(e) => setGraceMinutes(Number(e.target.value))} style={{ maxWidth: 160 }} />
          </Field>
        </>
      )}

      <div style={{ marginBottom: 14 }}>
        <Button type="button" variant="ghost" disabled={!valid || testing} onClick={runTest}>{testing ? t("watches.drawer.testing") : t("watches.drawer.test")}</Button>
      </div>

      {testResults && (
        <div style={{ marginBottom: 14 }}>
          {testResults.length === 0 ? (
            <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>{t("watches.drawer.noCandidates")}</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {testResults.map((c, i) => (
                <div key={i} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5, padding: "6px 10px", borderRadius: 6, background: "var(--bg)" }}>
                  <span className={"badge " + (c.complete ? "badge-accent" : "badge-neutral")}>{c.complete ? t("watches.complete") : t("watches.incomplete")}</span>
                  <span style={{ fontFamily: "var(--font-m)" }}>{c.name}</span>
                  <span style={{ color: "var(--text-muted)", marginLeft: "auto" }}>{c.reason || `${c.size} o`}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose}>{t("imports.wizard.cancel")}</Button>
        <Button type="button" disabled={!valid || busy} onClick={submit}>{busy ? t("watches.drawer.creating") : t("watches.drawer.create")}</Button>
      </div>
    </Drawer>
  );
}
