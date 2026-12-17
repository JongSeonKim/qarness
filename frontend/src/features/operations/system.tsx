import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'

import { AccountError } from '@/api/accounts'
import { systemInfo } from '@/api/operations'
import type { DatabaseStatus, EvidenceStorageStatus, SystemInfo } from '@/api/schema.gen'

type Check = DatabaseStatus | EvidenceStorageStatus

const checkLabels: Record<Check['status'], string> = {
  connected: '연결됨',
  failed: '점검 실패',
  unknown: '미확인',
  stale: '점검 지연',
}

const failureLabels = {
  timeout: '시간 초과',
  unreachable: '연결할 수 없음',
  access_denied: '접근 권한 확인 필요',
  check_failed: '점검 실패',
}

const failureHints = {
  timeout: '서비스 응답이 지연되고 있습니다. 서비스 상태를 확인한 뒤 다시 시도하세요.',
  unreachable: '서비스에 연결할 수 없습니다. 서비스와 네트워크 상태를 확인하세요.',
  access_denied: '서비스 접근 권한을 확인하세요.',
  check_failed: '서비스 상태를 확인한 뒤 다시 시도하세요.',
}

function checkedTime(value: string | null) {
  return value ? new Date(value).toLocaleString('ko-KR') : '확인 불가'
}

function Metric({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div>
      <dt className="muted">{name}</dt>
      <dd className="mt-0.5 font-medium">{children}</dd>
    </div>
  )
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="stack min-w-0 rounded-[10px] border border-zinc-200 bg-white p-4">
      <h2 className="text-base font-semibold">{title}</h2>
      {children}
    </section>
  )
}

function CheckDetails({ check }: { check: Check }) {
  return (
    <>
      <Metric name="상태">{check.errorCode ? failureLabels[check.errorCode] : checkLabels[check.status]}</Metric>
      <Metric name="마지막 점검">{checkedTime(check.checkedAt)}</Metric>
    </>
  )
}

function CheckHint({ check }: { check: Check }) {
  if (check.status === 'unknown' || check.status === 'stale') {
    return <p className="muted">다음 점검이 끝난 뒤 다시 조회하세요.</p>
  }
  if (check.status === 'failed' && check.errorCode) {
    return <p className="text-red-700">{failureHints[check.errorCode]}</p>
  }
  return null
}

function SystemCards({ info }: { info: SystemInfo }) {
  const { evidenceStorage, database } = info
  const mismatch = database.schemaRevision !== null && database.schemaRevision !== database.expectedRevision
  const overall =
    evidenceStorage.status === 'failed' || database.status === 'failed'
      ? '실패'
      : mismatch || evidenceStorage.status !== 'connected' || database.status !== 'connected'
        ? '확인 필요'
        : '정상'

  return (
    <>
      <p role="status" className="font-semibold">
        전체 상태 · {overall}
      </p>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="서버">
          <dl className="grid gap-3">
            <Metric name="진입 상태">준비 완료</Metric>
            <Metric name="채널">{info.channel === 'production' ? '운영' : '테스트'}</Metric>
            <Metric name="조회 기준 시각">{checkedTime(info.asOf)}</Metric>
            <Metric name="플랫폼별 승인 버전">
              {info.approvedReleases.length > 0 ? (
                <ul>
                  {info.approvedReleases.map((release) => (
                    <li key={release.linuxPlatform}>
                      {release.linuxPlatform} · {release.runnerRelease}
                    </li>
                  ))}
                </ul>
              ) : (
                '승인 버전 없음'
              )}
            </Metric>
          </dl>
        </Card>
        <Card title="증거 저장소">
          <dl className="grid gap-3">
            <CheckDetails check={evidenceStorage} />
            <Metric name="등록된 증거 용량">
              {evidenceStorage.usedBytes === null
                ? '확인 불가'
                : `${evidenceStorage.usedBytes.toLocaleString('ko-KR')} B`}
            </Metric>
            <Metric name="마지막 증거 등록">{checkedTime(evidenceStorage.lastWriteAt)}</Metric>
          </dl>
          <CheckHint check={evidenceStorage} />
        </Card>
        <Card title="데이터베이스">
          <dl className="grid gap-3">
            <CheckDetails check={database} />
            <Metric name="엔진">{database.engine}</Metric>
            <Metric name="엔진 버전">{database.engineVersion ?? '확인 불가'}</Metric>
            <Metric name="실제 스키마 리비전">{database.schemaRevision ?? '확인 불가'}</Metric>
            <Metric name="배포 요구 리비전">{database.expectedRevision}</Metric>
          </dl>
          {mismatch && <p className="text-amber-800">스키마 리비전이 다릅니다. 배포 마이그레이션을 확인하세요.</p>}
          <CheckHint check={database} />
        </Card>
      </div>
    </>
  )
}

function errorMessage(error: Error) {
  if (error instanceof AccountError) {
    if (error.code === 'FORBIDDEN') return '시스템 정보를 볼 권한이 없습니다.'
    if (error.code === 'SESSION_EXPIRED') return '로그인 세션이 만료되었습니다.'
  }
  return '시스템 정보를 확인할 수 없습니다.'
}

export function System({ userId }: { userId: string }) {
  const query = useQuery({
    queryKey: ['system-info', userId],
    queryFn: ({ signal }) => systemInfo(signal),
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: 'always',
    gcTime: 0,
    retry: false,
  })
  return (
    <section className="stack">
      <div className="flex items-center justify-between gap-3">
        <h1>시스템 정보</h1>
        {!query.isError && (
          <button type="button" disabled={query.isFetching} onClick={() => void query.refetch()}>
            새로고침
          </button>
        )}
      </div>
      {query.isPending && <p role="status">시스템 정보를 불러오는 중</p>}
      {query.isError ? (
        <div className="stack items-start rounded-[10px] border border-zinc-200 bg-white p-4">
          <p role="alert">{errorMessage(query.error)}</p>
          <button type="button" disabled={query.isFetching} onClick={() => void query.refetch()}>
            다시 시도
          </button>
        </div>
      ) : (
        query.isSuccess && <SystemCards info={query.data} />
      )}
    </section>
  )
}
