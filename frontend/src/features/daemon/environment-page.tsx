import { Link } from '@tanstack/react-router'
import { InfoIcon } from 'lucide-react'
import { type ReactNode, useId, useRef } from 'react'

import type { EnvironmentView } from '@/api/schema.gen'
import {
  connectionState,
  isolationIssue,
  isolationLabel,
  lastSeenLabel,
  platformLabel,
  reviewRoleLabel,
  runState,
  runVerdict,
  tcRoleLabel,
  toneDotClass,
  unknownValue,
  updateNotice,
  versionLabel,
} from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { EnvironmentLinkView } from '@/domain/environment-link'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { EnvironmentFrame } from './environment-frame'

const offlineVerdict = '서버 연결이 복구되면 새 실행 여부를 확인할 수 있습니다.'

function NotConnected({ view }: { view: EnvironmentView }) {
  const state = connectionState(view)
  return (
    <SectionCard aria-labelledby="environment-status">
      <h2 id="environment-status" className="text-base leading-6 font-semibold">
        연결 상태
      </h2>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <span aria-hidden="true" className={`size-2 shrink-0 rounded-full ${toneDotClass[state.tone]}`} />
        <span className="text-sm leading-5 font-normal">{state.label}</span>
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

/** 누르면 초점을 받는 조작이다. 본문처럼 코드로만 초점을 받는 곳은 뺀다. */
const operable = 'a[href],button,input,select,textarea,summary,[tabindex]:not([tabindex="-1"])'

/** AI 검토 제공 전이라는 설명이다. 눌러서만 연다. */
function ReviewHelp() {
  const trigger = useRef<HTMLButtonElement>(null)
  // 바깥의 다른 조작을 눌러 닫으면 초점을 그 조작에 둔다.
  const movedAway = useRef(false)
  const textId = useId()
  return (
    // 버튼(24px)을 20px 칸에 겹쳐 칸 이름 줄의 높이를 옆 칸과 맞춘다.
    <span className="flex h-5 items-center">
      <Popover>
        <PopoverTrigger asChild>
          <Button ref={trigger} variant="ghost" size="icon-xs" aria-label="AI 검토 설명">
            <InfoIcon aria-hidden="true" className="size-3.5" />
          </Button>
        </PopoverTrigger>
        <PopoverContent
          align="end"
          aria-label="AI 검토 설명"
          aria-describedby={textId}
          className="text-foreground flex max-w-[calc(100vw-2rem)] flex-col gap-2 text-sm leading-5"
          onPointerDownOutside={(event) => {
            const pressed = (event.target as Element).closest(operable)
            movedAway.current = pressed !== null && pressed !== trigger.current
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            if (!movedAway.current) trigger.current?.focus()
            movedAway.current = false
          }}
        >
          <p id={textId}>
            AI 검토는 다른 AI가 실행 결과를 다시 확인하는 기능입니다. 제공하기 전까지는 사람이 결과를 판단합니다.
          </p>
          <p>
            <Link to="/settings/help" hash="review-held" className="text-link underline underline-offset-4">
              도움말 보기
            </Link>
          </p>
        </PopoverContent>
      </Popover>
    </span>
  )
}

function Status({ view, disconnected }: { view: EnvironmentView; disconnected: boolean }) {
  // 서버에 닿지 않으면 마지막으로 읽은 값을 남기고 새 실행 판정과 해결 링크만 거둔다.
  const state = disconnected ? connectionState(view) : runState(view)
  const issue = disconnected ? null : isolationIssue(view)
  const verdict = disconnected ? { text: offlineVerdict, link: null } : runVerdict(view)
  const update = disconnected ? null : updateNotice(view)
  const properties: [label: string, value: string, help?: ReactNode][] = [
    ['PC', view.deviceName ?? unknownValue],
    ['PC 연결', connectionState(view).label],
    ['마지막 확인', lastSeenLabel(view)],
    ['운영체제', platformLabel(view)],
    ['버전', versionLabel(view)],
    ['PC 점검', isolationLabel(view)],
    ['TC 실행 기본 모델', tcRoleLabel(view, disconnected)],
    ['AI 검토 기본 모델', reviewRoleLabel(view, disconnected), view.reviewHeld && <ReviewHelp />],
  ]
  return (
    <SectionCard aria-labelledby="environment-status">
      <h2 id="environment-status" className="text-base leading-6 font-semibold">
        연결 상태
      </h2>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <Badge variant={state.tone}>{state.label}</Badge>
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
        {properties.map(([label, value, help]) => (
          <div key={label} className="min-w-0">
            <dt className="text-muted-foreground flex items-center gap-1 text-xs leading-5">
              {label}
              {help}
            </dt>
            <dd className="mt-0.5 text-sm leading-5 [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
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

export function EnvironmentPage() {
  const { disconnected } = useEnvironment()
  return (
    <EnvironmentFrame heading="실행 환경">
      {(view) =>
        view.connection === 'none' ? (
          <NotConnected view={view} />
        ) : (
          <>
            <Status view={view} disconnected={disconnected} />
            <DeviceHistory view={view} />
          </>
        )
      }
    </EnvironmentFrame>
  )
}
