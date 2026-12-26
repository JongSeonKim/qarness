import { Link } from '@tanstack/react-router'
import { SlidersHorizontalIcon } from 'lucide-react'
import { type FormEvent, type ReactNode, useEffect, useId, useRef, useState } from 'react'
import { toast } from 'sonner'

import { archiveProfile, createProfile, updateProfile } from '@/api/daemon'
import type { EnvironmentView, ProfileValue, SavedProfile, UnsetProfile } from '@/api/schema.gen'
import { ConnectionNotice } from '@/domain/connection-notice'
import { effortName, providerIds, providerLabels, type ProviderName } from '@/domain/environment'
import { useEnvironment } from '@/domain/environment-context'
import { LeaveGuard } from '@/domain/leave-guard'
import {
  type Effort,
  effortFor,
  effortSupported,
  modelOptions,
  offeredRoles,
  profileRoles,
} from '@/domain/model-options'
import { useUnsent } from '@/domain/unsent'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { Input } from '@/ui/input'
import { useSaveShortcut } from '@/ui/save-shortcut'
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from '@/ui/select'
import { Textarea } from '@/ui/textarea'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { missingProfileSheet, missingProfileText } from './missing-profile'
import { profileEditLabel, profileLabel } from './profile-label'
import { SheetBody, SheetFooter, SheetHead } from './settings-sheet'
import { confirmNoticeId, sheetNoticeId, type useSheetRoute } from './sheet-route'
import { refusalCode, useSettingsWrite, writeProblem } from './use-settings-write'

interface Values {
  name: string
  provider: ProviderName | ''
  model: string
  /** null은 「기본」, undefined는 아직 고르지 않은 것이다. */
  effort: Effort | null | undefined
  memo: string
}

/** 입력을 시작할 때의 저장값이다. 저장은 이 리비전과 PC를 보고 요청한다. */
interface Base {
  revision: number
  values: Values
  deviceId: string | null
  generation: number
}

const empty: Values = { name: '', provider: '', model: '', effort: null, memo: '' }
const effortDescriptions = {
  low: '빠른 응답, 가벼운 추론',
  medium: '속도와 추론 깊이의 균형, 일상 작업',
  high: '복잡한 문제에 더 깊은 추론',
  xhigh: '가장 어려운 문제에 최대한 깊은 추론',
}
const roleObjects = { tc: '실행을', review: '검토를' }
const note = 'text-muted-foreground text-xs leading-4'
const linkClass = 'text-link underline underline-offset-4'

function valuesOf(value: ProfileValue): Values {
  return {
    name: value.name,
    provider: value.provider,
    model: value.model,
    effort: value.reasoningEffort,
    memo: value.memo,
  }
}

const same = (left: Values, right: Values) =>
  (Object.keys(empty) as (keyof Values)[]).every((key) => left[key] === right[key])

function helpLink(hash: string, label: string) {
  return (
    <Link to="/settings/help" hash={hash} className={linkClass}>
      {label}
    </Link>
  )
}

interface Failure {
  text: string
  /** 다른 곳에서 먼저 저장해 최신 값을 함께 보인다. */
  conflict?: boolean
}

interface BlockReason {
  text: ReactNode
  /** 빈 칸의 자리 글이 같은 말을 해, 저장 버튼의 설명으로만 남긴다. */
  quiet?: boolean
}

