import { consoleRequest } from './accounts'
import type { AuditPage, operations, SystemInfo } from './schema.gen'

export type AuditFilters = Omit<NonNullable<operations['list_console_audit_events']['parameters']['query']>, 'cursor'>

export function auditEvents(filters: AuditFilters, cursor: string | null, signal: AbortSignal) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    if (typeof value === 'string') query.set(key, value)
    if (typeof value === 'number') query.set(key, value.toString())
  }
  if (cursor) query.set('cursor', cursor)
  return consoleRequest<AuditPage>(`/audit-events?${query}`, 'GET', undefined, signal)
}

export function systemInfo(signal: AbortSignal) {
  return consoleRequest<SystemInfo>('/system', 'GET', undefined, signal)
}
