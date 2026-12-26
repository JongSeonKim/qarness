import { Clock, InboxIcon, TriangleAlert } from 'lucide-react'

import { AccountError } from '@/api/accounts'
import type { ProjectView } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { EmptyNotice } from '@/ui/empty-notice'
import { RetryError } from '@/ui/retry-error'

export interface Scope {
  user: string
  project: ProjectView
}

type Area = 'list' | 'detail' | 'options' | 'projects'

export function Loading({ area }: { area: Area }) {
  const description =
    area === 'list'
      ? '이 프로젝트의 회차가 표시될 때까지 잠시 기다려 주세요.'
      : area === 'detail'
        ? '이 회차의 TC와 실행 기록이 표시될 때까지 잠시 기다려 주세요.'
        : '목록이 표시될 때까지 잠시 기다려 주세요.'
  return <EmptyNotice icon={Clock} title="불러오는 중" description={description} role="status" bordered={false} />
}

const failureTitles = {
  list: '목록을 불러오지 못했습니다.',
  detail: '회차 상세를 불러오지 못했습니다.',
  options: '회차 정보를 불러오지 못했습니다.',
  projects: '프로젝트 목록을 불러오지 못했습니다.',
}

export function RefreshFailure({ area, busy, retry }: { area: 'list' | 'detail'; busy: boolean; retry: () => void }) {
  return (
    <RetryError message={failureTitles[area]} busy={busy} onRetry={retry} restoreFocusWithin="[data-round-screen]" />
  )
}

export function Failure({ area, retry }: { area: Area; retry: () => void }) {
  const items = { list: '회차 목록을', detail: '회차 상세를', options: '목록을', projects: '프로젝트 목록을' }
  return (
    <EmptyNotice
      icon={TriangleAlert}
      title={failureTitles[area]}
      description={`연결 상태를 확인한 뒤 ${items[area]} 다시 불러오세요.`}
      role="alert"
      titleClassName="text-red-700"
      action={
        <Button
          type="button"
          variant="outline"
          onClick={(event) => {
            const section = event.currentTarget.closest<HTMLElement>('[data-round-screen]')
            const target = section?.querySelector<HTMLElement>('h1[tabindex]') ?? section
            target?.focus()
            retry()
          }}
        >
          다시 시도
        </Button>
      }
    />
  )
}

export function Refusal({ error, focusable }: { error?: unknown; focusable?: boolean }) {
  const missing = !error || (error instanceof AccountError && error.code === 'NOT_FOUND')
  return (
    <EmptyNotice
      icon={InboxIcon}
      title={missing ? '프로젝트 또는 회차를 찾을 수 없습니다.' : '접근 권한이 없습니다.'}
      description="접근이 필요하면 관리자에게 문의하세요."
      role="alert"
      bordered={!missing}
      focusable={focusable}
    />
  )
}
