import { Link } from '@tanstack/react-router'

import type { EnvironmentLink } from './environment'

const linkClass = 'text-link text-sm leading-5 whitespace-nowrap underline underline-offset-4'

/** 상태마다 하나인 해결 링크다. */
export function EnvironmentLinkView({ link }: { link: EnvironmentLink }) {
  if (link.to === 'providers') {
    return (
      <Link to="/environment/providers" search={{ provider: link.provider }} className={linkClass}>
        {link.label}
      </Link>
    )
  }
  if (link.to === 'environment') {
    return (
      <Link to="/environment" className={linkClass}>
        {link.label}
      </Link>
    )
  }
  if (link.to === 'profiles') {
    return (
      <Link to="/environment/profiles" search={{ profile: link.profile }} className={linkClass}>
        {link.label}
      </Link>
    )
  }
  return (
    <Link
      to="/settings/help"
      search={link.reason ? ({ reason: link.reason } as never) : undefined}
      hash={link.hash}
      className={linkClass}
    >
      {link.label}
    </Link>
  )
}
