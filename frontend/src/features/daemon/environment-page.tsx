import { Link } from '@tanstack/react-router'

import { AccountError, isAccessDenied, isUnreachable } from '@/api/accounts'
import type { EnvironmentView } from '@/api/schema.gen'
import {
  connectionState,
  type EnvironmentTone,
  isolationIssue,
  isolationLabel,
  platformLabel,
  reviewHeld,
  reviewRoleLabel,
  runState,
  runVerdict,
  tcRoleLabel,
  unknownValue,
  updateNotice,
  versionLabel,
} from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { AccessDenied } from '@/ui/access-denied'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

const dot: Record<EnvironmentTone, string> = {
  success: 'bg-[var(--success-dot)]',
  warning: 'bg-[var(--warning-dot)]',
  danger: 'bg-[var(--danger-dot)]',
  neutral: 'bg-[var(--neutral-dot)]',
}

const offlineVerdict = '서버 연결이 복구되면 새 실행 여부를 확인할 수 있습니다.'

function NotConnected({ view }: { view: EnvironmentView }) {
  const state = connectionState(view)
  return (
    <SectionCard aria-labelledby="environment-status">
      <h2 id="environment-status" className="text-base leading-6 font-semibold">
        연결 상태
      </h2>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <span aria-hidden="true" className={`size-2 shrink-0 rounded-full ${dot[state.tone]}`} />
        <span role="status" className="text-sm leading-5 font-normal">
          {state.label}
        </span>
        <span className="min-w-0 grow text-sm leading-5 font-semibold">연결된 PC가 없습니다.</span>
        <Link
          to="/settings/help"
          hash="s-install"
          className="text-link ml-auto shrink-0 text-sm leading-5 underline underline-offset-4"
        >
          도움말 보기
        </Link>
      </div>
    </SectionCard>
  )
}

