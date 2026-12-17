import { redirect } from '@tanstack/react-router'

export function redirectLegacyAdmin(from: string, to: '/admin/audit' | '/admin/system'): never {
  const url = new URL(from, window.location.origin)
  url.searchParams.delete('route')
  throw redirect({ href: `${to}${url.search}${url.hash}`, reloadDocument: true, replace: true })
}
