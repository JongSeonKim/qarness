import { redirect } from '@tanstack/react-router'

const destinations: Readonly<Record<string, string>> = {
  '/settings': '/account',
  '/settings/account': '/account',
  '/settings/projects': '/admin/projects',
  '/settings/users': '/admin/users',
  '/settings/permissions': '/admin/permissions',
  '/settings/audit': '/admin/audit',
  '/settings/system': '/admin/system',
  '/settings/daemon-defaults': '/environment/profiles',
}

export function redirectLegacy(from: string) {
  const url = new URL(from, window.location.origin)
  if (from.startsWith('//') || url.origin !== window.location.origin) return
  const pathname = url.pathname.replace(/\/$/, '')
  let destination = destinations[pathname]
  const project = /^\/settings\/projects\/([A-Za-z0-9_-]+)$/.exec(pathname)?.[1]
  if (project) destination = `/admin/projects/${project}`
  if (pathname === '/settings/daemon') {
    const tab = url.searchParams.get('tab')
    destination =
      tab === 'providers'
        ? '/environment/providers'
        : tab === 'profiles' || tab === 'config'
          ? '/environment/profiles'
          : '/environment'
  }
  if (!destination) return
  if (pathname === '/settings/daemon' || pathname === '/settings/daemon-defaults') url.searchParams.delete('tab')
  url.searchParams.delete('route')
  throw redirect({ href: `${destination}${url.search}${url.hash}`, reloadDocument: true, replace: true })
}
