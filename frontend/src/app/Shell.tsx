import * as Tooltip from '@radix-ui/react-tooltip'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Outlet, useLocation } from '@tanstack/react-router'

import { logout } from '@/api/console'
import { currentUserQuery } from '@/api/queries'
import { useSubmission } from '@/features/auth/useSubmission'
import { Badge } from '@/ui/Badge'
import { Button } from '@/ui/Button'
import { Dialog } from '@/ui/Dialog'
import { FormError } from '@/ui/Feedback'

const pages = [
  { to: '/', label: '홈' },
  { to: '/tc', label: 'TC' },
  { to: '/tools', label: 'Tool' },
] as const

export function Shell() {
  const session = useQuery(currentUserQuery)
  const queryClient = useQueryClient()
  const { pathname } = useLocation()
  const { run, error, pending } = useSubmission()

  if (!session.data) return null

  const { accountId, email } = session.data
  const title = pages.find((page) => page.to === pathname)?.label ?? '페이지를 찾을 수 없습니다.'

  function signOut() {
    void run(async () => {
      await logout(accountId)
      queryClient.setQueryData(currentUserQuery.queryKey, null)
    })
  }

  return (
    <div className="grid min-h-dvh grid-cols-[220px_minmax(0,1fr)]">
      <aside className="border-r border-line bg-side px-3 py-4">
        <p className="px-3 text-2xl font-bold text-ink">qarness</p>
        <nav aria-label="주 메뉴" className="mt-6 flex flex-col gap-1">
          {pages.map(({ to, label }) => (
            <Link
              key={to}
              to={to}
              activeOptions={{ exact: true }}
              className="flex min-h-9 items-center rounded-md px-3 font-semibold hover:bg-white aria-[current=page]:bg-tone-blue-bg aria-[current=page]:text-tone-blue-fg"
            >
              {label}
            </Link>
          ))}
        </nav>
      </aside>
      <div className="min-w-0">
        <header className="flex min-h-12 flex-wrap items-center justify-between gap-2 border-b border-line bg-white px-6 py-2">
          <h1 className="text-2xl font-bold text-ink">{title}</h1>
          <div className="flex flex-wrap items-center gap-2">
            <Tooltip.Provider delayDuration={200}>
              <Tooltip.Root>
                <Tooltip.Trigger asChild>
                  <Badge role="group" aria-label="대몬 연결 안 됨" tabIndex={0} aria-describedby="daemon-description">
                    <span aria-hidden="true" className="size-2 rounded-full bg-muted" />
                    <span>
                      <span className="hidden min-[853px]:inline">대몬 </span>연결 안 됨
                    </span>
                  </Badge>
                </Tooltip.Trigger>
                <Tooltip.Portal>
                  <Tooltip.Content
                    sideOffset={6}
                    className="max-w-[250px] rounded-md border border-line bg-white p-3 text-sm text-sub shadow-md"
                  >
                    <p>연결된 대몬이 없습니다.</p>
                    <p>이 환경에서는 아직 대몬을 연결할 수 없습니다.</p>
                  </Tooltip.Content>
                </Tooltip.Portal>
              </Tooltip.Root>
              <p id="daemon-description" className="sr-only">
                연결된 대몬이 없습니다. 이 환경에서는 아직 대몬을 연결할 수 없습니다.
              </p>
            </Tooltip.Provider>
            <Dialog trigger={<Button>설정 및 계정</Button>} title="설정 및 계정" description={email}>
              {Boolean(error) && <FormError>로그아웃하지 못했습니다. 다시 시도하세요.</FormError>}
              <Button onClick={signOut} disabled={pending}>
                {pending ? '로그아웃하는 중' : '로그아웃'}
              </Button>
            </Dialog>
          </div>
        </header>
        <main className="p-6">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
