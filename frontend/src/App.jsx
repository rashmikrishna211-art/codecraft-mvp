import { useState, useEffect, useRef } from "react";
import { DEMO } from "./demo.js";
import "./styles.css";

const strip = (l) => l.replace(/^(L\d+:|\s*\d+\s\|)\s?/, "");

async function call(api, path, opt) {
  const r = await fetch(api.replace(/\/$/, "") + path, opt);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : r.statusText);
  return j;
}
const post = (api, path, body) =>
  call(api, path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function FileArea({ label, value, onChange }) {
  return (
    <div>
      <label>{label} <input type="file" onChange={async (e) => e.target.files[0] && onChange(await e.target.files[0].text())} /></label>
      <textarea spellCheck={false} value={value} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

function Stat({ label, value, pct }) {
  return (
    <div className="stat"><span>{label}</span><b>{value}</b>
      {pct != null && <div className="bar"><i style={{ width: pct + "%" }} /></div>}</div>
  );
}

function Evidence({ r }) {
  const t = r.telemetry || {}, bp = +r.baseline_parity || 0, fp = +r.final_parity || 0;
  return (
    <section className="card"><h2>2 Â· Evidence</h2>
      <div className="stats">
        <Stat label="Baseline parity (single prompt)" value={bp.toFixed(1) + "%"} pct={bp} />
        <Stat label="Final parity (after repair)" value={fp.toFixed(1) + "%"} pct={fp} />
        <Stat label="Tokens (in / out)" value={`${(t.total_prompt_tokens || 0).toLocaleString()} / ${(t.total_output_tokens || 0).toLocaleString()}`} />
        <Stat label="Gemini latency" value={((t.total_latency_ms || 0) / 1000).toFixed(1) + " s"} />
        {t.estimated_cost_usd != null && <Stat label="Est. cost" value={"$" + (+t.estimated_cost_usd).toFixed(4)} />}
      </div>
      <div style={{ marginTop: 12 }}>
        {(r.attempt_history || []).map((a, i) => (
          <span key={i} className={"tag " + (a.compiled && a.parity_rate >= 100 ? "ok" : "er")}>
            {a.stage.replace(/_/g, " ")}: {a.compiled ? a.parity_rate + "%" : "compile error"}
          </span>
        ))}
      </div>
    </section>
  );
}

function CodePanes({ r, hl, onJava }) {
  const box = useRef();
  useEffect(() => {
    if (hl) box.current?.querySelector(`[data-n="${hl.a}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [hl]);
  return (
    <section className="card">
      <h2>3 Â· COBOL â†” Java <span className="hint">{hl ? `â€” ${hl.note} â†’ COBOL L${hl.a}${hl.b > hl.a ? "â€“" + hl.b : ""}` : "click a rule or method to highlight its COBOL"}</span></h2>
      <div className="split">
        <div className="code" ref={box}>
          {(r.numbered_cobol || "").split("\n").map((l, i) => (
            <div key={i} data-n={i + 1} className={hl && i + 1 >= hl.a && i + 1 <= hl.b ? "hl" : ""}><em>{i + 1}</em>{strip(l)}</div>
          ))}
        </div>
        <div className="code">{onJava}</div>
      </div>
    </section>
  );
}

function Items({ title, items, render, setHl }) {
  return (
    <section className="card"><h2>{title}</h2>
      {items?.length ? items.map((x, i) => (
        <div key={i} className="item" onClick={() => setHl({ a: x.start_line, b: x.end_line, note: x.rule_id || x.java_method })}>{render(x)}</div>
      )) : <span className="tag">none returned</span>}
    </section>
  );
}

function Diff({ r }) {
  const d = r.diff_mismatches || [];
  return (
    <section className="card"><h2>Output mismatches</h2>
      {d.length ? (
        <table><thead><tr><th>Record</th><th>Expected (COBOL)</th><th>Actual (Java)</th></tr></thead><tbody>
          {d.map((m, i) => m.error
            ? <tr key={i}><td>â€”</td><td colSpan={2} className="a"><b>{m.error}</b><br />{m.details}</td></tr>
            : <tr key={i}><td>{m.record}</td><td className="x">{m.expected}</td><td className="a">{m.actual}</td></tr>)}
        </tbody></table>
      ) : <span className="tag ok">No mismatches</span>}
      {r.raw_output_or_error && <details style={{ marginTop: 8 }}><summary>Raw Java output / compiler error</summary><pre style={{ whiteSpace: "pre-wrap" }}>{r.raw_output_or_error}</pre></details>}
      {r.cobol_ground_truth_output && <details style={{ marginTop: 8 }}><summary>Expected output (GnuCOBOL ground truth)</summary><pre>{r.cobol_ground_truth_output}</pre></details>}
    </section>
  );
}

function Review({ r, api, setR }) {
  const [note, setNote] = useState(""), [edit, setEdit] = useState(null), [msg, setMsg] = useState(""), [st, setSt] = useState(null);
  const send = async (action, code) => {
    setMsg("");
    if (!r.run_id) return setMsg("No run_id (demo data) â€” review not sent.");
    try {
      const u = await post(api, "/review", { run_id: r.run_id, action, edited_java_code: code ?? null, reviewer_note: note || null });
      setSt(u.review_status || action);
      if (action === "edit") { setR({ ...r, java_code: code }); setEdit(null); }
    } catch (e) { setMsg("Review failed: " + e.message); }
  };
  return (
    <section className="card"><h2>4 Â· Human review {st && <span className={"tag " + (st === "reject" || st === "rejected" ? "er" : "ok")}>{st}</span>}</h2>
      {edit !== null && <textarea style={{ height: 300 }} value={edit} onChange={(e) => setEdit(e.target.value)} />}
      <label>Reviewer note</label><input type="text" value={note} onChange={(e) => setNote(e.target.value)} />
      <div style={{ marginTop: 10, display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button onClick={() => send("approve")}>Accept</button>
        {edit === null
          ? <button className="sec" onClick={() => setEdit(r.java_code)}>Edit Java</button>
          : <button onClick={() => send("edit", edit)}>Save edit</button>}
        <button className="bad" onClick={() => send("reject")}>Reject</button>
      </div>
      <div className="err">{msg}</div>
    </section>
  );
}

export default function App() {
  const [api, setApi] = useState("http://localhost:8000");
  const [cobol, setCobol] = useState(""), [dat, setDat] = useState(""), [truth, setTruth] = useState("");
  const [retries, setRetries] = useState(2), [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const [r, setR] = useState(null), [hl, setHl] = useState(null);

  const run = async () => {
    setErr("");
    if (!cobol.trim()) return setErr("Paste or upload COBOL source first.");
    if (!dat.trim() && !truth.trim()) return setErr("Add the test .dat input (or an expected output).");
    setBusy(true);
    try {
      setR(await post(api, "/translate", { cobol_code: cobol, test_dat_content: dat || null, cobol_ground_truth_output: truth.trim() ? truth : null, max_repair_retries: +retries }));
      setHl(null);
    } catch (e) { setErr(`Request failed: ${e.message} (is the backend running at ${api}?)`); }
    setBusy(false);
  };

  const ok = r?.status === "verified";
  return (
    <>
      <header>
        <h1>Code<span>Craft</span> Â· Verified COBOL â†’ Java review</h1>
        <div className="row" style={{ flex: "none", alignItems: "center" }}>
          <label style={{ margin: 0 }}>API</label><input type="text" value={api} onChange={(e) => setApi(e.target.value)} style={{ width: 220 }} />
        </div>
      </header>
      <main>
        <section className="card"><h2>1 Â· Input</h2>
          <div className="row">
            <FileArea label="COBOL source (.cbl)" value={cobol} onChange={setCobol} />
            <FileArea label="Test input .dat (required)" value={dat} onChange={setDat} />
            <FileArea label="Expected output (optional â€” auto-generated by GnuCOBOL if empty)" value={truth} onChange={setTruth} />
          </div>
          <div className="row" style={{ alignItems: "end", marginTop: 8 }}>
            <div style={{ flex: "none", minWidth: 140 }}><label>Max repair retries</label><input type="number" min="0" max="10" value={retries} onChange={(e) => setRetries(e.target.value)} /></div>
            <div style={{ flex: "none", minWidth: 0 }}>
              <button disabled={busy} onClick={run}>{busy ? "Translatingâ€¦ (can take a minute)" : "Translate & verify"}</button>{" "}
              <button className="sec" onClick={() => { setR(DEMO); setHl(null); }}>Load demo result</button>
            </div>
          </div>
          <div className="err">{err}</div>
        </section>

        {r && (
          <>
            <div className={"banner " + r.status}>
              {ok ? "âœ” Verified â€” output matches GnuCOBOL on all test records" : "âš  Unverified â€” needs human review"}
              <small>{ok ? "Evidence below; accept or edit." : "Do not treat this Java as equivalent to the COBOL."}</small>
            </div>
            <Evidence r={r} />
            <CodePanes r={r} hl={hl} onJava={<pre style={{ whiteSpace: "pre", margin: 0 }}>{(r.java_code || "").replace(/\\n/g, "\n")}</pre>} />
            <div className="split">
              <Items title="Business rules" items={r.business_rules} setHl={setHl} render={(b) => (
                <><span className="tag">{b.rule_id}</span><span className="tag">L{b.start_line}â€“{b.end_line}</span><div>{b.description}</div></>)} />
              <Items title="Traceability" items={r.traceability} setHl={setHl} render={(m) => (
                <><code>{m.java_method}()</code> â† <code>{m.cobol_paragraph}</code> <span className="tag">L{m.start_line}â€“{m.end_line}</span>
                  {m.requires_human_review ? <span className="tag rv">needs human review</span> : <span className="tag ok">low risk</span>}
                  {m.risk_note && m.risk_note !== "None" && <div style={{ color: "var(--mu)" }}>{m.risk_note}</div>}</>)} />
            </div>
            <Diff r={r} />
            {r.assumptions?.length > 0 && <section className="card"><h2>Assumptions</h2><ul>{r.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul></section>}
            <Review key={r.run_id || "demo"} r={r} api={api} setR={setR} />
          </>
        )}
      </main>
    </>
  );
}
