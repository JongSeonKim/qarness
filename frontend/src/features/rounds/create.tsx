import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { type FormEvent, useLayoutEffect, useRef, useState } from 'react'

import { AccountError, tabUser } from '@/api/accounts'
import { createRound, options, roundKey } from '@/api/rounds'
import type { RoundCreate, RoundOptions } from '@/api/schema.gen'
import { LeaveGuard } from '@/domain/leave-guard'
import { Button } from '@/ui/button'
import { Checkbox } from '@/ui/checkbox'
import { Input } from '@/ui/input'

import { Picker } from './picker'
import { card, Failure, noWrite, type Scope } from './screen'
import { toggle } from './search'

type Props = Scope & { q?: string }

export function NewRound(props: Props) {
  const query = useQuery(options(props.user, props.project.id))
  if (!query.data) return query.isError ? <Failure retry={() => void query.refetch()} /> : <p>불러오는 중</p>
  if (!query.isFetchedAfterMount && query.isFetching) return <p>불러오는 중</p>
  return (
    <RoundForm
      {...props}
      initial={query.data.data}
      writable={query.data.writable && !query.isError}
      refresh={async () => (await query.refetch()).data?.data}
    />
  )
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

function RoundForm({
  project,
  user,
  q,
  initial,
  writable,
  refresh,
}: Props & { initial: RoundOptions; writable: boolean; refresh: () => Promise<RoundOptions | undefined> }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const active = useRef(false)
  useLayoutEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  const [data, setData] = useState(initial)
  const [needsRefresh, setNeedsRefresh] = useState(false)
  const [name, setName] = useState('')
  const [version, setVersion] = useState('')
  const [defaults, setDefaults] = useState(!!initial.sutUrls)
  const [targets, setTargets] = useState(() =>
    Object.entries(initial.sutUrls ?? { '': '' }).map(([key, url], id) => ({ key, url, id })),
  )
  const nextId = useRef(targets.length)
  const [users, setUsers] = useState([user])
  const [cases, setCases] = useState<string[]>([])
  const [dirty, setDirty] = useState(false)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [attempted, setAttempted] = useState(false)
  const key = useRef('')
  const submitting = useRef(false)
  const composing = useRef(false)
  const validTargets = defaults
    ? !!data.sutUrls
    : targets.length > 0 &&
      new Set(targets.map((t) => t.key)).size === targets.length &&
      targets.every((t) => /^[a-z][a-z0-9_]*$/.test(t.key) && validAddress(t.url))
  function edit() {
    key.current = ''
    setDirty(true)
    setMessage('')
  }
  function updateTarget(id: number, field: 'key' | 'url', value: string) {
    edit()
    setTargets(targets.map((t) => (t.id === id ? { ...t, [field]: value } : t)))
  }
  async function reloadDefaults() {
    const latest = await refresh()
    if (!active.current || tabUser() !== user) return
    if (!latest || latest.defaultsRevision === data.defaultsRevision) {
      setNeedsRefresh(true)
      setMessage('변경된 기본 SUT를 불러오지 못했습니다.')
      return
    }
    setNeedsRefresh(false)
    setData(latest)
    setDefaults(!!latest.sutUrls)
    if (!latest.sutUrls) setTargets([{ id: nextId.current++, key: '', url: '' }])
    key.current = ''
    setMessage('프로젝트 기본 SUT가 변경되었습니다. 대상 이름과 주소를 다시 확인한 뒤 회차를 만들어 주세요.')
  }
  async function submit(e: FormEvent) {
    e.preventDefault()
    if (composing.current || submitting.current || needsRefresh || !writable || tabUser() !== user) return
    setAttempted(true)
    if (!validTargets || !version.trim() || !users.length) return
    const body: RoundCreate = {
      ...(name.trim() ? { name: name.trim() } : {}),
      sutVersion: version.trim(),
      assigneeIds: users,
      tcIds: cases,
      ...(defaults
        ? { defaultsRevision: data.defaultsRevision }
        : { sutUrls: Object.fromEntries(targets.map((t) => [t.key, t.url])) }),
    }
    key.current ||= crypto.randomUUID()
    submitting.current = true
    setPending(true)
    setMessage('')
    try {
      const result = await createRound(project.id, body, key.current)
      if (!active.current || tabUser() !== user) return
      setDirty(false)
      void client.invalidateQueries({ queryKey: roundKey(user, project.id) })
      await navigate({
        to: '/rounds/$no',
        params: { no: String(result.roundNo) },
        search: { project: project.key, q },
        state: { roundId: result.roundId },
        ignoreBlocker: true,
      })
    } catch (error) {
      if (!active.current || tabUser() !== user) return
      if (error instanceof AccountError && error.code === 'DEFAULTS_CHANGED') {
        await reloadDefaults()
      } else if (error instanceof AccountError && error.code === 'SCOPE_DENIED') setMessage(noWrite)
      else if (error instanceof AccountError && error.code === 'NOT_FOUND')
        setMessage('프로젝트, 담당자 또는 TC를 찾을 수 없습니다. 선택을 확인하세요.')
      else if (error instanceof AccountError && error.code === 'INVALID_PAYLOAD')
        setMessage('입력한 SUT와 버전, 담당자를 확인하세요.')
      else setMessage('회차 생성 결과를 확인하지 못했습니다. 다시 시도하세요.')
    } finally {
      submitting.current = false
      if (active.current) setPending(false)
    }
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
      <LeaveGuard dirty={dirty} />
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto">회차 만들기</h1>
        <Button asChild variant="outline">
          <Link to="/rounds" search={{ project: project.key, q }}>
            취소
          </Link>
        </Button>
        <Button type="submit" aria-disabled={pending || needsRefresh || !writable}>
          {pending ? '만드는 중' : '회차 만들기'}
        </Button>
      </div>
      {!writable && !needsRefresh && <p role="alert">{noWrite}</p>}
      {needsRefresh && (
        <Button type="button" onClick={() => void reloadDefaults()}>
          다시 시도
        </Button>
      )}
      {message && <p role="alert">{message}</p>}
      <fieldset disabled={pending || !writable} className="stack min-w-0">
        <section className={card}>
          <h2>회차 기준</h2>
          <p className="text-sm">프로젝트 · {project.name}</p>
          <div className="grid gap-4 sm:grid-cols-2">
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
            <label>
              버전
              <Input
                required
                value={version}
                onChange={(e) => {
                  edit()
                  setVersion(e.target.value)
                }}
                aria-invalid={attempted && !version.trim()}
              />
            </label>
          </div>
          {attempted && !version.trim() && <p role="alert">버전을 입력하세요.</p>}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3>SUT</h3>
            {data.sutUrls && (
              <label className="flex items-center gap-2 text-sm">
                <Checkbox
                  checked={defaults}
                  onCheckedChange={(checked) => {
                    edit()
                    setDefaults(checked === true)
                  }}
                />
                프로젝트 기본 SUT 사용
              </label>
            )}
          </div>
          {defaults ? (
            Object.entries(data.sutUrls ?? {}).map(([key, url]) => (
              <p className="bg-muted rounded-lg p-3 text-sm" key={key}>
                <strong>{key}</strong> · {url}
              </p>
            ))
          ) : (
            <>
              {targets.map((t, i) => (
                <div key={t.id} className="grid min-w-0 items-end gap-2 sm:grid-cols-[1fr_2fr_auto]">
                  <label>
                    SUT 이름
                    <Input value={t.key} onChange={(e) => updateTarget(t.id, 'key', e.target.value)} />
                  </label>
                  <label>
                    SUT 주소
                    <Input
                      placeholder="https://"
                      value={t.url}
                      onChange={(e) => updateTarget(t.id, 'url', e.target.value)}
                    />
                  </label>
                  <Button
                    variant="outline"
                    type="button"
                    aria-label={`SUT ${i + 1} 삭제`}
                    onClick={() => {
                      edit()
                      setTargets(targets.filter((other) => other.id !== t.id))
                    }}
                  >
                    삭제
                  </Button>
                </div>
              ))}
              <Button
                variant="outline"
                type="button"
                className="justify-self-start"
                onClick={() => {
                  edit()
                  setTargets([...targets, { id: nextId.current++, key: '', url: '' }])
                }}
              >
                SUT 추가
              </Button>
            </>
          )}
          {attempted && !validTargets && (
            <p role="alert">
              {!targets.length
                ? '테스트 대상을 한 개 이상 지정하세요.'
                : 'SUT 이름은 영문 소문자로 시작하고 소문자, 숫자, 밑줄만 사용하세요. 중복되지 않는 이름과 HTTP(S) 주소를 입력하세요.'}
            </p>
          )}
          <p className="muted text-sm">회차를 만들면 SUT와 버전은 바꿀 수 없습니다.</p>
        </section>
        <section className={card}>
          <h2>회차 담당자</h2>
          <div className="flex flex-wrap gap-4">
            {data.assigneeCandidates.map((person) => (
              <label className="flex min-w-0 items-center gap-2 text-sm" key={person.userId}>
                <Checkbox
                  checked={users.includes(person.userId)}
                  disabled={pending || !writable || (users.length === 1 && users[0] === person.userId)}
                  onCheckedChange={() => {
                    edit()
                    setUsers(toggle(users, person.userId))
                  }}
                />
                <span>{person.email}</span>
              </label>
            ))}
          </div>
        </section>
        <Picker
          cases={data.cases}
          selected={cases}
          change={(ids) => {
            edit()
            setCases(ids)
          }}
        />
      </fieldset>
    </form>
  )
}
