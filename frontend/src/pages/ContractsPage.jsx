import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { Card, ErrorBox, Spinner } from '../components/ui.jsx'

export default function ContractsPage() {
  const [list, setList] = useState(null)
  const [sel, setSel] = useState(0)
  const [q, setQ] = useState('')
  const [error, setError] = useState(null)

  useEffect(() => { api.contracts().then(setList).catch(setError) }, [])
  if (error) return <ErrorBox error={error} />
  if (!list) return <Spinner />
  const c = list[sel]
  const sections = c ? c.sections.filter((s) => !q || (s.title + ' ' + s.text).toLowerCase().includes(q.toLowerCase())) : []

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Contract library</h1>
          <p className="muted">The Master Service Agreements SupplyGuard reads. Each numbered section is what a citation points to.</p>
        </div>
      </div>
      <div className="grid-2">
        <Card title="Contracts">
          <ul className="scenario-list">
            {list.map((x, i) => (
              <li key={x.contract_id}>
                <button className={`scenario ${i === sel ? 'on' : ''}`} onClick={() => setSel(i)}>
                  <span className="stitle"><b>{x.contract_id}</b><br /><span className="muted small">{x.doc_name} · {x.sections.length} sections</span></span>
                </button>
              </li>
            ))}
          </ul>
        </Card>
        {c && (
          <Card title={c.contract_id} right={<input className="input slim" placeholder="Filter sections…" value={q} onChange={(e) => setQ(e.target.value)} />}>
            <p className="muted small">{c.parties}</p>
            {sections.map((s) => (
              <div key={s.number} className="section-row">
                <div className="sec-num">{s.number}</div>
                <div><b>{s.title}</b> <span className="muted small">page {s.page}</span><p>{s.text}</p></div>
              </div>
            ))}
          </Card>
        )}
      </div>
    </>
  )
}
