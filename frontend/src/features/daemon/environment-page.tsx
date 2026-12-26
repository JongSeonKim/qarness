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
  runBlockState,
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
import { Popover, PopoverContent, PopoverTrigger } from '@/ui/popover'
import { SectionCard } from '@/ui/section-card'

import { DeviceHistory } from './device-history'
import { EnvironmentFrame } from './environment-frame'
import { useInterruptedDisconnect } from './interrupted-disconnect'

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
  // 서버에 닿지 않으면 마지막으로 읽은 연결 상태를 배지에 올린다.
  const connection = connectionState(view)
  const block = disconnected ? null : runBlockState(view)
  const state = block ?? connection
  const issue = disconnected ? null : isolationIssue(view)
  const verdict = disconnected ? { text: offlineVerdict, link: null } : runVerdict(view)
  const update = disconnected ? null : updateNotice(view)
  const isolation = isolationLabel(view)
  const properties: [label: string, value: string | null, help?: ReactNode][] = [
    ['PC', view.deviceName ?? unknownValue],
    ['PC 연결', block ? connection.label : null],
    ['마지막 확인', lastSeenLabel(view)],
    ['운영체제', platformLabel(view)],
    ['버전', versionLabel(view)],
    ['실행 환경 상태', isolation === '정상' ? null : isolation],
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
        {properties.map(
          ([label, value, help]) =>
            value !== null && (
              <div key={label} className="min-w-0">
                <dt className="text-muted-foreground flex items-center gap-1 text-xs leading-5">
                  {label}
                  {help}
                </dt>
                <dd className="mt-0.5 text-sm leading-5 [overflow-wrap:anywhere]">{value}</dd>
              </div>
            ),
        )}
      </dl>
    </SectionCard>
  )
}

export function EnvironmentPage() {
  const { disconnected, userId } = useEnvironment()
  // PC가 없는 계정으로 들어와도 표시를 지우도록 화면에서 읽는다.
  const interrupted = useInterruptedDisconnect(userId)
  return (
    <EnvironmentFrame heading="실행 환경" previousPc>
      {(view) =>
        view.connection === 'none' ? (
          <NotConnected view={view} />
        ) : (
          <>
            <Status view={view} disconnected={disconnected} />
            <DeviceHistory view={view} returned={interrupted.returned} onReopen={interrupted.dismiss} />
          </>
        )
      }
    </EnvironmentFrame>
  )
}
