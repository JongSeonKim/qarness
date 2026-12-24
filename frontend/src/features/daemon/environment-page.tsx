import { Link } from '@tanstack/react-router'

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

function Status({ view, disconnected }: { view: EnvironmentView; disconnected: boolean }) {
  // 서버에 닿지 않으면 마지막으로 읽은 값을 남기고 새 실행 판정과 해결 링크만 거둔다.
  const state = disconnected ? connectionState(view) : runState(view)
  const issue = disconnected ? null : isolationIssue(view)
  const verdict = disconnected ? { text: offlineVerdict, link: null } : runVerdict(view)
  const update = disconnected ? null : updateNotice(view)
  const properties = [
    ['PC', view.deviceName ?? unknownValue],
    ['PC 연결', connectionState(view).label],
    ['마지막 확인', lastSeenLabel(view)],
    ['운영체제', platformLabel(view)],
    ['버전', versionLabel(view)],
    ['PC 점검', isolationLabel(view)],
    ['실행 기본', disconnected ? unknownValue : tcRoleLabel(view)],
    ['검토 기본', disconnected && !view.reviewHeld ? unknownValue : reviewRoleLabel(view)],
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
        {properties.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-muted-foreground text-xs leading-4">{label}</dt>
            <dd className="mt-0.5 text-sm leading-5 [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
      {view.reviewHeld && (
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

export function EnvironmentPage() {
  const { disconnected, userId } = useEnvironment()
  // PC가 없는 계정으로 들어와도 표시를 지우도록 화면에서 읽는다.
  const interrupted = useInterruptedDisconnect(userId)
  return (
    <EnvironmentFrame heading="실행 환경">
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
