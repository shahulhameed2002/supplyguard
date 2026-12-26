import { useEffect, useState } from 'react'
import { api } from './api.js'
import IncidentsPage from './pages/IncidentsPage.jsx'
import NewIncidentPage from './pages/NewIncidentPage.jsx'
import IncidentDetailPage from './pages/IncidentDetailPage.jsx'
import EvalPage from './pages/EvalPage.jsx'
import ContractsPage from './pages/ContractsPage.jsx'

function useHashRoute() {
  const [hash, setHash] = useState(window.location.hash || '#/incidents')
  useEffect(() => {
    const on = () => setHash(window.location.hash || '#/incidents')
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return hash.replace(/^#/, '')
}


function Health() {
  const [h, setH] = useState(null)
  const [err, setErr] = useState(false)
  useEffect(() => {
    let alive = true
    const load = () => api.health().then((d) => alive && (setH(d), setErr(false))).catch(() => alive && setErr(true))
    load()
    const t = setInterval(load, 15000)
    return () => { alive = false; clearInterval(t) }
  }, [])
  if (err) return <span className="health bad" title="Backend not reachable">● API offline</span>
  if (!h) return <span className="health">● checking…</span>
  const ok = h.status === 'ok' && h.erp === 'ok'
  const tip = `database ${h.database} · contracts ${h.contract_index.contracts} (${h.contract_index.sections} sections) · ERP ${h.erp} · extraction: ${h.llm_provider}`
  return <span className={`health ${ok ? 'ok' : 'warn'}`} title={tip}>● {ok ? 'All systems ready' : 'Degraded'} · {h.llm_provider}</span>
}

const NAV = [
  ['/incidents', 'Incidents'],
  ['/new', 'New incident'],
  ['/eval', 'Evaluation'],
  ['/contracts', 'Contracts'],
]

export default function App() {
  const route = useHashRoute()
  let page
  const m = route.match(/^\/incident\/([\w-]+)/)
  if (m) page = <IncidentDetailPage id={m[1]} />
  else if (route.startsWith('/new')) page = <NewIncidentPage />
  else if (route.startsWith('/eval')) page = <EvalPage />
  else if (route.startsWith('/contracts')) page = <ContractsPage />
  else page = <IncidentsPage />

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/incidents">
          <svg viewBox="0 0 32 32" width="26" height="26" aria-hidden="true"><path d="M16 2 4 7v8c0 8 5 13 12 15 7-2 12-7 12-15V7z" fill="#14b8a6" /><path d="m11 16 4 4 7-8" stroke="#0b1f33" strokeWidth="2.6" fill="none" strokeLinecap="round" strokeLinejoin="round" /></svg>
          <span>SupplyGuard</span>
          <small>Disruption &amp; SLA resolver</small>
        </a>
        <nav>
          {NAV.map(([path, label]) => (
            <a key={path} href={`#${path}`} className={route.startsWith(path) || (path === '/incidents' && m) ? 'active' : ''}>{label}</a>
          ))}
        </nav>
        <Health />
      </header>
      <main className="page">{page}</main>
      <footer className="foot">
        The AI reads documents; Python does the maths. Sample data is synthetic and labelled as such.
      </footer>
    </div>
  )
}
