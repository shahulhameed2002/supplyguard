import { Fragment, useEffect, useState } from 'react'
import { api } from '../api.js'
import { money, pct, when, words } from '../format.js'
import { Card, ConfidenceBar, ErrorBox, Spinner, Stat, StatusBadge } from '../components/ui.jsx'

const SUPPORTS = {
  rate: 'Penalty rate', grace: 'Grace period', cap: 'Penalty cap',
  force_majeure_events: 'Force majeure: what counts', force_majeure_exclusions: 'Force majeure: what does not count',
  force_majeure_effect: 'Force majeure: effect',
}

function ApprovePanel({ report, onDone }) {
  const [key, setKey] = useState('')
  const [approver, setApprover] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  async function approve() {
    setBusy(true); setError(null)
    try { onDone(await api.approve(report.incident_id, key, approver || 'manager', note)) }
    catch (e) { setError(e) } finally { setBusy(false) }
  }
  return (
    <Card className="approve" title="Human approval required">
      <ul className="reasons">{report.hitl.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
      <p className="muted small">Approving finishes the incident from its saved state. No document is read again and no AI call is repeated.</p>
      <div className="row gap wrap">
        <label className="field"><span>Approver</span><input className="input" value={approver} placeholder="e.g. ops-lead" onChange={(e) => setApprover(e.target.value)} /></label>
        <label className="field"><span>X-API-Key</span><input className="input mono" type="password" value={key} placeholder="from backend .env" onChange={(e) => setKey(e.target.value)} /></label>
        <label className="field grow"><span>Note</span><input className="input" value={note} placeholder="optional" onChange={(e) => setNote(e.target.value)} /></label>
      </div>
      <ErrorBox error={error} />
      <button className="btn primary" disabled={busy || !key} onClick={approve}>{busy ? 'Approving…' : 'Approve and finish'}</button>
    </Card>
  )
}

export default function IncidentDetailPage({ id }) {
  const [report, setReport] = useState(null)
  const [trace, setTrace] = useState(null)
  const [error, setError] = useState(null)
  const [openRow, setOpenRow] = useState({})
  const [showRaw, setShowRaw] = useState(false)
  const [showDocs, setShowDocs] = useState(false)

  useEffect(() => {
    setReport(null); setTrace(null); setError(null)
    api.incident(id).then(setReport).catch(setError)
    api.trace(id).then(setTrace).catch(() => {})
  }, [id])

  function approved(r) {
    setReport(r)
    api.trace(id).then(setTrace).catch(() => {})
  }

  if (error) return <ErrorBox error={error} />
  if (!report) return <Spinner />

  const fb = report.financial_breakdown
  const plan = report.recommended_plan
  const d = report.disruption
  const byContract = {}
  for (const c of report.citations) (byContract[c.contract_id] ||= []).push(c)

  return (
    <>
      <div className="page-head">
        <div>
          <a href="#/incidents" className="back">← Incidents</a>
          <h1 className="cap">{d ? `${words(d.event_type)}: ${d.entity}` : 'Incident'}</h1>
          <p className="muted mono small">{report.incident_id} · {when(report.created_at)}</p>
        </div>
        <StatusBadge status={report.status} />
      </div>

      {report.error && <div className="alert bad"><b>Processing failed.</b> {report.error}</div>}

      {report.status === 'PAUSED_HITL_REQUIRED' && <ApprovePanel report={report} onDone={approved} />}
      {report.hitl && report.hitl.approved_by && (
        <div className="alert ok">Approved by <b>{report.hitl.approved_by}</b> on {when(report.hitl.approved_at)}{report.hitl.note ? `: “${report.hitl.note}”` : ''}. Paused because: {report.hitl.reasons.join('; ')}.</div>
      )}

      {report.guardrail_flags.length > 0 && (
        <div className="alert bad">
          <b>Security flag: instruction-like text found inside a document.</b> It was treated as data and ignored.
          <ul>{report.guardrail_flags.map((f) => <li key={f} className="mono small">{f}</li>)}</ul>
        </div>
      )}

      <div className="stats">
        <Stat label="Total exposure" value={money(fb?.total_exposure)} sub="penalty + backup extra cost" tone="strong" />
        <Stat label="Contract penalty" value={money(fb?.base_penalty)} sub="liquidated damages at risk" />
        <Stat label="Backup extra cost" value={money(fb?.backup_cost)} sub="vs. original supply cost" />
        <div className="stat">
          <div className="stat-label">Confidence</div>
          <ConfidenceBar value={report.confidence_score} />
          <div className="stat-sub">{report.confidence_reasons.length ? `${report.confidence_reasons.length} deduction(s)` : 'no deductions'}</div>
        </div>
      </div>

      <div className="grid-2 even">
        <Card title="What happened">
          {d ? (
            <dl className="kv">
              <dt>Event</dt><dd className="cap">{words(d.event_type)}{d.causes.length ? ` (cause: ${d.causes.map(words).join(', ')})` : ''}</dd>
              <dt>Affected</dt><dd>{d.entity} <span className="muted">({d.entity_type})</span></dd>
              <dt>Delay</dt><dd><b>{d.delay_days} days</b> from {d.start_date}</dd>
              <dt>Source used</dt><dd className="mono small">{d.source_document}</dd>
              <dt>Affected POs</dt><dd>{report.affected_pos.length ? report.affected_pos.join(', ') : 'none'}</dd>
            </dl>
          ) : <p className="muted">No disruption could be identified from the notices.</p>}
        </Card>
        <Card title="Why this confidence">
          {report.confidence_reasons.length === 0
            ? <p className="muted">All checks passed: official source, no conflicts, every value cited and verified.</p>
            : <ul className="reasons">{report.confidence_reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
          <p className="muted small">Starts at 1.00; each problem subtracts a fixed amount. Below 0.85, or exposure above ₹8,50,000, a person must approve.</p>
        </Card>
      </div>

      {report.conflict_alerts.length > 0 && (
        <Card title="Conflicting notices" className="warn-card">
          {report.conflict_alerts.map((a, i) => (
            <div key={i}>
              <p>Sources disagree about <b>{a.entity}</b> ({words(a.field)}). Used: <b>{a.chosen_value}</b>.</p>
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Document</th><th>Source type</th><th>Issued</th><th>Says</th><th>Quote</th></tr></thead>
                <tbody>{a.sources.map((s, j) => (
                  <tr key={j} className={j === 0 ? 'winner' : ''}>
                    <td className="mono small">{s.document}{j === 0 && <span className="chip win">used</span>}</td>
                    <td className="cap">{words(s.source_kind)}</td><td className="nowrap">{s.issued_at}</td>
                    <td className="nowrap">{s.value}</td><td className="quote-cell">“{s.quote}”</td>
                  </tr>))}</tbody>
              </table></div>
              <p className="muted small">Rule: {a.resolution_rule}</p>
            </div>
          ))}
        </Card>
      )}

      {fb && (
        <Card title="Financial breakdown (Decimal maths, never the AI)" right={<span className="muted small">USD at ₹{fb.fx_rates_to_inr?.USD} / USD</span>}>
          {fb.per_po.length === 0 ? <p className="muted">No purchase order is late, so there is no penalty.</p> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>PO</th><th>Contract</th><th>Due → new date</th><th className="num">Late</th><th className="num">Grace</th><th className="num">Charged</th><th>Rate</th><th className="num">Cap</th><th>Force majeure</th><th className="num">Penalty</th><th className="num">Backup extra</th><th /></tr></thead>
              <tbody>
                {fb.per_po.map((r) => (
                  <Fragment key={r.po_id}>
                    <tr>
                      <td className="nowrap"><b>{r.po_id}</b></td><td className="small">{r.contract_id}</td>
                      <td className="nowrap small">{r.original_due} → {r.new_delivery}</td>
                      <td className="num">{r.late_days} d</td><td className="num">{r.grace_days} d</td><td className="num">{r.chargeable_days} d</td>
                      <td className="small">{r.rate_description}</td>
                      <td className="num small">{r.cap ? money(r.cap, r.currency) : '–'}</td>
                      <td>{r.force_majeure ? <span className="chip fm">Yes, waived</span> : <span className="muted">No</span>}</td>
                      <td className="num"><b>{money(r.penalty, r.currency)}</b>{r.currency !== 'INR' && <div className="muted small">{money(r.penalty_inr)}</div>}</td>
                      <td className="num">{money(r.backup_cost, r.currency)}{r.currency !== 'INR' && <div className="muted small">{money(r.backup_cost_inr)}</div>}</td>
                      <td><button className="link" onClick={() => setOpenRow((o) => ({ ...o, [r.po_id]: !o[r.po_id] }))}>{openRow[r.po_id] ? 'Hide' : 'How?'}</button></td>
                    </tr>
                    {openRow[r.po_id] && <tr className="explain"><td colSpan={12}>{r.explanation}</td></tr>}
                  </Fragment>
                ))}
              </tbody>
              <tfoot><tr><td colSpan={9} className="num">Totals (INR)</td><td className="num"><b>{money(fb.base_penalty)}</b></td><td className="num"><b>{money(fb.backup_cost)}</b></td><td /></tr></tfoot>
            </table></div>
          )}
          <p className="muted small mono">{fb.formula}</p>
        </Card>
      )}

      {plan && (
        <Card title="Recommended plan">
          <p className="plan-summary">{plan.summary}</p>
          {plan.allocations.length > 0 && (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>PO</th><th>Backup vendor</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Freight</th><th>Arrives</th><th className="num">Purchase cost</th><th className="num">Extra cost</th></tr></thead>
              <tbody>{plan.allocations.map((a, i) => (
                <tr key={i}><td>{a.po_id}</td><td>{a.vendor_name} <span className="muted small">{a.vendor_id}</span></td>
                  <td className="num">{a.quantity}</td><td className="num">{money(a.unit_price, a.currency)}</td>
                  <td className="num">{money(a.freight, a.currency)}</td><td className="nowrap">{a.arrival_date}</td>
                  <td className="num">{money(a.purchase_cost, a.currency)}</td><td className="num">{money(a.extra_cost, a.currency)}</td></tr>))}</tbody>
            </table></div>
          )}
          {plan.warehouse_cover.length > 0 && <p className="small">Own stock used first: {plan.warehouse_cover.map((c) => `${c.quantity} × ${c.sku} from ${c.warehouse_id} for ${c.po_id}`).join('; ')}.</p>}
          {plan.unresolved_pos.length > 0 && <div className="alert warn">No on-time backup found for {plan.unresolved_pos.join(', ')}.</div>}
        </Card>
      )}

      <Card title={`Contract citations (${report.citations.length})`}>
        {report.citations.length === 0 && <p className="muted">No contract was needed (no late purchase orders).</p>}
        {Object.entries(byContract).map(([cid, cites]) => {
          const t = (report.contract_terms || []).find((x) => x.contract_id === cid)
          return (
            <div key={cid} className="contract-block">
              <h3>{cid} <span className="muted small mono">{cites[0].doc_name}</span></h3>
              {t && <p className="small terms">Terms used: {t.rate_type === 'percent_of_po_value_per_day' ? `${t.rate_value}% of PO value per day` : `${t.rate_currency} ${t.rate_value} per day`} · grace {t.grace_days} d · cap {t.cap_type === 'none' ? 'none' : t.cap_type === 'fixed_amount' ? `${t.cap_currency} ${t.cap_value}` : `${t.cap_value}% of PO value`}</p>}
              {cites.map((c, i) => (
                <figure key={i} className="cite">
                  <figcaption><span className="chip sec">Section {c.section}</span><span className="small">{SUPPORTS[c.supports] || c.supports}</span><span className="muted small">page {c.page}</span>{c.verified && <span className="ok-text small" title="Quote found word for word in the contract">✓ verified</span>}</figcaption>
                  <blockquote>{c.quote}</blockquote>
                </figure>
              ))}
            </div>
          )
        })}
      </Card>

      <div className="grid-2 even">
        <Card title="Run metrics">
          <dl className="kv">
            <dt>Latency</dt><dd>{report.metrics.latency_ms} ms</dd>
            <dt>Tokens</dt><dd>{report.metrics.total_tokens}</dd>
            <dt>Estimated cost</dt><dd>${Number(report.metrics.estimated_cost_usd).toFixed(4)}</dd>
            <dt>LLM calls</dt><dd>{report.metrics.llm_calls}</dd>
            <dt>ERP retries</dt><dd>{report.metrics.erp_retries}</dd>
            <dt>Extraction</dt><dd>{report.extraction_mode === 'rules' ? 'rule-based parser (no LLM)' : report.extraction_mode}</dd>
          </dl>
        </Card>
        <Card title="Workflow steps">
          {!trace ? <Spinner /> : (
            <ol className="steps">{trace.steps.map((s, i) => <li key={i}><span className="cap">{words(s.step)}</span><span className="muted small">{when(s.saved_at)}</span></li>)}</ol>
          )}
          <p className="muted small">The full state is saved after every step, so a paused incident resumes exactly where it stopped.</p>
        </Card>
      </div>

      {trace && (
        <Card title="Source documents and extracted signals" right={<button className="link" onClick={() => setShowDocs((x) => !x)}>{showDocs ? 'Hide' : 'Show'}</button>}>
          {showDocs && (
            <>
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Document</th><th>Source type</th><th>Issued</th><th>Event</th><th>Entity</th><th className="num">Delay</th></tr></thead>
                <tbody>{trace.signals.map((s, i) => (
                  <tr key={i}><td className="mono small">{s.document}</td><td className="cap">{words(s.source_kind)}</td><td>{s.issued_at}</td><td className="cap">{words(s.event_type)}</td><td>{s.entity}</td><td className="num">{s.delay_days ?? '–'} d</td></tr>))}</tbody>
              </table></div>
              {trace.documents.map((doc) => (
                <details key={doc.filename} className="docbox"><summary className="mono small">{doc.filename} ({doc.kind})</summary><pre className="doc">{doc.text}</pre></details>
              ))}
            </>
          )}
        </Card>
      )}

      <Card title="Raw MitigationReport (JSON)" right={<button className="link" onClick={() => setShowRaw((x) => !x)}>{showRaw ? 'Hide' : 'Show'}</button>}>
        {showRaw && <pre className="json">{JSON.stringify(report, null, 2)}</pre>}
      </Card>
    </>
  )
}
