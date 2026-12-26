import { Link } from '@tanstack/react-router'
import { ExternalLink } from 'lucide-react'
import type { Ref } from 'react'

import { objectParticle } from '@/domain/korean-particle'
import { Alert } from '@/ui/alert'

import type { CatalogKind } from './catalog-notice'
import { saveBlockerClass } from './save-blocker'
import { pendingMessage, type PendingProposals } from './use-pending-proposals'

export const PENDING_ID = 'catalog-pending'

export function PendingProposalNotice({
  ref,
  state,
  kind,
  projectId,
  itemId,
}: {
  ref: Ref<HTMLDivElement>
  state: PendingProposals
  kind: CatalogKind
  projectId: string
  itemId: string
}) {
  const message = pendingMessage(state)
  const only = state.rejection === null && state.items.length === 1 ? state.items[0] : undefined
  const linkProps = {
    target: '_blank',
    // 새 탭이 로그인한 탭의 정보를 이어받아야 한다.
    rel: 'opener',
    'aria-label': '제안 보기 (새 탭)',
    className: 'text-link inline-flex h-5 items-center gap-1 underline underline-offset-4',
    children: (
      <>
        제안 보기
        <ExternalLink aria-hidden="true" className="size-3.5" />
      </>
    ),
  }
  return (
    <Alert
      ref={ref}
      id={PENDING_ID}
      role="group"
      variant="warning"
      tabIndex={-1}
      aria-labelledby={`${PENDING_ID}-title`}
      data-save-blocker=""
      className={saveBlockerClass}
    >
      <p id={`${PENDING_ID}-title`} className="min-w-0 flex-auto font-medium [overflow-wrap:anywhere]">
        {only ? (
          <>
            제안{' '}
            <span className="whitespace-nowrap">
              {only.proposalKey}
              {objectParticle(only.proposalKey)}
            </span>{' '}
            결정해야 저장할 수 있습니다.
          </>
        ) : (
          message
        )}
      </p>
      {only ? (
        <Link
          to="/proposals/$proposalId"
          params={{ proposalId: only.proposalId }}
          search={{ project: projectId }}
          {...linkProps}
        />
      ) : (
        <Link to="/proposals" search={{ project: projectId, entity: kind, targetId: itemId }} {...linkProps} />
      )}
    </Alert>
  )
}
