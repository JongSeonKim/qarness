import { type RefObject, useEffect, useId, useRef, useState } from 'react'
import { toast } from 'sonner'

import { isSessionExpired, tabUser } from '@/api/accounts'
import { revokeDevice } from '@/api/daemon'
import type { DeviceHistory as Device, EnvironmentView } from '@/api/schema.gen'
import { ConnectionNotice } from '@/domain/connection-notice'
import { unknownValue } from '@/domain/environment'
import { useEnvironment, useServerConnection } from '@/domain/environment-context'
import { loginLostMessage } from '@/domain/failure-messages'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { SectionCard } from '@/ui/section-card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/ui/table'

import { noteInterruptedDisconnect } from './interrupted-disconnect'
import { confirmNoticeId } from './sheet-route'
import { refusalCode, useSettingsWrite } from './use-settings-write'

const failedMessage = '연결을 해제하지 못했습니다. 다시 시도하세요.'
const changedMessage = '그사이 PC 연결이 바뀌어 해제하지 않았습니다. PC 기록을 다시 확인하세요.'

function Time({ value }: { value: string | null }) {
  return value ? <time dateTime={value}>{formatDateTime(value)}</time> : unknownValue
}

export function DeviceHistory({
  view,
  returned,
  onReopen,
}: {
  view: EnvironmentView
  returned: boolean
  onReopen: () => void
}) {
  const current = view.history.find((device) => device.generation === view.generation)
  const previous = view.history
    .filter((device) => device !== current && device.revokedAt !== null)
    .sort((left, right) => right.generation - left.generation)
  const heading = useRef<HTMLHeadingElement>(null)
  return (
    <SectionCard aria-labelledby="environment-devices">
      <h2 ref={heading} id="environment-devices" tabIndex={-1} className="text-base leading-6 font-semibold">
        PC 기록
      </h2>
      {current && (
        <p className="text-sm leading-5 [overflow-wrap:anywhere]">
          {current.name} · 연결 시각 <Time value={current.approvedAt} />
        </p>
      )}
      <Disconnect view={view} device={current} fallback={heading} returned={returned} onReopen={onReopen} />
      {previous.length > 0 && (
        <>
          <div className="overflow-hidden rounded-[14px] border max-[641px]:hidden">
            <Table aria-label="이전 PC">
              <TableHeader>
                <TableRow>
                  <TableHead>PC</TableHead>
                  <TableHead>연결 시각</TableHead>
                  <TableHead>비활성 시각</TableHead>
                  <TableHead className="text-center">교체로 중단</TableHead>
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
                    <TableCell className="text-center">{device.stoppedTc}건</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <ul aria-label="이전 PC" className="hidden flex-col gap-4 max-[641px]:flex">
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

function Disconnect({
  view,
  device,
  fallback,
  returned,
  onReopen,
}: {
  view: EnvironmentView
  device: Device | undefined
  returned: boolean
  onReopen: () => void
  fallback: RefObject<HTMLHeadingElement | null>
}) {
  const { userId, reloadSession, blockWrite } = useEnvironment()
  const { disconnected: showNotice, describedBy } = useServerConnection()
  const { send, reread, stale } = useSettingsWrite()
  // 창을 연 뒤 PC가 바뀌어도 사용자가 확인하지 않은 PC를 해제하면 안 된다.
  const [target, setTarget] = useState<Device | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const sending = useRef(false)
  const [revoked, setRevoked] = useState<number | null>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const result = useRef<HTMLParagraphElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const focusResult = useRef(false)
  const impactId = useId()
  const openRef = useRef(false)

  const disconnected = view.connection === 'disconnected' || revoked === device?.generation
  const canDisconnect = !disconnected && device?.canDisconnect === true

  useEffect(() => {
    if (returned) trigger.current?.focus()
  }, [returned])

  // 해제 창을 연 채 세션이 끝나 화면이 사라지면, 요청을 보내지 않았어도 로그인하고 돌아온 화면에서 알린다.
  useEffect(
    () => () => {
      if (openRef.current && tabUser() === null) noteInterruptedDisconnect(userId)
    },
    [userId],
  )

  function open(shown: Device) {
    // 작업 수만 바뀌면 신호가 오지 않으므로 창을 열 때 다시 읽는다.
    void reread()
    onReopen()
    setProblem(null)
    openRef.current = true
    setTarget(shown)
  }

  function close(to: 'trigger' | 'result' = 'trigger') {
    openRef.current = false
    focusResult.current = to === 'result'
    setTarget(null)
  }

  async function disconnect() {
    if (sending.current || !target) return
    if (blockWrite(confirmNoticeId)) return
    sending.current = true
    setSaving(true)
    setProblem(null)
    const { deviceId, generation } = target
    try {
      await send(['revoke', deviceId, generation], () => revokeDevice({ deviceId, expectedGeneration: generation }))
      openRef.current = false
      await reread()
      if (stale()) return close()
      setRevoked(generation)
      close('result')
    } catch (error) {
      if (stale()) return close()
      if (isSessionExpired(error)) {
        setProblem(loginLostMessage)
        await reloadSession().catch(() => null)
        return
      }
      const code = refusalCode(error)
      if (code === 'STALE_GENERATION') {
        await reread()
        close()
        toast(changedMessage)
        return
      }
      setProblem(code === 'WRONG_OWNER' ? loginLostMessage : failedMessage)
    } finally {
      sending.current = false
      setSaving(false)
    }
  }

  return (
    <>
      {disconnected && device && (
        <p ref={result} role="status" tabIndex={-1} className="text-sm leading-5 [overflow-wrap:anywhere]">
          <strong className="font-semibold">{device.name}의 연결을 해제했습니다.</strong>
          {view.activeJobs > 0 &&
            ' 진행 중이던 작업은 PC를 새로 연결하거나 실행 상세에서 「기록만 중단으로 바꾸기」를 할 때까지 슬롯을 차지합니다.'}
        </p>
      )}
      {canDisconnect && (
        <div className="flex flex-col items-start gap-2">
          {returned && (
            <p role="status" className="text-sm leading-5">
              아직 연결을 해제하지 않았습니다. 계속하려면 「연결 해제」를 다시 누르세요.
            </p>
          )}
          <Button
            ref={trigger}
            type="button"
            variant="outline"
            aria-disabled={showNotice}
            aria-describedby={describedBy}
            className={lockedButtonClass}
            onClick={() => {
              if (!blockWrite()) open(device)
            }}
          >
            연결 해제
          </Button>
        </div>
      )}
      <Dialog open={target !== null} onOpenChange={(next) => !next && !sending.current && close()}>
        {target && (
          <DialogContent
            aria-describedby={impactId}
            onOpenAutoFocus={(event) => {
              event.preventDefault()
              cancel.current?.focus()
            }}
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              const order = focusResult.current ? [result, trigger, fallback] : [trigger, result, fallback]
              order.find((ref) => ref.current)?.current?.focus()
            }}
          >
            <DialogHeader>
              <DialogTitle className="leading-5 [overflow-wrap:anywhere]">
                {target.name}의 연결을 해제할까요?
              </DialogTitle>
            </DialogHeader>
            <DialogBody className="text-sm leading-5">
              <ConnectionNotice id={confirmNoticeId} className="m-0" />
              {problem && <p role="alert">{problem}</p>}
              <div id={impactId} className="flex flex-col gap-3">
                <p>해제하면 새 작업을 시작할 수 없고, 프로바이더와 Agent 프로필 설정도 바꿀 수 없습니다.</p>
                <p className="[overflow-wrap:anywhere]">다시 쓰려면 {target.name}에서 새로 연결하세요.</p>
                {view.activeJobs > 0 && (
                  <p>
                    진행 중인 작업 {view.activeJobs}건은 PC에서 계속 돌 수 있습니다. PC를 새로 연결하거나 실행 상세에서
                    「기록만 중단으로 바꾸기」를 할 때까지 슬롯을 차지합니다. 지금까지 등록된 증거는 남습니다.
                  </p>
                )}
              </div>
            </DialogBody>
            <DialogFooter>
              <Button ref={cancel} variant="outline" type="button" onClick={() => !sending.current && close()}>
                취소
              </Button>
              <Button
                variant="destructive"
                type="button"
                className={lockedButtonClass}
                aria-disabled={saving || showNotice}
                aria-describedby={showNotice ? confirmNoticeId : undefined}
                onClick={() => void disconnect()}
              >
                연결 해제
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  )
}
