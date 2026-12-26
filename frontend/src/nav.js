// Hash-based navigation (no router library needed).
export function go(path) {
  window.location.hash = path
}
