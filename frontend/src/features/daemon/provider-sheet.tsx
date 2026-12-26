import { Link } from '@tanstack/react-router'
import { PlugIcon } from 'lucide-react'
import { type ReactNode, useState } from 'react'

import type { EnvironmentView } from '@/api/schema.gen'
import { effortLabels, providerLabels, type ProviderName } from '@/domain/environment'
import { modelOptions } from '@/domain/model-options'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { EmptyNotice } from '@/ui/empty-notice'
import { lockedButtonClass } from '@/ui/form'
import { SectionCard } from '@/ui/section-card'

import { profileLabel } from './profile-label'
import { SettingsSheet, SheetBody, SheetFooter, SheetHead } from './settings-sheet'
import { useSheetRoute } from './sheet-route'

export function ProviderMark({ provider }: { provider: ProviderName | null }) {
  return (
    <span
      aria-hidden="true"
      className="bg-muted grid size-8 shrink-0 place-items-center rounded-md text-[11px] font-semibold"
    >
      {provider === 'claude' ? 'CL' : provider === 'codex' ? 'CX' : '–'}
    </span>
  )
}

const roleLabels = { tc: '실행', review: '검토' }
const supportLabels = { ready: '지원', unsupported: '미지원', unknown: '확인 중' }

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <SectionCard className="shrink-0 gap-2" aria-label={title}>
      <h3 className="text-sm leading-5 font-semibold">{title}</h3>
      {children}
    </SectionCard>
  )
}

const note = 'text-muted-foreground text-xs leading-4'
const linkClass = 'text-link underline underline-offset-4'

function Detail({
  view,
  provider: id,
  offlineId,
  toggle,
}: {
  view: EnvironmentView
  provider: ProviderName
  offlineId: string
  toggle: ReactNode
}) {
  const provider = view.providers[id]
  const connected = view.connection === 'connected'
  const loggedIn = provider.login === 'authenticated'
  const capacity = connected && loggedIn ? view.slots?.byProvider[id] : null
  // 상세는 역할을 가리지 않고 고를 수 있는 모델을 그대로 보인다.
  const models = modelOptions(provider, ['tc', 'review'])
  const related = view.profiles.filter((profile) => profile.value?.provider === id)
  return (
    <>
      <Card title="설치와 로그인">
        {!connected && (
          <p id={offlineId} className={note}>
            실행 환경 연결 필요
          </p>
        )}
        <div className="flex items-center justify-between gap-2">
          <p className="min-w-0 [overflow-wrap:anywhere]">
            {provider.installation === 'missing'
              ? '설치되지 않음'
              : provider.installation === 'unknown'
                ? '설치 확인할 수 없음'
                : `버전 ${provider.cliVersion}`}{' '}
            · {loggedIn ? '로그인됨' : provider.login === 'login_required' ? '로그인 필요' : '로그인 확인할 수 없음'}
          </p>
          {toggle}
        </div>
        {provider.login === 'login_required' && (
          <>
            <p>연결한 PC에서 프로바이더에 로그인한 뒤 상태를 다시 확인하세요.</p>
            <Link to="/settings/help" hash="login-required" className={linkClass}>
              로그인 방법
            </Link>
          </>
        )}
        {provider.installation === 'missing' && (
          <>
            <p>연결한 PC에 이 프로바이더를 설치하세요.</p>
            <Link to="/settings/help" hash="s-install" className={linkClass}>
              설치 안내
            </Link>
          </>
        )}
      </Card>
      {(loggedIn || provider.login === 'login_required') && (
        <Card title="지원하는 역할">
          <p>
            {loggedIn
              ? (['tc', 'review'] as const)
                  .map((role) => `${roleLabels[role]} ${supportLabels[provider.roles[role]]}`)
                  .join(' · ')
              : '로그인한 뒤 확인할 수 있습니다.'}
          </p>
        </Card>
      )}
      <Card title="동시 실행">
        {capacity ? (
          <>
            <p>
              {capacity.used}/{capacity.total}
            </p>
            <p className={note}>관측 {formatDateTime(view.slots!.observedAt)} · 이 PC의 다른 작업도 포함합니다.</p>
          </>
        ) : (
          <p>확인할 수 없음</p>
        )}
      </Card>
      <Card title="구독 사용량">
        <p>확인할 수 없음</p>
        <p className={note}>프로바이더의 사용량 화면에서 확인하세요.</p>
      </Card>
      <Card title="사용 가능한 모델">
        {models.length > 0 ? (
          <ul className="flex flex-col gap-1.5">
            {models.map((model) => (
              <li key={model.id} className="[overflow-wrap:anywhere]">
                {model.id}
                <div className={note}>
                  {model.efforts
                    .map((effort) => effortLabels[effort] + (model.defaultEffort === effort ? '(기본)' : ''))
                    .join(' · ')}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p>{provider.enabled ? '사용 가능한 모델을 확인하지 못했습니다.' : '프로바이더가 꺼져 있습니다.'}</p>
        )}
      </Card>
      <Card title="사용하는 Agent 프로필">
        {related.length > 0 ? (
          <>
            <ul className="flex flex-col gap-1.5">
              {related.map((profile) => (
                <li key={profile.profileId} className="[overflow-wrap:anywhere]">
                  {profileLabel(profile)}
                </li>
              ))}
            </ul>
            <Link to="/environment/profiles" search={{}} className={linkClass}>
              Agent 프로필 열기
            </Link>
          </>
        ) : (
          <p>이 프로바이더를 쓰는 프로필이 없습니다.</p>
        )}
      </Card>
    </>
  )
}

export function ProviderSheet({
  view,
  selected,
  offlineId,
  saving,
  covered,
  renderSwitch,
}: {
  view: EnvironmentView
  selected?: string
  offlineId: string
  /** 켜고 끄기를 보내는 중이다. 그동안은 닫지 않는다. */
  saving: boolean
  /** 위에 확인 창이 있다. */
  covered: boolean
  renderSwitch: (provider: ProviderName) => ReactNode
}) {
  const route = useSheetRoute('/environment/providers')
  // 닫히는 동안에도 마지막으로 연 내용을 둔다.
  const [shown, setShown] = useState(selected)
  if (selected && selected !== shown) setShown(selected)
  const id = shown === 'claude' || shown === 'codex' ? shown : null
  const close = () => {
    if (!saving) route.close()
  }
  return (
    <SettingsSheet
      open={!!selected}
      onClose={close}
      returnFocusId={`provider-detail-${shown}`}
      fallbackFocusId="provider-detail-claude"
    >
      <SheetHead
        icon={PlugIcon}
        title={id ? providerLabels[id] : '프로바이더를 찾을 수 없습니다'}
        locked={saving}
        covered={covered}
        onClose={close}
      />
      <SheetBody>
        {id ? (
          <Detail view={view} provider={id} offlineId={offlineId} toggle={renderSwitch(id)} />
        ) : (
          <EmptyNotice
            icon={PlugIcon}
            description="지원하는 프로바이더는 Claude Code와 Codex CLI입니다."
            bordered={false}
          />
        )}
      </SheetBody>
      <SheetFooter>
        <Button variant="outline" type="button" className={lockedButtonClass} aria-disabled={saving} onClick={close}>
          닫기
        </Button>
      </SheetFooter>
    </SettingsSheet>
  )
}
