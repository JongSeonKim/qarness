import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { Plus, Trash2 } from 'lucide-react'
import { type FormEvent, type ReactNode, useLayoutEffect, useRef, useState } from 'react'

import { AccountError, keepsAccount, tabUser } from '@/api/accounts'
import { createRound, options, refusedResend, roundKey, uncertain } from '@/api/rounds'
import type { RoundCreate, RoundCreated, RoundOptions } from '@/api/schema.gen'
import { useAccessBlocked } from '@/domain/access-blocked'
import { unknownValue } from '@/domain/environment'
import { confirmSession, connectionNoticeId, useEnvironment, useServerConnection } from '@/domain/environment-context'
import { LeaveGuard } from '@/domain/leave-guard'
import { useLive } from '@/domain/live-context'
import { noWrite } from '@/domain/round-messages'
import { useUnsent } from '@/domain/unsent'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { lockedButtonClass } from '@/ui/form'
import { IconButton } from '@/ui/icon-button'
import { Input } from '@/ui/input'
import { revealErrorInMain, revealInMain } from '@/ui/main-scroll'
import { SectionCard } from '@/ui/section-card'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'
import { StickyFormHeader } from '@/ui/sticky-form-header'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { CreateRunDialog } from './create-run-dialog'
import { Picker } from './picker'
import { ProfileOptions, Reason } from './run-parts'
import { newRunRequest, presentRefusal, rereadEnvironment, sendAndPresent, updateRunState } from './run-request'
import {
  builtinValue,
  chosenProfile,
  connectionBlock,
  hasOtherProfile,
  otherProfileHint,
  profileBlock,
  type SeenProfile,
  waitSentence,
} from './run-rules'
import { Failure, Loading, Refusal, type Scope } from './screen'
import { type RoundFilter, toggle } from './search'

/** `q`와 `filter`는 돌아갈 목록의 조건이다. */
type Props = Scope & { q?: string; filter?: RoundFilter }

/** 회차를 만든 뒤에 보낼 실행이다. */
interface RunIntent {
  tcIds: string[]
  seen: SeenProfile
}
interface Create {
  body: RoundCreate
  id: string
  run?: RunIntent
}

export function NewRound(props: Props) {
  const config = options(props.user, props.project.id)
  const query = useQuery(config)
  const { blocked } = useAccessBlocked(config.queryKey, query)
  if (blocked) return <Refusal error={query.error} />
  const retry = () => query.refetch()
  if (!query.data) return query.isError ? <Failure area="options" retry={retry} /> : <Loading area="options" />
  if (!query.isFetchedAfterMount && query.isFetching) return <Loading area="options" />
  return <RoundForm {...props} data={query.data} failed={query.isError} refresh={retry} />
}

