import { useQuery } from '@tanstack/react-query'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { showHelpReason } from './help-location'

export function HelpContent() {
  const [standalone] = useState(() => Boolean(document.getElementById('help-fallback')))
  const host = useRef<HTMLDivElement>(null)
  const help = useQuery({
    queryKey: ['public-help'],
    enabled: !standalone,
    queryFn: async ({ signal }) => {
      const response = await fetch('/settings/help', { signal, cache: 'no-store' })
      if (!response.ok) throw new Error('help unavailable')
      const text = await response.text()
      const node = new DOMParser().parseFromString(text, 'text/html').getElementById('public-help')
      if (!node) throw new Error('help unavailable')
      return node.outerHTML
    },
    staleTime: Infinity,
    retry: false,
  })

  useLayoutEffect(() => {
    const parent = standalone ? document.getElementById('help-fallback') : null
    const source =
      parent?.querySelector('#public-help') ??
      (help.data ? new DOMParser().parseFromString(help.data, 'text/html').getElementById('public-help') : null)
    const destination = host.current
    if (!source || !destination) return
    destination.append(source)
    if (parent) parent.hidden = true
    showHelpReason()
    return () => {
      if (parent) {
        parent.append(source)
        parent.hidden = window.location.pathname !== '/settings/help'
      } else {
        destination.removeChild(source)
      }
    }
  }, [standalone, help.data])

  useEffect(() => {
    window.addEventListener('hashchange', showHelpReason)
    return () => window.removeEventListener('hashchange', showHelpReason)
  }, [])

  return (
    <>
      <div ref={host} />
      {help.isError && (
        <p role="alert">
          도움말을 열 수 없습니다. <a href="/settings/help">다시 열기</a>
        </p>
      )}
    </>
  )
}
