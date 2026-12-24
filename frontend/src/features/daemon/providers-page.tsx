import { Link } from '@tanstack/react-router'
import { ChevronRightIcon } from 'lucide-react'
import { useRef, useState } from 'react'
import { toast } from 'sonner'

import { changeProvider } from '@/api/daemon'
import type { EnvironmentView, ProviderView } from '@/api/schema.gen'
import { ConnectionNotice } from '@/domain/connection-notice'
import { providerIds, providerLabels, type ProviderName } from '@/domain/environment'
import { connectionNoticeId, useEnvironment } from '@/domain/environment-context'
import { modelOptions, type Role } from '@/domain/model-options'
import { Button } from '@/ui/button'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { Switch } from '@/ui/switch'

import { EnvironmentFrame } from './environment-frame'
import { ProviderMark, ProviderSheet } from './provider-sheet'
import { confirmNoticeId, sheetNoticeId, sheetState } from './sheet-route'
import { refusalCode, useSettingsWrite, writeProblem } from './use-settings-write'

const offlineId = 'providers-offline'
const sheetOfflineId = 'provider-sheet-offline'
const dialogOfflineId = 'provider-confirm-offline'
const inUse = '참조 중인 작업이 있어 끌 수 없습니다. 작업이 끝난 뒤 다시 시도하세요.'
const changed = '상태가 바뀌었습니다. 내용을 확인하고 다시 눌러 주세요.'

/** 사용자가 끄기를 누를 때 본 값이다. 서버는 이 값이 지금과 같을 때만 끈다. */
interface Confirmation {
  provider: ProviderName
  deviceId: string
  generation: number
  revision: number
  affected: Role[]
  message: string | null
  /** 참조 중인 작업이 있어 거절됐다. 다시 누를 수 없다. */
  refused: boolean
}

function affectedRoles(view: EnvironmentView, provider: ProviderName): Role[] {
  return view.profiles.flatMap((profile) =>
    profile.kind !== 'custom' && profile.value?.provider === provider
      ? [profile.kind === 'tc_default' ? 'tc' : 'review']
      : [],
  )
}

function confirmationOf(view: EnvironmentView, provider: ProviderName, message: string | null = null): Confirmation {
  return {
    provider,
    deviceId: view.deviceId!,
    generation: view.generation,
    revision: view.providers[provider].revision,
    affected: affectedRoles(view, provider),
    message,
    refused: false,
  }
}

function summary(provider: ProviderView) {
  if (provider.installation === 'missing') return '설치되지 않음'
  if (provider.installation === 'unknown') return '확인할 수 없음'
  if (provider.login === 'login_required') return '로그인 필요'
  if (provider.login === 'unknown') return `${provider.cliVersion} · 로그인 확인할 수 없음`
  if (!provider.enabled) return `${provider.cliVersion} · 프로바이더가 꺼져 있습니다`
  // 상세의 「사용 가능한 모델」과 같은, 고를 수 있는 모델의 수다.
  return `${provider.cliVersion} · 모델 ${modelOptions(provider, ['tc', 'review']).length}개`
}

export function ProvidersPage({ selected }: { selected?: string }) {
  return (
    <EnvironmentFrame heading="프로바이더">{(view) => <Providers view={view} selected={selected} />}</EnvironmentFrame>
  )
}

