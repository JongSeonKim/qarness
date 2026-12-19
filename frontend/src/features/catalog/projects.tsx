import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { type FormEvent, useState } from 'react'

import {
  catalogError,
  createProject,
  managedProjects,
  projectDetail,
  projectList,
  renameProject,
  saveTargets,
} from '@/api/catalog'
import type { ProjectDetail, TargetInput } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { formText } from '@/ui/form'
import { Input } from '@/ui/input'
import { Select, SelectContent, SelectField, SelectItem, SelectTrigger, SelectValue } from '@/ui/select'

export function Projects({ userId }: { userId: string }) {
  const query = useQuery(managedProjects(userId))
  return (
    <section className="stack">
      <h1>프로젝트</h1>
      <div>
        <Link to="/admin/projects/new">프로젝트 만들기</Link>
      </div>
      {query.isPending && <p role="status">프로젝트를 불러오는 중</p>}
      {query.isError && <p role="alert">{catalogError(query.error)}</p>}
      {query.data?.length === 0 && <p>프로젝트가 아직 없습니다.</p>}
      {query.data && query.data.length > 0 && (
        <ul className="stack">
          {query.data.map((item) => (
            <li key={item.id}>
              <Link to="/admin/projects/$projectId" params={{ projectId: item.id }}>
                {item.name} · {item.key}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

const emptyTarget = { name: '', url: '', kind: 'none', testAccountRef: null } satisfies TargetInput

export function NewProject({ userId }: { userId: string }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const access = useQuery(managedProjects(userId))
  const [created, setCreated] = useState<string | null>(null)
  const action = useMutation({
    mutationFn: async (form: FormData) => {
      const id = created ?? (await createProject({ name: formText(form, 'name'), key: formText(form, 'key') })).id
      setCreated(id)
      const url = formText(form, 'url').trim()
      if (url)
        await saveTargets(id, { expectedVersion: 0, targets: [{ name: formText(form, 'target'), url, kind: 'none' }] })
      return id
    },
    onSuccess: async (id) => {
      await client.invalidateQueries({ queryKey: projectList(userId).queryKey })
      await navigate({ to: '/admin/projects/$projectId', params: { projectId: id } })
    },
  })
  if (access.isPending) return <p role="status">프로젝트 관리 권한을 확인하는 중</p>
  if (access.isError) return <p role="alert">{catalogError(access.error)}</p>
  return (
    <section className="stack">
      <h1>프로젝트 만들기</h1>
      <form
        className="account-card stack"
        onSubmit={(event) => {
          event.preventDefault()
          action.mutate(new FormData(event.currentTarget))
        }}
      >
        <label>
          프로젝트 이름
          <Input name="name" maxLength={100} required readOnly={created !== null} />
        </label>
        <label>
          TC 번호 앞글자
          <Input
            name="key"
            pattern="[A-Z][A-Z0-9]{1,11}"
            minLength={2}
            maxLength={12}
            required
            readOnly={created !== null}
          />
        </label>
        <p className="muted">대문자로 시작하는 대문자·숫자 2~12자입니다. 만든 뒤에는 바꿀 수 없습니다.</p>
        <fieldset className="stack">
          <legend>첫 테스트 대상 (선택)</legend>
          <label>
            대상 이름
            <Input name="target" defaultValue="default" pattern="[a-z][a-z0-9_]*" required />
          </label>
          <label>
            SUT 주소
            <Input name="url" type="url" placeholder="https://test.example.org" />
          </label>
        </fieldset>
        {action.isError && (
          <p role="alert">
            {created ? '프로젝트를 만들었습니다. 테스트 대상만 다시 저장할 수 있습니다. ' : ''}
            {catalogError(action.error)}
          </p>
        )}
        <div className="flex items-center gap-3">
          <Button disabled={action.isPending}>{created ? '테스트 대상 저장' : '만들기'}</Button>
          {created ? (
            <Link to="/admin/projects/$projectId" params={{ projectId: created }}>
              프로젝트 열기
            </Link>
          ) : (
            <Link to="/admin/projects">취소</Link>
          )}
        </div>
      </form>
    </section>
  )
}

function Targets({ item, userId }: { item: ProjectDetail; userId: string }) {
  const client = useQueryClient()
  const saved = item.sutTargets
  const [targets, setTargets] = useState<TargetInput[]>(saved?.targets ?? [])
  const action = useMutation({
    mutationFn: () => saveTargets(item.id, { expectedVersion: saved?.version ?? 0, targets }),
    onSuccess: async (updated) => {
      setTargets(updated.targets)
      await client.invalidateQueries({ queryKey: projectDetail(userId, item.id).queryKey })
    },
  })
  const edit = (index: number, patch: Partial<TargetInput>) =>
    setTargets((old) => old.map((target, i) => (i === index ? { ...target, ...patch } : target)))
  return (
    <form
      className="stack"
      onSubmit={(event) => {
        event.preventDefault()
        action.mutate()
      }}
    >
      <h2>테스트 대상</h2>
      {targets.map((target, index) => (
        <fieldset className="stack rounded-md border p-3" key={index}>
          <legend>테스트 대상 {index + 1}</legend>
          <label>
            대상 이름
            <Input
              pattern="[a-z][a-z0-9_]*"
              required
              value={target.name}
              onChange={(event) => edit(index, { name: event.target.value })}
            />
          </label>
          <label>
            SUT 주소
            <Input
              type="url"
              required
              value={target.url}
              onChange={(event) => edit(index, { url: event.target.value })}
            />
          </label>
          <SelectField>
            테스트 계정
            <Select
              value={target.kind ?? 'none'}
              onValueChange={(value) => edit(index, { kind: value as TargetInput['kind'], testAccountRef: null })}
            >
              <SelectTrigger aria-label="테스트 계정" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent aria-label="테스트 계정">
                <SelectItem value="none">없음</SelectItem>
                <SelectItem value="account">계정</SelectItem>
                <SelectItem value="api_key">API 키</SelectItem>
              </SelectContent>
            </Select>
          </SelectField>
          {target.kind && target.kind !== 'none' && (
            <label>
              비밀 참조
              <Input
                required
                pattern="secret://[A-Z][A-Z0-9_]{1,127}"
                placeholder="secret://QA_SUT_ACCOUNT"
                value={target.testAccountRef ?? ''}
                onChange={(event) => edit(index, { testAccountRef: event.target.value })}
              />
            </label>
          )}
          <div>
            <Button
              variant="outline"
              type="button"
              onClick={() => setTargets((old) => old.filter((_, i) => i !== index))}
            >
              대상 제거
            </Button>
          </div>
        </fieldset>
      ))}
      <div className="flex gap-3">
        <Button variant="outline" type="button" onClick={() => setTargets((old) => [...old, emptyTarget])}>
          대상 추가
        </Button>
        <Button disabled={action.isPending}>테스트 대상 저장</Button>
      </div>
      {action.isError && <p role="alert">{catalogError(action.error)}</p>}
      {action.isSuccess && <p role="status">테스트 대상을 저장했습니다.</p>}
    </form>
  )
}

export function ProjectEditor({ userId, projectId }: { userId: string; projectId: string }) {
  const client = useQueryClient()
  const query = useQuery(projectDetail(userId, projectId))
  const mutation = useMutation({
    mutationFn: (name: string) => renameProject(projectId, name),
    onSuccess: (result) => {
      client.setQueryData(projectDetail(userId, projectId).queryKey, result)
      void client.invalidateQueries({ queryKey: projectList(userId).queryKey })
    },
  })
  if (query.isPending) return <p role="status">프로젝트를 불러오는 중</p>
  if (query.isError) return <p role="alert">{catalogError(query.error)}</p>
  const item = query.data
  if (item.sutTargets === null) return <p role="alert">프로젝트 관리 권한이 없습니다.</p>
  function rename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    mutation.mutate(formText(new FormData(event.currentTarget), 'name'))
  }
  return (
    <section className="stack">
      <h1>{item.name}</h1>
      <form className="stack" onSubmit={rename} key={item.name}>
        <label>
          프로젝트 이름
          <Input name="name" maxLength={100} required defaultValue={item.name} />
        </label>
        <div>
          <Button variant="outline" disabled={mutation.isPending}>
            이름 저장
          </Button>
        </div>
      </form>
      {mutation.isError && <p role="alert">{catalogError(mutation.error)}</p>}
      <dl className="rounded-lg border bg-white p-4">
        <dt>TC 번호 앞글자</dt>
        <dd className="font-semibold">{item.key}</dd>
      </dl>
      <Targets item={item} userId={userId} />
      <div>
        <Link to="/tcs" search={{ project: item.key }}>
          TC 열기
        </Link>{' '}
        ·{' '}
        <Link to="/tools" search={{ project: item.key }}>
          Tool 정의 열기
        </Link>
      </div>
    </section>
  )
}
