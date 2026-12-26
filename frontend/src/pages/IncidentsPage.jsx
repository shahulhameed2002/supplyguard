import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { money, when } from '../format.js'
import { Card, ConfidenceBar, Empty, ErrorBox, Spinner, Stat, StatusBadge } from '../components/ui.jsx'
import { go } from '../nav.js'

export default function IncidentsPage() {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    api.incidents().then(setRows).catch(setError)
  }, [])

  if (error) return <ErrorBox error={error} />
  if (!rows) return <Spinner />

  const paused = rows.filter((r) => r.status === 'PAUSED_HITL_REQUIRED').length
  const exposure = rows.reduce((s, r) => s + Number(r.total_exposure || 0), 0)
  const confs = rows.filter((r) => r.confidence_score !== null).map((r) => r.confidence_score)
  const avg = confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : null

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Incidents</h1>
          <p className="muted">Every disruption notice processed by SupplyGuard, newest first.</p>
        </div>
        <button className="btn primary" onClick={() => go('/new')}>+ New incident</button>
      </div>

      <div className="stats">
        <Stat label="Incidents" value={rows.length} />
        <Stat label="Waiting for approval" value={paused} tone={paused ? 'warn' : ''} sub="paused for a human" />
        <Stat label="Total exposure" value={money(exposure)} sub="penalties + backup extra cost" />
        <Stat label="Average confidence" value={avg === null ? '–' : avg.toFixed(2)} sub="approval needed below 0.85" />
      </div>

      <Card title="All incidents">
        {rows.length === 0 ? (
          <Empty>
            No incidents yet. <a href="#/new">Create one</a>: pick a sample scenario and press Analyse.
          </Empty>
        ) : (
          <div className="table-wrap">
            <table className="table clickable">
              <thead>
                <tr><th>Created</th><th>Disruption</th><th>Status</th><th>Confidence</th><th className="num">Total exposure</th><th>Affected POs</th></tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.incident_id} onClick={() => go(`/incident/${r.incident_id}`)} tabIndex={0}
                      onKeyDown={(e) => e.key === 'Enter' && go(`/incident/${r.incident_id}`)}>
                    <td className="nowrap">{when(r.created_at)}</td>
                    <td><div className="cap">{r.title}</div><div className="mono small muted">{r.incident_id.slice(0, 8)}</div></td>
                    <td><StatusBadge status={r.status} /></td>
                    <td style={{ minWidth: 140 }}>{r.confidence_score !== null ? <ConfidenceBar value={r.confidence_score} /> : '–'}</td>
                    <td className="num">{money(r.total_exposure)}</td>
                    <td>{r.affected_pos.length ? r.affected_pos.join(', ') : <span className="muted">none</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  )
}