function validAddress(value: string) {
  try {
    const url = new URL(value)
    return (
      /^https?:\/\/[^/?#@\s]+(?:[/?#]|$)/.test(value) && !/[\s\\]/.test(value) && !!url.hostname && url.port !== '0'
    )
  } catch {
    return false
  }
}

function focusFirstError(fields: HTMLFieldSetElement | null) {
  const field = fields?.querySelector<HTMLElement>('[aria-invalid="true"], [data-focus-error]')
  if (!field) return false
  const errorId = field.getAttribute('aria-describedby')
  field.focus({ preventScroll: true })
  revealErrorInMain(field, errorId ? document.getElementById(errorId) : null)
  revealInMain(field)
  return true
}

function RoundForm({
  project,
  user,
  q,
  filter,
  data,
  failed,
  refresh,
}: Props & {
  data: RoundOptions
  failed: boolean
  refresh: () => Promise<{ data: RoundOptions | undefined; isError: boolean }>
}) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const active = useMountedRef()
  const unsent = useUnsent(user)
  const [previous, setPrevious] = useState(data)
  const [removed, setRemoved] = useState<string[]>([])
  const [retryWrite, setRetryWrite] = useState<Create | null>(null)
  const live = useLive()
  const { view, pending: loadingEnvironment, reloadSession } = useEnvironment()
  const { disconnected, blockWrite, offlineButton } = useServerConnection()
  const [profile, setProfile] = useState(builtinValue)
  const choice = profile === builtinValue ? null : profile
  const [confirming, setConfirming] = useState(false)
  const createButton = useRef<HTMLButtonElement>(null)
  const runButton = useRef<HTMLButtonElement>(null)
  const canWrite = data.canWriteRounds
  const [name, setName] = useState('')
  const [version, setVersion] = useState('')
  const [defaults, setDefaults] = useState(!!data.sutUrls)
  const [snapshot, setSnapshot] = useState<Record<string, string> | null>(null)
  const [customTargets, setCustomTargets] = useState<{ key: string; url: string; id: number }[] | null>(null)
  const targets =
    customTargets ?? Object.entries(snapshot ?? data.sutUrls ?? { '': '' }).map(([key, url], id) => ({ key, url, id }))
  // 기본 주소의 배열 인덱스와 사용자가 추가한 행의 키를 구분한다.
  const nextId = useRef(-1)
  const names = useRef(new Map<number, HTMLInputElement>())
  const addTarget = useRef<HTMLButtonElement>(null)
  const [users, setUsers] = useState(() =>
    data.assigneeCandidates.some((person) => person.userId === user) ? [user] : [],
  )
  const [cases, setCases] = useState<string[]>([])
  const [dirty, setDirty] = useState(false)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [failureView, setFailureView] = useState<{ canWrite: boolean; failed: boolean } | null>(null)
  const revealedFailure = useRef(failureView)
  const failureNotice = useRef<HTMLDivElement>(null)
  const [attempts, setAttempts] = useState(0)
  const attempted = attempts > 0
  const fields = useRef<HTMLFieldSetElement>(null)
  const invalidConfirmation = useRef(false)
  useLayoutEffect(() => {
    if (attempts) focusFirstError(fields.current)
  }, [attempts])
  const heading = useRef<HTMLHeadingElement>(null)
  const returnFocus = useRef<HTMLInputElement | null>(null)
  useLayoutEffect(() => {
    if (pending) return
    if (document.activeElement === document.body) returnFocus.current?.focus()
    returnFocus.current = null
  }, [pending])
  useLayoutEffect(() => {
    // 재조회 결과가 폼에 반영된 뒤 새로 표시한 안내를 한 번만 보인다.
    if (!failureView || failureView === revealedFailure.current) return
    if (failureView.canWrite !== canWrite || failureView.failed !== failed) return
    revealedFailure.current = failureView
    revealInMain(failureNotice.current)
  }, [canWrite, failed, failureView])
  const submitting = useRef(false)
  const composing = useRef(false)
  const seenKeys = new Set<string>()
  const targetErrors = defaults
    ? []
    : targets.map(({ key, url }) => {
        const name = !/^[a-z][a-z0-9_]*$/.test(key) || seenKeys.has(key)
        seenKeys.add(key)
        return { name, address: !validAddress(url) }
      })
  const validTargets = defaults
    ? !!data.sutUrls
    : targets.length > 0 && targetErrors.every(({ name, address }) => !name && !address)
  const invalidVersion = attempted && !version.trim()
  const invalidTargets = attempted && !validTargets
  function edit() {
    setRetryWrite(null)
    setRemoved([])
    setDirty(true)
    setMessage('')
  }
  function updateTarget(id: number, field: 'key' | 'url', value: string) {
    edit()
    setCustomTargets(targets.map((t) => (t.id === id ? { ...t, [field]: value } : t)))
  }
  // 새 후보와 선택을 같은 렌더에서 맞춰 숨겨진 항목이 제출되지 않게 한다.
  if (previous !== data) {
    setPrevious(data)
    const people = new Set(data.assigneeCandidates.map((person) => person.userId))
    const available = new Set(data.cases.map((tc) => tc.tcId))
    const missing = [
      ...previous.assigneeCandidates
        .filter((person) => users.includes(person.userId) && !people.has(person.userId))
        .map((person) => person.email),
      ...previous.cases
        .filter((tc) => cases.includes(tc.tcId) && !available.has(tc.tcId))
        .map((tc) => tc.tcKey + ' ' + tc.name),
    ]
    if (missing.length) {
      setUsers(users.filter((id) => people.has(id)))
      setCases(cases.filter((id) => available.has(id)))
      setRemoved([...removed, ...missing])
    }
    if (defaults && data.defaultsRevision !== previous.defaultsRevision) {
      if (!data.sutUrls) setDefaults(false)
      setMessage('프로젝트 기본 SUT가 변경되었습니다. 대상 이름과 주소를 다시 확인한 뒤 회차를 만들어 주세요.')
    }
  }
  /** 입력이 모두 있으면 만들 회차다. 빠진 것이 있으면 안내를 켠다. */
  function newRound(): RoundCreate | null {
    setAttempts((count) => count + 1)
    if (!validTargets || !version.trim() || !users.length) return null
    return {
      ...(name.trim() ? { name: name.trim() } : {}),
      sutVersion: version.trim(),
      assigneeIds: users,
      tcIds: cases,
      ...(choice ? { profiles: { tc: choice } } : {}),
      ...(defaults
        ? { defaultsRevision: data.defaultsRevision }
        : { sutUrls: Object.fromEntries(targets.map((t) => [t.key, t.url])) }),
    }
  }
  const writable = () => !composing.current && !submitting.current && !failed && canWrite && tabUser() === user
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (blockWrite() || !writable()) return
    const createOnly = (e.nativeEvent as SubmitEvent).submitter === createButton.current
    // 자동 재조회로 바뀐 양식과 무관하게 결과가 불확실한 요청은 그대로 재생한다.
    let request: Create | null = retryWrite && { ...retryWrite, run: createOnly ? undefined : retryWrite.run }
    if (!request) {
      const body = newRound()
      if (!body) return
      request = { body, id: crypto.randomUUID() }
    }
    const focused = document.activeElement
    returnFocus.current = focused instanceof HTMLInputElement && focused.form === e.currentTarget ? focused : null
    await send(request)
  }
  /** 회차를 만든 화면에서 결과를 기다리지 않고 보낸다. 회차 상세가 결과를 이어받는다. */
  function requestRun(created: RoundCreated, run: RunIntent) {
    const request = newRunRequest({
      roundId: created.roundId,
      projectId: project.id,
      seen: run.seen,
      items: run.tcIds.map((tcId) => ({ tcId, expectedAttemptNo: 0 })),
      tcKeys: Object.fromEntries(data.cases.map((tc) => [tc.tcId, tc.tcKey])),
      accountTargets: data.accountTargets,
    })
    // 생성 응답을 기다리는 사이 끊겼으면 실행은 보내지 않고 상세에서 다시 고를 수 있게 한다.
    if (live.state().lost) return presentRefusal(client, user, request)
    updateRunState(client, user, created.roundId, { selected: run.tcIds })
    void sendAndPresent(client, user, request, reloadSession)
  }
  /** 화면을 떠났거나 계정이 바뀌었다. 입력을 지키며 다시 로그인하기를 기다리는 동안은 아니다. */
  const gone = () => !active.current || !keepsAccount(user)
  async function send(request: Create) {
    setRetryWrite(null)
    submitting.current = true
    setPending(true)
    setMessage('')
    try {
      const result = await createRound(project.id, request.body, request.id)
      // 화면을 떠났으면 실행하지 않는다. 회차는 남아 있어 상세에서 다시 실행할 수 있다.
      if (gone()) return
      unsent.dismiss()
      setDirty(false)
      void client.invalidateQueries({ queryKey: roundKey(user, project.id) })
      // 덮여 있으면 실행은 보내지지 않고, 회차 상세가 실행하지 못했다고 알린다.
      if (request.run) requestRun(result, request.run)
      await navigate({
        to: '/rounds/$no',
        params: { no: String(result.roundNo) },
        search: { project: project.key, q, filter },
        state: { roundId: result.roundId },
        ignoreBlocker: true,
      })
    } catch (error) {
      if (gone()) return
      // 앞서 보낸 요청의 결과를 모르면 아래에서 같은 요청을 다시 보내게 둔다.
      if (!retryWrite && unsent.note(error, 'create')) return
      const session = await confirmSession(error, user, reloadSession)
      if (session.state === 'left' || gone()) return
      if (retryWrite && refusedResend(error)) {
        setRetryWrite(request)
        if (error.status === 403 && session.state !== 'failed') await refresh()
      } else if (!(error instanceof AccountError) || uncertain(error)) {
        setRetryWrite(request)
      } else if (error.code === 'DEFAULTS_CHANGED' || error.code === 'NOT_FOUND') {
        setMessage(
          error.code === 'NOT_FOUND'
            ? '프로젝트, 담당자 또는 TC를 찾을 수 없습니다. 선택을 확인하세요.'
            : '프로젝트 기본 SUT가 변경되었습니다. 대상 이름과 주소를 다시 확인한 뒤 회차를 만들어 주세요.',
        )
        await refresh()
      } else if (error.status === 403) {
        setMessage('회차 만들기 요청이 거절되었습니다. 다시 시도하세요.')
        if (session.state !== 'failed') await refresh()
      } else if (error.code === 'PROFILE_UNAVAILABLE') {
        rereadEnvironment(client, user)
        setMessage('이 회차에서 고른 프로필이 삭제됐습니다. 「내 회차 프로필」에서 다른 프로필을 고르세요.')
      } else if (error.code === 'INVALID_PAYLOAD') {
        setMessage('입력한 SUT와 버전, 담당자를 확인하세요.')
      } else {
        setMessage('회차 만들기 요청이 거절되었습니다.')
      }
      const currentOptions = client.getQueryState(options(user, project.id).queryKey)
      setFailureView({
        canWrite: currentOptions?.data?.canWriteRounds ?? canWrite,
        failed: currentOptions ? currentOptions.status === 'error' : failed,
      })
    } finally {
      submitting.current = false
      if (active.current) setPending(false)
    }
  }

  // 테스트 계정이 필요한 회차는 만들기만 할 수 있다.
  const needsAccount = data.accountTargets.length > 0
  const connection = view ? connectionBlock(view) : null
  const fault = view ? profileBlock(view, choice) : null
  const others = !!view && hasOtherProfile(view, choice)
  let runReason: ReactNode = null
  // 생성 결과를 모르는 동안에는 「다시 시도」로만 보낸다. 새 키로 보내면 회차가 두 번 만들어질 수 있다.
  let runHeld = pending || failed || !canWrite || !users.length || disconnected || !!retryWrite
  if (!needsAccount && canWrite && !disconnected && !retryWrite) {
    if (!view) {
      runHeld = true
      runReason = loadingEnvironment ? null : unknownValue
    } else if (connection) {
      runHeld = true
      runReason = (
        <Reason
          text={
            view.connection === 'offline'
              ? 'PC가 오프라인이라 TC를 실행할 수 없습니다. 회차만 먼저 만들 수 있습니다.'
              : connection.text
          }
          link={connection.link}
        />
      )
    } else if (fault) {
      runHeld = true
      const next = others ? otherProfileHint : ' 회차만 먼저 만들 수 있습니다.'
      runReason = <Reason text={fault.text + next} link={fault.link} />
    } else if (!cases.length) {
      runHeld = true
      runReason = '실행할 TC를 고르세요.'
    } else runReason = waitSentence(view, choice)
  }
  return (
    <form
      className="stack min-w-0"
      noValidate
      onSubmit={submit}
      onCompositionStart={() => {
        composing.current = true
      }}
      onCompositionEnd={() => {
        composing.current = false
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && (composing.current || e.nativeEvent.isComposing || e.keyCode === 229))
          e.preventDefault()
      }}
    >
      <LeaveGuard
        dirty={dirty}
        onBlock={() => {
          if (!confirming) return null
          setConfirming(false)
          return runButton.current
        }}
      />
      <StickyFormHeader className="grid gap-2 py-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <h1 ref={heading} tabIndex={-1} className="mr-auto min-w-0 text-lg leading-7 font-semibold outline-none">
            회차 만들기
          </h1>
          <Button asChild variant="ghost">
            <Link to="/rounds" search={{ project: project.key, q, filter }}>
              취소
            </Link>
          </Button>
          <Button
            ref={createButton}
            type="submit"
            variant={needsAccount ? 'default' : 'outline'}
            className={lockedButtonClass}
            aria-disabled={pending || failed || !canWrite}
            aria-describedby={!canWrite ? 'write-info' : undefined}
            {...(!pending && !failed && canWrite ? offlineButton(needsAccount ? 'default' : 'outline') : undefined)}
          >
            {pending ? '만드는 중' : '회차 만들기'}
          </Button>
          {!needsAccount && (
            <Button
              ref={runButton}
              type="button"
              className={lockedButtonClass}
              aria-disabled={runHeld || !cases.length}
              aria-describedby={
                disconnected
                  ? connectionNoticeId
                  : !canWrite
                    ? 'write-info'
                    : retryWrite && !failed
                      ? 'create-unknown'
                      : runReason
                        ? 'run-info'
                        : undefined
              }
              onClick={() => {
                if (!blockWrite() && !runHeld && cases.length && writable() && newRound()) setConfirming(true)
              }}
            >
              만들고 실행 ({cases.length})
            </Button>
          )}
        </div>
        {needsAccount && (
          <p className="muted text-right text-xs leading-4 [overflow-wrap:anywhere]">
            테스트 계정이 필요한 대상({data.accountTargets.join(', ')})에서는 아직 TC 실행을 지원하지 않습니다.
          </p>
        )}
        {runReason && (
          <p id="run-info" role="status" className="muted text-right text-xs leading-4 [overflow-wrap:anywhere]">
            {runReason}
          </p>
        )}
      </StickyFormHeader>
      {(!canWrite || failed || message || retryWrite) && (
        <div ref={failureNotice} className="stack">
          {!canWrite && (
            <p role="alert" id="write-info">
              {noWrite}
            </p>
          )}
          {failed && <Failure area="options" retry={() => void refresh()} />}
          {canWrite && message && <p role="alert">{message}</p>}
          {canWrite && retryWrite && !failed && (
            <>
              <p role="alert" id="create-unknown">
                회차 생성 결과를 확인하지 못했습니다. 다시 시도하세요.
              </p>
              <Button
                onClick={() => heading.current?.focus()}
                className="self-start"
                variant="outline"
                type="submit"
                {...offlineButton('outline', undefined, 'self-start')}
              >
                다시 시도
              </Button>
            </>
          )}
        </div>
      )}
      {removed.length > 0 && <p role="alert">더 이상 선택할 수 없어 제외했습니다. {removed.join(', ')}</p>}
      <fieldset ref={fields} disabled={pending || !canWrite} className="stack min-w-0">
        <SectionCard>
          <h2 className="text-sm leading-5 font-semibold">회차 정보</h2>
          <div className="grid gap-4 sm:grid-cols-3">
            <label>
              프로젝트
              <Input value={project.name} readOnly />
            </label>
            <label>
              회차 이름 (선택)
              <Input
                maxLength={100}
                value={name}
                onChange={(e) => {
                  edit()
                  setName(e.target.value)
                }}
              />
            </label>
            <div className="grid content-start gap-2">
              <label>
                SUT 버전
                <Input
                  required
                  value={version}
                  onChange={(e) => {
                    edit()
                    setVersion(e.target.value)
                  }}
                  aria-invalid={invalidVersion}
                  aria-describedby={invalidVersion ? 'sut-version-error' : undefined}
                />
              </label>
              {invalidVersion && (
                <p role="alert" id="sut-version-error">
                  버전을 입력하세요.
                </p>
              )}
            </div>
          </div>
          <SelectField className="grid gap-1">
            SUT 주소
            <Select
              disabled={pending || !canWrite}
              value={defaults ? 'defaults' : 'custom'}
              onValueChange={(value) => {
                edit()
                setSnapshot(value === 'custom' ? data.sutUrls : null)
                setDefaults(value === 'defaults')
              }}
            >
              <SelectTrigger
                aria-label="SUT 주소"
                className="w-full"
                aria-invalid={invalidTargets && defaults}
                aria-describedby={invalidTargets && defaults ? 'sut-target-error' : undefined}
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="defaults" disabled={!data.sutUrls}>
                  프로젝트 기본값
                </SelectItem>
                <SelectItem value="custom">직접 입력</SelectItem>
              </SelectContent>
            </Select>
          </SelectField>
          {defaults ? (
            <dl className="divide-y text-sm">
              {Object.entries(data.sutUrls ?? {}).map(([key, url]) => (
                <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,3fr)] gap-4 py-2" key={key}>
                  <dt className="text-muted-foreground">{key}</dt>
                  <dd className="font-mono">{url}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <>
              {targets.map((t, i) => (
                <div
                  key={t.id}
                  className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-end gap-2 sm:grid-cols-[1fr_2fr_auto]"
                >
                  <label className="col-span-2 sm:col-span-1">
                    SUT 이름
                    <Input
                      ref={(node) => {
                        if (node) names.current.set(t.id, node)
                        else names.current.delete(t.id)
                      }}
                      aria-invalid={invalidTargets && targetErrors[i]?.name}
                      aria-describedby={invalidTargets && targetErrors[i]?.name ? 'sut-target-error' : undefined}
                      value={t.key}
                      onChange={(e) => updateTarget(t.id, 'key', e.target.value)}
                    />
                  </label>
                  <label>
                    SUT 주소
                    <Input
                      placeholder="https://"
                      aria-invalid={invalidTargets && targetErrors[i]?.address}
                      aria-describedby={invalidTargets && targetErrors[i]?.address ? 'sut-target-error' : undefined}
                      value={t.url}
                      onChange={(e) => updateTarget(t.id, 'url', e.target.value)}
                    />
                  </label>
                  <IconButton
                    variant="outline"
                    label={`SUT ${i + 1} 삭제`}
                    className="mb-0.5"
                    onClick={() => {
                      edit()
                      const neighbor = targets[i + 1] ?? targets[i - 1]
                      const focus = neighbor ? names.current.get(neighbor.id) : addTarget.current
                      focus?.focus()
                      setCustomTargets(targets.filter((other) => other.id !== t.id))
                    }}
                  >
                    <Trash2 aria-hidden="true" />
                  </IconButton>
                </div>
              ))}
              <Button
                variant="outline"
                type="button"
                ref={addTarget}
                aria-label="SUT 추가"
                data-focus-error={invalidTargets && !targets.length ? '' : undefined}
                aria-describedby={invalidTargets && !targets.length ? 'sut-target-error' : undefined}
                className="justify-self-start"
                onClick={() => {
                  edit()
                  setCustomTargets([...targets, { id: nextId.current--, key: '', url: '' }])
                }}
              >
                <Plus aria-hidden="true" data-icon="inline-start" />
                SUT
              </Button>
            </>
          )}
          {invalidTargets && (
            <p role="alert" id="sut-target-error">
              {!targets.length
                ? '테스트 대상을 한 개 이상 지정하세요.'
                : 'SUT 이름은 영문 소문자로 시작하고 소문자, 숫자, 밑줄만 사용하세요. 중복되지 않는 이름과 HTTP(S) 주소를 입력하세요.'}
            </p>
          )}
          <p className="muted text-sm">회차를 만들면 SUT와 버전은 바꿀 수 없습니다.</p>
        </SectionCard>
        <SectionCard>
          <h2 className="text-sm leading-5 font-semibold">회차 담당자</h2>
          {!users.length && (
            <p
              role="alert"
              id="assignees-error"
              tabIndex={data.assigneeCandidates.length ? undefined : -1}
              data-focus-error={data.assigneeCandidates.length ? undefined : ''}
            >
              회차 담당자를 한 명 이상 선택하세요.
            </p>
          )}
          <div className="flex flex-wrap gap-4">
            {data.assigneeCandidates.map((person) => (
              <label className="flex min-w-0 items-center gap-2 text-sm" key={person.userId}>
                <Checkbox
                  checked={users.includes(person.userId)}
                  aria-invalid={attempted && !users.length}
                  aria-describedby={!users.length ? 'assignees-error' : undefined}
                  disabled={pending || !canWrite || (users.length === 1 && users[0] === person.userId)}
                  onCheckedChange={() => {
                    edit()
                    setUsers(toggle(users, person.userId))
                  }}
                />
                <span>
                  {person.email}
                  {person.userId === user ? ' (나)' : ''}
                </span>
              </label>
            ))}
          </div>
        </SectionCard>
        {view && (
          <SectionCard>
            <h2 className="text-sm leading-5 font-semibold">내 회차 프로필</h2>
            <SelectField className="grid justify-items-start gap-1">
              TC 실행 프로필
              <Select
                disabled={pending || !canWrite}
                value={profile}
                onValueChange={(value) => {
                  edit()
                  setProfile(value)
                }}
              >
                <SelectTrigger aria-label="TC 실행 프로필" className="w-full max-w-md">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {!chosenProfile(view, choice) && choice && (
                    <SelectItem value={choice} disabled>
                      삭제된 프로필
                    </SelectItem>
                  )}
                  <ProfileOptions view={view} selected={profile} />
                </SelectContent>
              </Select>
            </SelectField>
          </SectionCard>
        )}
        <Picker
          cases={data.cases}
          categories={data.categories}
          fresh={!failed}
          selected={cases}
          change={(ids) => {
            edit()
            setCases(ids)
          }}
        />
      </fieldset>
      {confirming && (
        <CreateRunDialog
          user={user}
          choice={choice}
          cases={data.cases.filter((tc) => cases.includes(tc.tcId))}
          close={() => setConfirming(false)}
          restore={() => {
            const focused = invalidConfirmation.current && focusFirstError(fields.current)
            invalidConfirmation.current = false
            if (!focused) (runButton.current ?? heading.current)?.focus({ preventScroll: true })
          }}
          confirm={(run) => {
            setConfirming(false)
            const body = newRound()
            invalidConfirmation.current = !body
            if (body && writable()) void send({ body, id: crypto.randomUUID(), run })
          }}
        />
      )}
    </form>
  )
}