export function ProfileEditor({
  view,
  profile,
  gone,
  savedAt,
  focusStatus,
  route,
  onSending,
  onSaved,
}: {
  view: EnvironmentView
  profile: SavedProfile | UnsetProfile | undefined
  /** 다른 곳에서 지워졌다. */
  gone: boolean
  savedAt: string | undefined
  focusStatus: boolean
  /** 저장이나 삭제를 보내는 동안 시트를 닫지 않게 알린다. */
  onSending: (sending: boolean) => void
  route: ReturnType<typeof useSheetRoute>
  onSaved: (profileId: string) => void
}) {
  const { userId, disconnected, beforeSave } = useEnvironment()
  const unsent = useUnsent(userId)
  const { send, reread, stale } = useSettingsWrite()
  const id = useId()
  const formId = `${id}-form`
  const reasonId = `${id}-reason`
  const nameErrorId = `${id}-name-error`
  const reportId = `${id}-report`
  const confirmReasonId = `${id}-confirm-reason`
  const effortNoteId = `${id}-effort-note`
  const kind = profile?.kind ?? 'custom'
  const custom = kind === 'custom'
  const connected = view.connection === 'connected'
  const notOffered = kind === 'review_default' && view.reviewHeld
  // 제공 전의 AI 검토 기본은 모델을 고르지 않았어도 할 일로 읽히지 않게 비워 둔다. 저장한 뒤 초점을 받을 자리는 남긴다.
  const quiet = notOffered && !profile?.value

  const server = profile?.value ? valuesOf(profile.value) : empty
  const latest: Base = {
    revision: profile?.revision ?? 0,
    values: server,
    deviceId: view.deviceId,
    generation: view.generation,
  }
  const [draft, setDraft] = useState<{ values: Values; base: Base } | null>(null)
  const dirty = draft !== null && !same(draft.values, draft.base.values)
  // 손대지 않은 칸은 다시 읽은 값을 따르고, 고친 입력은 다시 읽어도 그대로 둔다.
  const held = draft !== null && (dirty || latest.revision < draft.base.revision)
  const values = held ? draft.values : server
  const base = held ? draft.base : latest

  // PC 연결이 끊기면 서버가 목록을 비워 보내므로 마지막으로 받은 목록으로 편집한다.
  const [reported, setReported] = useState(view.providers)
  if (connected && reported !== view.providers) setReported(view.providers)
  const providers = connected ? view.providers : reported

  const [saving, setSaving] = useState(false)
  const sending = useRef(false)
  const [failure, setFailure] = useState<Failure | null>(null)
  const [nameError, setNameError] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<(Omit<Base, 'values'> & { message: string | null }) | null>(null)
  const nameInput = useRef<HTMLInputElement>(null)
  const failureBox = useRef<HTMLDivElement>(null)
  const status = useRef<HTMLParagraphElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const closedDeleteForLeave = useRef(false)
  const mounted = useMountedRef()
  useEffect(() => {
    if (focusStatus) status.current?.focus()
  }, [focusStatus])
  useEffect(() => {
    if (failure) failureBox.current?.focus()
  }, [failure])

  function edit(change: Partial<Values>) {
    if (sending.current) return
    setDraft({ values: { ...values, ...change }, base })
  }

  const provider = values.provider ? providers[values.provider] : null
  const roles = profileRoles(kind)
  const options = provider ? modelOptions(provider, roles) : []
  const chosen = options.find((model) => model.id === values.model)
  const roleBlocked =
    provider !== null && provider.login === 'authenticated' && offeredRoles(provider, roles).length === 0
  const label = values.provider ? providerLabels[values.provider] : ''
  const effortInvalid = chosen !== undefined && !effortSupported(chosen, values.effort)
  const effortUnsupported = effortInvalid && values.effort !== undefined

  function blockReason(): BlockReason | null {
    if (!connected) return { text: '실행 환경이 연결되면 저장할 수 있습니다.' }
    if (!provider) return { text: '프로바이더를 먼저 고르세요.', quiet: true }
    if (!provider.enabled)
      return {
        text: (
          <>
            {label} 사용이 꺼져 있습니다.{' '}
            <Link to="/environment/providers" search={{ provider: values.provider || undefined }} className={linkClass}>
              프로바이더 열기
            </Link>
          </>
        ),
      }
    if (provider.installation === 'missing') return { text: `PC에 ${label}를 설치하세요.` }
    if (provider.installation === 'unknown' || provider.login === 'unknown')
      return { text: `${label} 지원 상태 확인 중입니다.` }
    if (provider.login === 'login_required')
      return {
        text: (
          <>
            {label}에 로그인하세요. {helpLink('login-required', '로그인 방법')}
          </>
        ),
      }
    if (roleBlocked) {
      const object = custom ? '실행과 검토를' : roleObjects[roles[0]!]
      return { text: `${label}는 ${object} 지원하지 않습니다. 다른 프로바이더를 고르세요.` }
    }
    if (options.length === 0)
      return {
        text: (
          <>
            {values.model ? '저장된 모델을 사용할 수 없습니다.' : '고를 수 있는 모델이 없습니다.'}{' '}
            {helpLink('model-unavailable', '모델 확인 방법')}
          </>
        ),
      }
    if (!values.model) return { text: '모델을 고르세요.', quiet: true }
    if (!chosen) return { text: '다른 모델을 선택하세요.' }
    if (effortInvalid) return { text: '추론 강도를 고르세요.', quiet: !effortUnsupported }
    return null
  }
  const reason = blockReason()
  const blocked = reason !== null
  const handleKeyDown = useSaveShortcut(saving || blocked || gone)

  function close() {
    if (!sending.current) route.close()
  }

  function mark(value: boolean) {
    sending.current = value
    onSending(value)
  }

  /** 거절을 사용자가 할 일로 바꾼다. 입력은 버리지 않는다. */
  async function refuse(error: unknown) {
    if (unsent.note(error, 'save')) return
    const code = refusalCode(error)
    const reload = code !== null && code !== 'PROFILE_NAME_TAKEN' && code !== 'WRONG_OWNER'
    const next = reload ? await reread() : undefined
    if (!mounted.current || stale()) return
    if (code === 'PROFILE_NAME_TAKEN') {
      setNameError('같은 이름의 프로필이 있습니다.')
      nameInput.current?.focus()
      return
    }
    const current = next?.profiles.find((item) => item.profileId === profile?.profileId)
    // PC가 바뀐 사이 다른 곳에서 저장도 했으면 리비전 충돌처럼 최신 값을 보인다.
    const overtaken = code === 'STALE_GENERATION' && (current?.revision ?? 0) > base.revision
    const conflict = code === 'STALE_REVISION' || overtaken
    // 최신 값을 보인 뒤에 다시 누르면 지금 리비전과 PC를 보고 저장한다.
    if (next && (conflict || code === 'STALE_GENERATION')) {
      setDraft({
        values,
        base: {
          revision: current?.revision ?? base.revision,
          values: current?.value ? valuesOf(current.value) : empty,
          deviceId: next.deviceId,
          generation: next.generation,
        },
      })
    }
    const text = overtaken
      ? '연결된 PC가 바뀌었고 다른 곳에서 먼저 저장했습니다. 입력은 그대로 있습니다. 최신 값을 확인한 뒤 다시 저장하세요.'
      : problemText(code)
    setFailure({ text, conflict })
  }

  function problemText(code: string | null) {
    switch (code) {
      case 'STALE_REVISION':
        return '다른 곳에서 먼저 저장했습니다. 입력은 그대로 있습니다. 최신 값을 확인한 뒤 다시 저장하세요.'
      case 'STALE_GENERATION':
        return '연결된 PC가 바뀌었습니다. 내용을 확인하고 다시 저장하세요.'
      case 'LOGIN_REQUIRED':
        return `${label}에 로그인한 뒤 다시 저장하세요.`
      case 'PROVIDER_DISABLED':
        return `${label} 사용이 꺼져 있습니다. 프로바이더에서 켜거나 다른 프로바이더를 고르세요.`
      case 'PROVIDER_NOT_INSTALLED':
        return `PC에 ${label}를 설치하거나 다른 프로바이더를 고르세요.`
      case 'INVALID_MODEL':
        return '고른 모델을 지금은 쓸 수 없습니다. 다른 모델을 고르세요.'
      case 'INVALID_EFFORT':
        return '고른 추론 강도를 지원하지 않습니다. 추론 강도를 다시 고르세요.'
      case 'INVALID_PAYLOAD':
        return '입력한 값을 확인한 뒤 다시 저장하세요.'
      case 'NOT_FOUND':
        return missingProfileText
      case 'BUILTIN_PROFILE':
        return '기본 프로필은 삭제할 수 없습니다.'
      default:
        return writeProblem(code)
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (sending.current || gone) return
    if (disconnected) {
      document.getElementById(sheetNoticeId)?.focus()
      return
    }
    if (blocked || !values.provider || values.effort === undefined || !base.deviceId) return
    const name = values.name.trim()
    if (custom && !name) {
      setNameError('프로필 이름을 입력하세요.')
      nameInput.current?.focus()
      return
    }
    const settings = { provider: values.provider, model: values.model, reasoningEffort: values.effort }
    const value = custom ? { ...settings, name, memo: values.memo } : settings
    const target = { deviceId: base.deviceId, generation: base.generation }
    mark(true)
    setSaving(true)
    setFailure(null)
    setNameError(null)
    try {
      const remember = beforeSave()
      const saved = await send([profile?.profileId ?? null, target, base.revision, value], (key) =>
        profile
          ? updateProfile(profile.profileId, { ...target, expectedRevision: base.revision, value }, key)
          : createProfile({ ...target, value: { ...settings, name, memo: values.memo } }, key),
      )
      unsent.dismiss()
      if (!stale())
        remember({
          profileId: saved.profileId,
          kind,
          revision: saved.revision,
          value: { ...settings, name: custom ? name : (profile?.value?.name ?? ''), memo: custom ? values.memo : '' },
        })
      const sent = custom ? { ...values, name } : values
      setDraft({ values: sent, base: { ...target, revision: saved.revision, values: sent } })
      await reread()
      if (stale()) return
      if (!mounted.current) return
      onSaved(saved.profileId)
      status.current?.focus()
    } catch (error) {
      await refuse(error)
    } finally {
      mark(false)
      if (mounted.current) setSaving(false)
    }
  }

  async function remove() {
    if (sending.current || !deleting || !profile || !deleting.deviceId) return
    if (disconnected) {
      document.getElementById(confirmNoticeId)?.focus()
      return
    }
    if (!connected) return
    const body = {
      deviceId: deleting.deviceId,
      generation: deleting.generation,
      expectedRevision: deleting.revision,
    }
    mark(true)
    setSaving(true)
    try {
      await send(['archive', profile.profileId, body], (key) => archiveProfile(profile.profileId, body, key))
      await reread()
      if (stale()) return
      toast('프로필을 삭제했습니다.')
      if (!mounted.current) return
      setDeleting(null)
      setDraft(null)
      route.close({ ignoreBlocker: true })
    } catch (error) {
      const code = refusalCode(error)
      // 세션을 다시 확인하는 동안에는 편집 중인 시트와 삭제 확인 창을 그대로 둔다.
      if (code === 'SESSION_EXPIRED') return
      const next = code === 'STALE_REVISION' || code === 'STALE_GENERATION' ? await reread() : undefined
      if (!mounted.current || stale()) return
      const current = next?.profiles.find((item) => item.profileId === profile.profileId)
      const message = current
        ? '프로필 또는 실행 환경이 바뀌었습니다. 내용을 확인하고 다시 눌러 주세요.'
        : problemText(code)
      if (closedDeleteForLeave.current) {
        setFailure({ text: message })
      } else if (next && current) {
        // 확인하는 사이 바뀌었으면 다시 읽은 값으로 다시 확인한다.
        setDeleting({
          revision: current.revision,
          deviceId: next.deviceId,
          generation: next.generation,
          message,
        })
      } else if (code === null || code === 'UNAVAILABLE') {
        setDeleting({ ...deleting, message })
      } else {
        setDeleting(null)
        setFailure({ text: message })
      }
    } finally {
      mark(false)
      if (mounted.current) setSaving(false)
    }
  }

  const title = profile ? profileEditLabel(profile) : 'Agent 프로필 추가'
  if (gone && !dirty && !saving) return missingProfileSheet(() => route.close())

  // 후보에 없는 저장값은 바꾸지 않고 이유를 붙여 남긴다. 확인할 수 없으면 아무 말도 붙이지 않는다.
  const known = connected && provider !== null && provider.installation !== 'unknown' && provider.login !== 'unknown'
  const missingSuffix = !known
    ? ''
    : provider.login === 'login_required'
      ? ' · 로그인 확인 전'
      : roleBlocked
        ? ' · 선택 불가'
        : ' · 현재 사용 불가'
  const modelText = values.model && !chosen ? `${values.model}${missingSuffix}` : values.model
  const efforts: (Effort | null)[] = chosen ? [...(chosen.defaultEffort ? [null] : []), ...chosen.efforts] : []
  const current = gone ? undefined : profile
  const confirming = deleting !== null && current !== undefined
  const savedValue = current?.value
  const report = gone ? { text: missingProfileText, conflict: false } : failure

  return (
    <>
      <SheetHead icon={SlidersHorizontalIcon} title={title} locked={saving} covered={confirming} onClose={close} />
      <SheetBody>
        {profile && (
          <p ref={status} tabIndex={-1} role="status" className={quiet ? 'sr-only' : note}>
            {quiet ? '' : !profile.value ? '모델 미선택' : savedAt ? `저장됨 · ${formatDateTime(savedAt)}` : '저장됨'}
          </p>
        )}
        {notOffered && (
          <p className={note}>
            AI 검토는 아직 제공하지 않습니다. 지금 고르지 않아도 되며, 저장해 두면 제공을 시작할 때 씁니다.{' '}
            {helpLink('review-held', '도움말 보기')}
          </p>
        )}
        {report && (
          <div ref={failureBox} id={reportId} role="alert" tabIndex={-1} className="flex flex-col items-start gap-2">
            <p>{report.text}</p>
            {report.conflict && savedValue && (
              <>
                <p className="text-foreground [overflow-wrap:anywhere]">
                  최신 저장값:{' '}
                  {[
                    custom && savedValue.name,
                    providerLabels[savedValue.provider],
                    savedValue.model,
                    effortName(savedValue.reasoningEffort),
                    savedValue.memo,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </p>
                <Button
                  variant="outline"
                  size="sm"
                  type="button"
                  className="text-foreground"
                  onClick={() => {
                    setDraft(null)
                    setFailure(null)
                    status.current?.focus()
                  }}
                >
                  최신 프로필 불러오기
                </Button>
              </>
            )}
          </div>
        )}
        <form
          id={formId}
          noValidate
          className="flex flex-col gap-3"
          onSubmit={(event) => void submit(event)}
          onKeyDown={(event) => {
            // 조합 중의 Enter는 글자를 확정할 뿐 저장하지 않는다.
            const composing = event.nativeEvent.isComposing || event.keyCode === 229
            if (event.key === 'Enter' && composing && !event.ctrlKey && !event.metaKey) event.preventDefault()
            handleKeyDown(event)
          }}
        >
          {custom && (
            <div className="flex flex-col gap-1">
              <label>
                <span>프로필 이름</span>
                <Input
                  ref={nameInput}
                  value={values.name}
                  maxLength={64}
                  readOnly={saving}
                  aria-invalid={nameError !== null}
                  aria-describedby={nameError ? nameErrorId : undefined}
                  onChange={(event) => {
                    setNameError(null)
                    edit({ name: event.target.value })
                  }}
                />
              </label>
              {nameError && (
                <p id={nameErrorId} role="alert" className="text-xs leading-4">
                  {nameError}
                </p>
              )}
            </div>
          )}
          <div className="grid grid-cols-2 gap-3 max-[641px]:grid-cols-1">
            <Choice
              label="프로바이더"
              placeholder="프로바이더 선택"
              value={values.provider}
              text={label}
              locked={saving}
              onChange={(next) => edit({ provider: next as ProviderName, model: '', effort: null })}
            >
              {providerIds.map((item) => (
                <SelectItem key={item} value={item}>
                  {providerLabels[item]}
                </SelectItem>
              ))}
            </Choice>
            <Choice
              label="모델"
              placeholder="모델 선택"
              value={values.model}
              text={modelText}
              locked={saving || !provider}
              onChange={(next) => {
                const model = options.find((item) => item.id === next)
                if (model) edit({ model: next, effort: effortFor(model, values.effort) })
              }}
            >
              {values.model && !chosen && (
                <SelectItem value={values.model} disabled>
                  {modelText}
                </SelectItem>
              )}
              {(roleBlocked ? [] : options).map((model) => (
                <SelectItem key={model.id} value={model.id}>
                  {model.id}
                </SelectItem>
              ))}
            </Choice>
          </div>
          <div className="flex flex-col gap-1">
            <Choice
              label="추론 강도"
              placeholder="강도 선택"
              value={!values.model || values.effort === undefined ? '' : (values.effort ?? 'default')}
              text={!values.model || values.effort === undefined ? '' : effortName(values.effort)}
              locked={saving || !chosen}
              describedBy={effortUnsupported ? effortNoteId : undefined}
              // 좁은 화면에서는 단계마다 설명까지 한 줄로 줄인다.
              contentClassName="max-[641px]:w-(--radix-select-trigger-width)"
              onChange={(next) => edit({ effort: next === 'default' ? null : (next as Effort) })}
            >
              {chosen && (
                <SelectGroup>
                  <SelectLabel className="max-w-80 truncate">모델 · {chosen.id}</SelectLabel>
                  {efforts.map((effort) => (
                    <SelectItem
                      key={effort ?? 'default'}
                      value={effort ?? 'default'}
                      className="max-[641px]:*:[span]:last:truncate"
                    >
                      <strong>{effortName(effort)}</strong>{' '}
                      <span className="text-muted-foreground text-xs">
                        {effort ? effortDescriptions[effort] : '모델의 기본 설정 사용'}
                      </span>
                    </SelectItem>
                  ))}
                </SelectGroup>
              )}
            </Choice>
            {effortUnsupported && (
              <p id={effortNoteId} className={note}>
                추론 강도 미지원 · 추론 강도 다시 고르기
              </p>
            )}
          </div>
          {custom && (
            <label>
              <span>
                사용 시점 <span className={note}>(선택, 본인만 봄)</span>
              </span>
              <Textarea
                value={values.memo}
                maxLength={500}
                readOnly={saving}
                placeholder="예: 결제 오류를 재현할 때"
                onChange={(event) => edit({ memo: event.target.value })}
              />
            </label>
          )}
          {reason !== null && (
            <p id={reasonId} className={reason.quiet ? 'sr-only' : note}>
              {reason.text}
            </p>
          )}
        </form>
        {custom && current && (
          <div>
            <Button
              ref={deleteButton}
              variant="destructive"
              type="button"
              className={lockedButtonClass}
              aria-label={`${profileLabel(current)} 삭제`}
              aria-disabled={!connected || disconnected || saving}
              aria-describedby={disconnected ? sheetNoticeId : !connected ? reasonId : undefined}
              onClick={() => {
                if (disconnected) document.getElementById(sheetNoticeId)?.focus()
                else if (connected && !sending.current) {
                  closedDeleteForLeave.current = false
                  setDeleting({
                    revision: current.revision,
                    deviceId: view.deviceId,
                    generation: view.generation,
                    message: null,
                  })
                }
              }}
            >
              프로필 삭제
            </Button>
          </div>
        )}
      </SheetBody>
      <SheetFooter>
        <Button variant="outline" type="button" className={lockedButtonClass} aria-disabled={saving} onClick={close}>
          취소
        </Button>
        <Button
          type="submit"
          form={formId}
          className={lockedButtonClass}
          aria-disabled={blocked || disconnected || saving || gone}
          aria-describedby={gone ? reportId : disconnected ? sheetNoticeId : blocked ? reasonId : undefined}
        >
          저장
        </Button>
      </SheetFooter>
      <LeaveGuard
        dirty={dirty}
        onBlock={() => {
          if (!confirming) return null
          closedDeleteForLeave.current = true
          setDeleting(null)
          return () => deleteButton.current
        }}
        onStay={route.stay}
      />
      <Dialog open={confirming} onOpenChange={(next) => !next && !sending.current && setDeleting(null)}>
        {deleting && current && (
          <DialogContent
            aria-describedby={undefined}
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              if (!closedDeleteForLeave.current) deleteButton.current?.focus()
            }}
          >
            <DialogHeader>
              <DialogTitle className="leading-5 [overflow-wrap:anywhere]">
                {profileLabel(current)} 프로필을 삭제할까요?
              </DialogTitle>
            </DialogHeader>
            <DialogBody className="text-sm leading-5">
              <ConnectionNotice id={confirmNoticeId} className="m-0" />
              {!connected && <p id={confirmReasonId}>실행 환경 연결 필요</p>}
              {deleting.message && <p role="alert">{deleting.message}</p>}
              <p>삭제하면 새 요청에서 선택할 수 없습니다. 이미 접수된 작업과 결과는 남습니다.</p>
            </DialogBody>
            <DialogFooter>
              <Button variant="outline" type="button" onClick={() => !sending.current && setDeleting(null)}>
                취소
              </Button>
              <Button
                variant="destructive"
                type="button"
                className={lockedButtonClass}
                aria-disabled={!connected || disconnected || saving}
                aria-describedby={disconnected ? confirmNoticeId : !connected ? confirmReasonId : undefined}
                onClick={() => void remove()}
              >
                삭제
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </>
  )
}

function Choice({
  label,
  placeholder,
  value,
  text,
  locked,
  describedBy,
  contentClassName,
  onChange,
  children,
}: {
  label: string
  placeholder: string
  value: string
  text: string
  locked: boolean
  describedBy?: string
  contentClassName?: string
  onChange: (value: string) => void
  children: ReactNode
}) {
  const id = useId()
  const [open, setOpen] = useState(false)
  // 연 채 잠기면 닫아, 풀릴 때 저절로 다시 열리지 않게 한다.
  if (open && locked) setOpen(false)
  return (
    <div className="flex min-w-0 flex-col gap-2" data-save-shortcut>
      <span id={id} className="font-medium">
        {label}
      </span>
      {/* 잠금은 열림 상태로 건다. pointerdown을 취소하면 Radix가 이어지는 마우스 클릭을 터치로 보고 연다.
          Radix는 후보가 바뀌면 빈 값을 알리기도 한다. */}
      <Select
        value={value}
        open={open}
        onOpenChange={(next) => setOpen(!locked && next)}
        onValueChange={(next) => next && !locked && onChange(next)}
      >
        <SelectTrigger
          className={`w-full aria-disabled:cursor-not-allowed ${lockedButtonClass}`}
          aria-labelledby={id}
          aria-describedby={describedBy}
          aria-disabled={locked || undefined}
          onKeyDown={(event) => {
            // 잠긴 칸은 여는 키와 글자로 찾는 키만 막는다. 저장 단축키로는 목록을 열지 않는다.
            const { key, ctrlKey, metaKey, altKey } = event
            const picks = key.length === 1 || key === 'Enter' || key === 'ArrowUp' || key === 'ArrowDown'
            const blocked = locked && picks && !ctrlKey && !metaKey && !altKey
            if (blocked || (key === 'Enter' && (ctrlKey || metaKey))) event.preventDefault()
          }}
        >
          <SelectValue placeholder={placeholder}>{text}</SelectValue>
        </SelectTrigger>
        <SelectContent position="popper" className={contentClassName}>
          {children}
        </SelectContent>
      </Select>
    </div>
  )
}
