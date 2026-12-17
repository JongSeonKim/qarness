const reasons = new Set([
  'runtime_stopped',
  'permission_denied',
  'runtime_outdated',
  'capability_unsupported',
  'undetermined',
  'isolation_unknown',
])

export function showHelpReason() {
  const params = new URLSearchParams(window.location.search)
  const reason = params.get('reason')
  const hash = window.location.hash
  if (hash === '#isolation' && reason && reasons.has(reason)) {
    document.getElementById(`isolation-${reason}`)?.focus()
  } else if (hash) {
    document.getElementById(hash.slice(1))?.scrollIntoView()
  }
}
