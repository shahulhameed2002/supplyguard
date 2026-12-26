import { STATUS_LABEL, pct } from '../format.js'

export function StatusBadge({ status }) {
  const cls = { COMPLETED: 'ok', PAUSED_HITL_REQUIRED: 'warn', FAILED: 'bad', PROCESSING: 'info' }[status] || 'info'
  return <span className={`badge ${cls}`}>{STATUS_LABEL[status] || status}</span>
}

export function Card({ title, right, children, className = '' }) {
  return (
    <section className={`card ${className}`}>
      {(title || right) && (
        <div className="card-head">
          {title && <h2>{title}</h2>}
          {right}
        </div>
      )}
      {children}
    </section>
  )
}

export function Stat({ label, value, sub, tone }) {
  return (
    <div className={`stat ${tone || ''}`}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  )
}

export function ConfidenceBar({ value, threshold = 0.85 }) {
  const v = Math.max(0, Math.min(1, Number(value) || 0))
  const tone = v >= threshold ? 'ok' : v >= 0.6 ? 'warn' : 'bad'
  return (
    <div className="conf" title={`Approval needed below ${pct(threshold)}`}>
      <div className="conf-track">
        <div className={`conf-fill ${tone}`} style={{ width: `${v * 100}%` }} />
        <div className="conf-mark" style={{ left: `${threshold * 100}%` }} />
      </div>
      <span className="conf-num">{v.toFixed(2)}</span>
    </div>
  )
}

export function ErrorBox({ error }) {
  if (!error) return null
  return <div className="alert bad" role="alert">{String(error.message || error)}</div>
}

export function Spinner({ label = 'Loading…' }) {
  return <div className="spinner" role="status"><span className="dot" />{label}</div>
}

export function Empty({ children }) {
  return <div className="empty">{children}</div>
}