function Providers({ view, selected }: { view: EnvironmentView; selected?: string }) {
  const { disconnected } = useEnvironment()
  const { send, reread, stale } = useSettingsWrite()
  const [busy, setBusy] = useState<ProviderName | null>(null)
  const sending = useRef(false)
  const [dialog, setDialog] = useState<Confirmation | null>(null)
  const returnFocus = useRef<HTMLElement | null>(null)
  const connected = view.connection === 'connected'

  async function apply(target: Confirmation, enabled: boolean, fromDialog: boolean) {
    if (sending.current) return
    const id = target.provider
    sending.current = true
    setBusy(id)
    const body = {
      deviceId: target.deviceId,
      generation: target.generation,
      expectedRevision: target.revision,
      enabled,
      ...(!enabled && target.affected.length > 0 && { acknowledgedDefaults: target.affected }),
    }
    try {
      await send([id, body], (key) => changeProvider(id, body, key))
      await reread()
      if (stale()) return
      setDialog(null)
      toast(enabled ? '프로바이더 사용을 켰습니다.' : '프로바이더 사용을 껐습니다.')
    } catch (error) {
      const code = refusalCode(error)
      const latest = code === 'STALE_REVISION' || code === 'STALE_GENERATION' ? await reread() : undefined
      if (stale()) return
      const message = code === 'PROVIDER_IN_USE' ? inUse : code === 'STALE_REVISION' ? changed : writeProblem(code)
      if (code === 'PROVIDER_IN_USE') {
        setDialog({ ...target, message, refused: true })
      } else if (latest?.providers[id].enabled === enabled) {
        // 다른 곳에서 이미 바꿨다. 다시 누르면 거꾸로 바뀐다.
        setDialog(null)
        toast(`${providerLabels[id]} 사용이 이미 ${enabled ? '켜져' : '꺼져'} 있습니다.`)
      } else if (latest?.deviceId && !enabled && latest.providers[id].enabled) {
        // 끄려던 대상이 바뀌었으면 다시 읽은 값으로 다시 확인한다.
        setDialog(confirmationOf(latest, id, message))
      } else if (fromDialog && !latest) {
        setDialog({ ...target, message })
      } else {
        setDialog(null)
        toast.error(message)
      }
    } finally {
      sending.current = false
      setBusy(null)
    }
  }

  function toggle(id: ProviderName, noticeId: string) {
    if (disconnected) {
      document.getElementById(noticeId)?.focus()
      return
    }
    if (!connected || sending.current) return
    const target = confirmationOf(view, id)
    const { enabled } = view.providers[id]
    returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (enabled && target.affected.length > 0) setDialog(target)
    else void apply(target, !enabled, false)
  }

  function renderSwitch(id: ProviderName, inSheet: boolean) {
    const provider = view.providers[id]
    if (provider.installation === 'missing') return null
    const noticeId = inSheet ? sheetNoticeId : connectionNoticeId
    return (
      <Switch
        aria-label={`${providerLabels[id]} 사용`}
        checked={provider.enabled}
        aria-disabled={!connected || disconnected || busy !== null}
        aria-describedby={disconnected ? noticeId : !connected ? (inSheet ? sheetOfflineId : offlineId) : undefined}
        onCheckedChange={() => toggle(id, noticeId)}
      />
    )
  }

  return (
    <>
      {!connected && (
        <p id={offlineId} className="text-muted-foreground text-xs leading-4">
          실행 환경 연결 필요
        </p>
      )}
      <ul aria-label="프로바이더" className="bg-card divide-y overflow-hidden rounded-[14px] border">
        {providerIds.map((id) => (
          <li key={id} className="flex min-h-16 items-center gap-2 px-3 py-2">
            <ProviderMark provider={id} />
            <div className="min-w-0 flex-auto">
              <strong className="block text-sm leading-5 font-semibold">{providerLabels[id]}</strong>
              <span className="text-muted-foreground block text-xs leading-4 [overflow-wrap:anywhere]">
                {summary(view.providers[id])}
              </span>
            </div>
            {renderSwitch(id, false)}
            <Button asChild variant="ghost" size="icon" className="text-foreground shrink-0">
              <Link
                id={`provider-detail-${id}`}
                to="/environment/providers"
                search={{ provider: id }}
                state={sheetState}
                resetScroll={false}
                aria-label={`${providerLabels[id]} 상세`}
              >
                <ChevronRightIcon aria-hidden="true" />
              </Link>
            </Button>
          </li>
        ))}
      </ul>
      <ProviderSheet
        view={view}
        selected={selected}
        offlineId={sheetOfflineId}
        saving={busy !== null}
        covered={dialog !== null}
        renderSwitch={(id) => renderSwitch(id, true)}
      />
      <Dialog open={dialog !== null} onOpenChange={(open) => !open && !sending.current && setDialog(null)}>
        {dialog && (
          <DialogContent
            aria-describedby={undefined}
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              if (returnFocus.current?.isConnected) returnFocus.current.focus()
            }}
          >
            <DialogHeader>
              <DialogTitle>
                {dialog.refused
                  ? '프로바이더 사용을 끌 수 없습니다'
                  : `${providerLabels[dialog.provider]} 사용을 끌까요?`}
              </DialogTitle>
            </DialogHeader>
            <DialogBody className="text-sm leading-5">
              <ConnectionNotice id={confirmNoticeId} className="m-0" />
              {!connected && !dialog.refused && <p id={dialogOfflineId}>실행 환경 연결 필요</p>}
              {dialog.message && <p role="alert">{dialog.message}</p>}
              {!dialog.refused && (
                <>
                  <p>이 프로바이더의 프로필은 보존되지만 새 요청에 사용할 수 없습니다.</p>
                  {dialog.affected.includes('tc') && (
                    <p>TC 실행 기본 프로필이 이 프로바이더를 씁니다. 끄면 이 프로필을 쓰는 새 TC 실행이 막힙니다.</p>
                  )}
                  {dialog.affected.includes('review') && (
                    <p>
                      {view.reviewHeld
                        ? `AI 검토 기본 프로필${dialog.affected.includes('tc') ? '도' : '이'} 이 프로바이더를 쓰지만, AI 검토는 아직 제공하지 않아 지금은 영향이 없습니다.`
                        : 'AI 검토 기본 프로필이 이 프로바이더를 씁니다. 끄면 이 프로필을 쓰는 새 검토는 준비될 때까지 대기합니다.'}
                    </p>
                  )}
                </>
              )}
            </DialogBody>
            <DialogFooter>
              <Button variant="outline" type="button" onClick={() => !sending.current && setDialog(null)}>
                {dialog.refused ? '닫기' : '취소'}
              </Button>
              {!dialog.refused && (
                <Button
                  type="button"
                  className={lockedButtonClass}
                  aria-disabled={!connected || disconnected || busy !== null}
                  aria-describedby={disconnected ? confirmNoticeId : !connected ? dialogOfflineId : undefined}
                  onClick={() => {
                    if (disconnected) document.getElementById(confirmNoticeId)?.focus()
                    else if (connected) void apply(dialog, false, true)
                  }}
                >
                  사용 끄기
                </Button>
              )}
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  )
}
