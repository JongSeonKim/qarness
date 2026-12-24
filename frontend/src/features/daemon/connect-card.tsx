import { Link } from '@tanstack/react-router'
import type { ReactNode, Ref } from 'react'

import { EntryCard } from '@/ui/entry-card'

export function ConnectCard({ headingRef, children }: { headingRef?: Ref<HTMLHeadingElement>; children: ReactNode }) {
  return (
    <EntryCard wide>
      <div className="stack min-w-0">
        <h1 ref={headingRef} tabIndex={-1} className="outline-none focus-visible:outline-none">
          PC 연결
        </h1>
        {children}
      </div>
    </EntryCard>
  )
}

export function HelpLink({ hash, label = '도움말 보기' }: { hash: string; label?: string }) {
  return (
    <Link to="/settings/help" hash={hash} className="text-link text-sm leading-5 underline underline-offset-4">
      {label}
    </Link>
  )
}
