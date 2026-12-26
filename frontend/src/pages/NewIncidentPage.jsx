import { useEffect, useState } from 'react'
import { api, fileToBase64, newKey } from '../api.js'
import { Card, ErrorBox, Spinner, StatusBadge } from '../components/ui.jsx'
import { go } from '../nav.js'

const EMPTY_ORDERS = JSON.stringify({ as_of: new Date().toISOString().slice(0, 10), purchase_orders: [] }, null, 2)

export default function NewIncidentPage() {
  const [scenarios, setScenarios] = useState([])
  const [active, setActive] = useState(null)
  const [notices, setNotices] = useState([])
  const [orders, setOrders] = useState(EMPTY_ORDERS)
  const [key, setKey] = useState(newKey())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [replay, setReplay] = useState(null)
  const [open, setOpen] = useState({})

  useEffect(() => { api.scenarios().then(setScenarios).catch(setError) }, [])

  async function loadScenario(id) {
    setError(null); setReplay(null)
    try {
      const s = await api.scenario(id)
      setActive(s)
      setNotices(s.notices)
      setOrders(JSON.stringify(s.orders, null, 2))
      setKey(newKey())
      setOpen({})
    } catch (e) { setError(e) }
  }

  async function addFiles(files) {
    const added = []
    for (const f of files) {
      if (f.name.toLowerCase().endsWith('.pdf')) added.push({ filename: f.name, pdf_base64: await fileToBase64(f) })
      else added.push({ filename: f.name, text: await f.text() })
    }
    setNotices((n) => [...n, ...added])
  }

  function parsedOrders() {
    try { return JSON.parse(orders) } catch { return null }
  }

  async function submit(sameKey = false) {
    setError(null); setReplay(null)
    const o = parsedOrders()
    if (!o) { setError(new Error('Orders JSON is not valid JSON.')); return }
    if (!notices.length) { setError(new Error('Add at least one notice.')); return }
    const payload = { notices: notices.map(({ preview, ...n }) => n), orders: o }
    setBusy(true)
    try {
      const res = await api.ingest(payload, key)
      if (sameKey) setReplay(res)
      else go(`/incident/${res.incident_id}`)
    } catch (e) { setError(e) } finally { setBusy(false) }
  }

  const ordersOk = parsedOrders() !== null

  return (
    <>
      <div className="page-head">
        <div>
          <h1>New incident</h1>
          <p className="muted">Give SupplyGuard the disruption notices (PDF, email or text) and the open orders. It finds the affected POs, reads the contracts, works out the money and recommends a backup plan.</p>
        </div>
      </div>

      <div className="grid-2">
        <Card title="Sample scenarios" className="scenarios">
          <p className="muted small">Synthetic test cases with known answers. Click one to load it into the form.</p>
          {!scenarios.length && !error && <Spinner />}
          <ul className="scenario-list">
            {scenarios.map((s) => (
              <li key={s.id}>
                <button className={`scenario ${active && active.id === s.id ? 'on' : ''}`} onClick={() => loadScenario(s.id)}>
                  <span className="sid">{s.id}</span>
                  <span className="stitle">{s.title}</span>
                  <StatusBadge status={s.expected_status} />
                </button>
              </li>
            ))}
          </ul>
        </Card>

        <div className="stack">
          <Card title={`Notices (${notices.length})`} right={
            <div className="row gap">
              <button className="btn" onClick={() => setNotices((n) => [...n, { filename: `notice_${n.length + 1}.txt`, text: '' }])}>+ Text notice</button>
              <label className="btn">
                Upload PDF / text
                <input type="file" multiple accept=".pdf,.txt,.eml,text/plain,application/pdf" hidden
                       onChange={(e) => { addFiles([...e.target.files]); e.target.value = '' }} />
              </label>
            </div>
          }>
            {!notices.length && <p className="muted">No notices yet. Load a sample scenario or add your own.</p>}
            {notices.map((n, i) => (
              <div className="notice" key={i}>
                <div className="notice-head">
                  <span className={`chip ${n.pdf_base64 ? 'pdf' : 'txt'}`}>{n.pdf_base64 ? 'PDF' : 'TEXT'}</span>
                  <input className="input slim" value={n.filename} aria-label="File name"
                         onChange={(e) => setNotices((all) => all.map((x, j) => (j === i ? { ...x, filename: e.target.value } : x)))} />
                  {n.pdf_base64 && n.preview && (
                    <button className="link" onClick={() => setOpen((o) => ({ ...o, [i]: !o[i] }))}>{open[i] ? 'Hide text' : 'Show text'}</button>
                  )}
                  <button className="link danger" onClick={() => setNotices((all) => all.filter((_, j) => j !== i))}>Remove</button>
                </div>
                {n.pdf_base64 ? (
                  open[i] && <pre className="doc">{n.preview}</pre>
                ) : (
                  <textarea className="input mono" rows={7} value={n.text} aria-label={`Text of ${n.filename}`}
                            onChange={(e) => setNotices((all) => all.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
                )}
              </div>
            ))}
          </Card>

          <Card title="Open purchase orders (JSON)" right={<span className={`small ${ordersOk ? 'ok-text' : 'bad-text'}`}>{ordersOk ? 'valid JSON' : 'invalid JSON'}</span>}>
            <p className="muted small">Leave <code>purchase_orders</code> empty to fetch all open POs from the ERP. <code>as_of</code> is the date used for supplier lead times.</p>
            <textarea className="input mono" rows={10} value={orders} onChange={(e) => setOrders(e.target.value)} aria-label="Orders JSON" />
          </Card>

          <Card>
            <div className="row gap wrap">
              <label className="field grow">
                <span>Idempotency-Key</span>
                <div className="row gap">
                  <input className="input mono" value={key} onChange={(e) => setKey(e.target.value)} />
                  <button className="btn" onClick={() => setKey(newKey())} title="New key">↻</button>
                </div>
              </label>
            </div>
            <ErrorBox error={error} />
            {replay && (
              <div className="alert info">
                Sent again with the same Idempotency-Key: the server returned the saved incident
                {' '}<a href={`#/incident/${replay.incident_id}`} className="mono">{replay.incident_id.slice(0, 8)}</a>
                {replay.idempotent_replay ? ' without processing it twice.' : ' (first time with this key).'}
              </div>
            )}
            <div className="row gap">
              <button className="btn primary" disabled={busy} onClick={() => submit(false)}>{busy ? 'Analysing…' : 'Analyse incident'}</button>
              <button className="btn" disabled={busy} onClick={() => submit(true)} title="Demonstrates duplicate protection">Send again with same key</button>
            </div>
          </Card>
        </div>
      </div>
    </>
  )
}