function Status({ view, disconnected }: { view: EnvironmentView; disconnected: boolean }) {
  // 서버에 닿지 않으면 마지막으로 읽은 값을 남기고 새 실행 판정과 해결 링크만 거둔다.
  const state = disconnected ? connectionState(view) : runState(view)
  const issue = disconnected ? null : isolationIssue(view)
  const verdict = disconnected ? { text: offlineVerdict, link: null } : runVerdict(view)
  const update = disconnected ? null : updateNotice(view)
  const connecting = connectionState(view).label === '연결 중'
  const properties = [
    ['PC', view.deviceName ?? unknownValue],
    ['PC 연결', connectionState(view).label],
    ['마지막 확인', !connecting && view.lastSeenAt ? formatDateTime(view.lastSeenAt) : unknownValue],
    ['운영체제', platformLabel(view)],
    ['버전', versionLabel(view)],
    ['PC 점검', isolationLabel(view)],
    ['실행 기본', disconnected ? unknownValue : tcRoleLabel(view)],
    ['검토 기본', disconnected && !reviewHeld(view) ? unknownValue : reviewRoleLabel(view)],
  ]
  return (
    <SectionCard aria-labelledby="environment-status">
      <h2 id="environment-status" className="text-base leading-6 font-semibold">
        연결 상태
      </h2>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <span role="status">
          <Badge variant={state.tone}>{state.label}</Badge>
        </span>
        {!issue && (
          <>
            <strong className="min-w-0 text-sm leading-5 font-semibold [overflow-wrap:anywhere]">{verdict.text}</strong>
            {verdict.link && <EnvironmentLinkView link={verdict.link} />}
          </>
        )}
      </div>
      {issue && (
        <p className="text-sm leading-5 [overflow-wrap:anywhere]">
          {issue.message} <EnvironmentLinkView link={issue.link} />
        </p>
      )}
      {update && <p className="text-sm leading-5">{update}</p>}
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
        {properties.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-muted-foreground text-xs leading-4">{label}</dt>
            <dd className="mt-0.5 text-sm leading-5 [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
      {reviewHeld(view) && (
        <p className="text-muted-foreground text-xs leading-4">
          실제 PC에서는 아직 AI 검토를 하지 않습니다. TC 실행과 사람 판단은 할 수 있습니다.{' '}
          <Link to="/settings/help" hash="review-held" className="text-link underline underline-offset-4">
            도움말 보기
          </Link>
        </p>
      )}
    </SectionCard>
  )
}

function Time({ value }: { value: string | null }) {
  return value ? <time dateTime={value}>{formatDateTime(value)}</time> : unknownValue
}

function DeviceHistory({ view }: { view: EnvironmentView }) {
  const active = view.history.find((device) => device.revokedAt === null)
  const previous = view.history
    .filter((device) => device.revokedAt !== null)
    .sort((left, right) => right.generation - left.generation)
  return (
    <SectionCard aria-labelledby="environment-devices">
      <h2 id="environment-devices" className="text-base leading-6 font-semibold">
        기기 기록
      </h2>
      {active && (
        <p className="text-sm leading-5 [overflow-wrap:anywhere]">
          {active.name} · 연결 시각 <Time value={active.approvedAt} />
        </p>
      )}
      {previous.length === 0 ? (
        <p className="text-muted-foreground text-sm leading-5">이전 기기가 없습니다.</p>
      ) : (
        <>
          <div className="overflow-hidden rounded-[14px] border max-[641px]:hidden">
            <Table aria-label="이전 기기">
              <TableHeader>
                <TableRow>
                  <TableHead>PC</TableHead>
                  <TableHead>연결 시각</TableHead>
                  <TableHead>비활성 시각</TableHead>
                  <TableHead>교체로 중단</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {previous.map((device) => (
                  <TableRow key={device.generation} className="h-10">
                    <TableCell className="[overflow-wrap:anywhere] whitespace-normal">{device.name}</TableCell>
                    <TableCell>
                      <Time value={device.approvedAt} />
                    </TableCell>
                    <TableCell>
                      <Time value={device.revokedAt} />
                    </TableCell>
                    <TableCell>{device.stoppedTc}건</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <ul aria-label="이전 기기" className="hidden flex-col gap-4 max-[641px]:flex">
            {previous.map((device) => (
              <li key={device.generation} className="flex min-w-0 flex-col gap-1">
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <strong className="text-sm leading-5 [overflow-wrap:anywhere]">{device.name}</strong>
                  <span className="text-muted-foreground text-xs leading-4">비활성</span>
                </div>
                <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
                  {[
                    ['연결 시각', <Time key="approved" value={device.approvedAt} />],
                    ['비활성 시각', <Time key="revoked" value={device.revokedAt} />],
                    ['교체로 중단', `${device.stoppedTc}건`],
                  ].map(([label, value], index) => (
                    <div key={index} className="min-w-0">
                      <dt className="text-muted-foreground text-xs leading-4">{label}</dt>
                      <dd className="mt-0.5 text-sm leading-5">{value}</dd>
                    </div>
                  ))}
                </dl>
              </li>
            ))}
          </ul>
        </>
      )}
    </SectionCard>
  )
}

/** 실행 환경 현황이다. 연결 상태와 기기 기록을 보인다. */
export function EnvironmentPage() {
  const { view, error, pending, disconnected, retry } = useEnvironment()
  // 읽은 값이 있는데 서버에 닿지 않으면 상단 띠만 알린다.
  const failed = !!error && !(view && isUnreachable(error))
  const failure =
    error instanceof AccountError && error.answered && error.code === 'UNAVAILABLE'
      ? '서버 상태를 확인할 수 없습니다'
      : '실행 환경 화면을 불러오지 못했습니다.'
  return (
    <section className="stack min-w-0">
      <h1>실행 환경</h1>
      {pending && <p role="status">실행 환경을 확인하는 중</p>}
      {isAccessDenied(error) ? (
        <AccessDenied />
      ) : (
        failed && (
          <>
            <p role="alert">{failure}</p>
            <div>
              <Button variant="outline" type="button" onClick={retry}>
                다시 시도
              </Button>
            </div>
          </>
        )
      )}
      {view?.connection === 'none' && <NotConnected view={view} />}
      {view && view.connection !== 'none' && (
        <>
          <Status view={view} disconnected={disconnected} />
          <DeviceHistory view={view} />
        </>
      )}
    </section>
  )
}
