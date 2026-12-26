import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { money } from '../format.js'
import { Card, ErrorBox, Spinner, Stat } from '../components/ui.jsx'

export default function EvalPage() {
  const [res, setRes] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [loaded, setLoaded] = useState(false)

  useEffect(() => {
    api.evalLatest().then((r) => { setRes(r.available ? r : null); setLoaded(true) }).catch((e) => { setError(e); setLoaded(true) })
  }, [])

  async function run() {
    setBusy(true); setError(null)
    try { setRes(await api.evalRun()) } catch (e) { setError(e) } finally { setBusy(false) }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Evaluation</h1>
          <p className="muted">Runs the 8 sample disruption scenarios through the real API and compares every answer with the hand-calculated ground truth.</p>
        </div>
        <button className="btn primary" onClick={run} disabled={busy}>{busy ? 'Running 8 scenarios…' : 'Run evaluation'}</button>
      </div>
      <ErrorBox error={error} />
      {!loaded && <Spinner />}
      {loaded && !res && !busy && <Card><p className="muted">No results yet. Press <b>Run evaluation</b> (takes a few seconds).</p></Card>}
      {busy && <Spinner label="Running scenarios (each one 3 times for a steady p95)…" />}
      {res && (
        <>
          <div className="stats">
            <Stat label="Citation accuracy" value={`${(res.citation_accuracy * 100).toFixed(1)}%`} sub="quotes verbatim in the right section" />
            <Stat label="Extraction match (F1)" value={res.extraction_f1.toFixed(2)} sub="fields vs. ground truth" />
            <Stat label="p95 latency" value={`${res.p95_latency_s.toFixed(2)} s`} sub={`${res.runs} runs`} />
            <Stat label="Average cost / incident" value={`$${Number(res.avg_cost_usd).toFixed(4)}`} sub={`provider: ${res.llm_provider}`} />
          </div>
          <Card title="Per scenario" right={<span className="muted small">Penalty {res.penalty_exact_match} · Exposure {res.exposure_exact_match} · Status {res.status_match} · Plan {res.plan_match} · {res.ran_at}</span>}>
            <div className="table-wrap"><table className="table">
              <thead><tr><th>Scenario</th><th>Status</th><th className="num">Confidence</th><th className="num">Penalty (got / expected)</th><th className="num">Exposure (got / expected)</th><th>Plan</th><th className="num">Citations</th><th className="num">ERP retries</th></tr></thead>
              <tbody>{res.scenarios.map((s) => (
                <tr key={s.id}>
                  <td><b>{s.id}</b> <span className="small">{s.title}</span>{s.mismatches.length > 0 && <ul className="small bad-text">{s.mismatches.map((m) => <li key={m}>{m}</li>)}</ul>}</td>
                  <td><span className={s.status_ok ? 'ok-text' : 'bad-text'}>{s.status_ok ? '✓' : '✗'}</span> <span className="small">{s.status}</span></td>
                  <td className="num">{Number(s.confidence).toFixed(2)}</td>
                  <td className="num"><span className={s.penalty_ok ? 'ok-text' : 'bad-text'}>{s.penalty_ok ? '✓' : '✗'}</span> {money(s.base_penalty)}<div className="muted small">{money(s.expected_base_penalty)}</div></td>
                  <td className="num"><span className={s.exposure_ok ? 'ok-text' : 'bad-text'}>{s.exposure_ok ? '✓' : '✗'}</span> {money(s.total_exposure)}<div className="muted small">{money(s.expected_total_exposure)}</div></td>
                  <td><span className={s.plan_ok ? 'ok-text' : 'bad-text'}>{s.plan_ok ? '✓ match' : '✗ differs'}</span></td>
                  <td className="num">{s.citations_correct}/{s.citations_total}</td>
                  <td className="num">{s.erp_retries}</td>
                </tr>))}</tbody>
            </table></div>
            <p className="muted small">Sample data is synthetic: these scores show the system works end to end on known cases, not real-world accuracy.</p>
          </Card>
        </>
      )}
    </>
  )
}
