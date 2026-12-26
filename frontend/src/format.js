export function money(value, currency = 'INR') {
  if (value === null || value === undefined || value === '') return '–'
  const n = Number(value)
  if (Number.isNaN(n)) return String(value)
  return new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en-US', {
    style: 'currency', currency, maximumFractionDigits: 2, minimumFractionDigits: 2,
  }).format(n)
}

export function pct(x) {
  if (x === null || x === undefined) return '–'
  return `${Math.round(Number(x) * 100)}%`
}

export function when(iso) {
  if (!iso) return '–'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export function words(s) {
  return String(s || '').replace(/_/g, ' ')
}

export const STATUS_LABEL = {
  COMPLETED: 'Completed',
  PAUSED_HITL_REQUIRED: 'Needs approval',
  FAILED: 'Failed',
  PROCESSING: 'Processing',
}
