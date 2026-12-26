// Small API client for the SupplyGuard backend. All paths are relative, so the same build works behind the
// Vite dev proxy and when the backend serves the built files.

async function request(path, { method = 'GET', body, headers = {} } = {}) {
  const opts = { method, headers: { ...headers } }
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  const res = await fetch(path, opts)
  const text = await res.text()
  let data = null
  try { data = text ? JSON.parse(text) : null } catch { data = text }
  if (!res.ok) {
    const detail = data && data.detail ? data.detail : data
    const msg = typeof detail === 'string' ? detail : JSON.stringify(detail)
    const err = new Error(`${res.status}: ${msg}`)
    err.status = res.status
    throw err
  }
  return data
}

export const api = {
  health: () => request('/health'),
  incidents: () => request('/api/v1/incidents'),
  incident: (id) => request(`/api/v1/incidents/${id}`),
  trace: (id) => request(`/api/v1/incidents/${id}/trace`),
  ingest: (payload, key) =>
    request('/api/v1/incidents/ingest', { method: 'POST', body: payload, headers: key ? { 'Idempotency-Key': key } : {} }),
  approve: (id, apiKey, approver, note) =>
    request(`/api/v1/incidents/${id}/approve`, {
      method: 'POST', body: { approver, note }, headers: { 'X-API-Key': apiKey },
    }),
  scenarios: () => request('/api/v1/demo/scenarios'),
  scenario: (sid) => request(`/api/v1/demo/scenarios/${sid}`),
  contracts: () => request('/api/v1/contracts'),
  evalLatest: () => request('/api/v1/evals/latest'),
  evalRun: () => request('/api/v1/evals/run', { method: 'POST' }),
}

export function newKey() {
  if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID()
  return 'key-' + Math.random().toString(36).slice(2) + Date.now().toString(36)
}

export function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result).split(',')[1] || '')
    r.onerror = () => reject(r.error)
    r.readAsDataURL(file)
  })
}
