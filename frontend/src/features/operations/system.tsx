import { useQuery } from '@tanstack/react-query'
import { RefreshCw } from 'lucide-react'
import type { ReactNode } from 'react'

import { AccountError } from '@/api/accounts'
import { systemInfo } from '@/api/operations'
import type { DatabaseStatus, EvidenceStorageStatus, SystemInfo } from '@/api/schema.gen'
import { Alert, AlertDescription, AlertTitle } from '@/ui/alert'
import { Badge } from '@/ui/badge'
import { Button } from '@/ui/button'
import { formatDateTime } from '@/ui/date-time'
import { IconButton } from '@/ui/icon-button'
import { PageHeader } from '@/ui/page-header'

type Check = DatabaseStatus | EvidenceStorageStatus
type CheckTarget = 'storage' | 'database'

const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'] as const

function formatBytes(bytes: number | null) {
  if (bytes === null) return '확인 불가'
  let value = bytes
  let unit = 0
  if (value >= 1024) {
    do {
      value /= 1024
      unit += 1
    } while (unit < units.length - 1 && Math.round(value * 10) / 10 >= 1024)
  }
  const rounded = unit === 0 ? value : Math.round(value * 10) / 10
  const text = rounded.toFixed(unit === 0 ? 0 : 1).replace(/\.0$/, '')
  return `${text} ${units[unit]}`
}

function failureMessage(code: Check['errorCode'], target: CheckTarget) {
  if (code === 'access_denied') {
    return target === 'storage'
      ? '접근 권한 확인 필요 · 증거 저장소 읽기 권한을 확인하세요.'
      : '접근 권한 확인 필요 · 데이터베이스 접근 권한을 확인하세요.'
  }
  if (code === 'timeout') return '시간 초과 · 서비스 상태를 확인한 뒤 새로고침하세요.'
  if (code === 'unreachable') return '연결할 수 없음 · 서비스와 네트워크 상태를 확인하세요.'
  return '서비스 상태를 확인한 뒤 새로고침하세요.'
}

function TimeValue({ value }: { value: string | null }) {
  return value === null ? <>확인 불가</> : <time dateTime={value}>{formatDateTime(value)}</time>
}

function StatusValue({ status }: { status: Check['status'] }) {
  if (status === 'connected') return <>연결됨</>
  if (status === 'failed')
    return (
      <Badge variant="danger" className="align-top">
        점검 실패
      </Badge>
    )
  if (status === 'stale')
    return (
      <Badge variant="warning" className="align-top">
        점검 지연
      </Badge>
    )
  return (
    <Badge variant="neutral" className="align-top">
      미확인
    </Badge>
  )
}

function Metric({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-muted-foreground text-xs leading-4">{name}</dt>
      <dd className="text-foreground text-sm leading-5 font-normal break-words">{children}</dd>
    </div>
  )
}

function Attributes({ children }: { children: ReactNode }) {
  return <dl className="grid max-w-md grid-cols-2 gap-x-4 gap-y-[22px] pb-1.5">{children}</dl>
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="bg-card border-border flex min-w-0 flex-col gap-4 rounded-[14px] border p-[15px]">
      <h2 className="text-base leading-6 font-semibold">{title}</h2>
      {children}
    </section>
  )
}

function CheckNotice({ check, target }: { check: Check; target: CheckTarget }) {
  if (check.status === 'failed') {
    return <p className="text-foreground text-xs leading-4">{failureMessage(check.errorCode, target)}</p>
  }
  if (check.status === 'stale') {
    return <p className="text-foreground text-xs leading-4">점검이 90초 넘게 갱신되지 않았습니다. 새로고침하세요.</p>
  }
  if (check.status === 'unknown') {
    return (
      <p className="text-muted-foreground text-xs leading-4">
        아직 완료된 점검이 없습니다. 첫 점검 뒤 다시 조회하세요.
      </p>
    )
  }
  return null
}

function overallStatus(storage: EvidenceStorageStatus, database: DatabaseStatus, mismatch: boolean) {
  const notes: string[] = []
  if (storage.status === 'failed') notes.push('증거 저장소 점검 실패')
  if (database.status === 'failed') notes.push('데이터베이스 점검 실패')
  if (mismatch) notes.push('데이터베이스 스키마 불일치')

  const failed = storage.status === 'failed' || database.status === 'failed'
  const attention =
    mismatch ||
    storage.status === 'stale' ||
    storage.status === 'unknown' ||
    database.status === 'stale' ||
    database.status === 'unknown'
  if (failed) return { kind: 'danger' as const, label: '실패', notes: notes.join(' · ') }
  if (attention) return { kind: 'warning' as const, label: '확인 필요', notes: notes.join(' · ') }
  return null
}

function SystemCards({ info }: { info: SystemInfo }) {
  const { evidenceStorage, database } = info
  const mismatch = database.schemaRevision !== null && database.schemaRevision !== database.expectedRevision
  const overall = overallStatus(evidenceStorage, database, mismatch)

  return (
    <>
      {/* 문제가 없으면 자리를 차지하지 않되, 나빠진 것을 읽어 주도록 칸은 남긴다. */}
      <div role="status" className="flex flex-wrap items-center gap-2 empty:absolute">
        {overall && (
          <>
            <Badge variant={overall.kind}>{overall.label}</Badge>
            {overall.notes && <span className="text-sm leading-5">{overall.notes}</span>}
          </>
        )}
      </div>
      <Card title="서버 상태">
        <Attributes>
          <Metric name="웹 준비">준비 완료</Metric>
          <Metric name="배포 채널">{info.channel}</Metric>
          <Metric name="조회 기준">
            <TimeValue value={info.asOf} />
          </Metric>
        </Attributes>
      </Card>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,320px),1fr))] items-start gap-4">
        <Card title="증거 저장소">
          <CheckNotice check={evidenceStorage} target="storage" />
          <Attributes>
            <Metric name="연결 상태">
              <StatusValue status={evidenceStorage.status} />
            </Metric>
            <Metric name="마지막 상태 확인">
              <TimeValue value={evidenceStorage.checkedAt} />
            </Metric>
            <Metric name="등록된 증거 용량">{formatBytes(evidenceStorage.usedBytes)}</Metric>
            <Metric name="마지막 증거 등록">
              <TimeValue value={evidenceStorage.lastWriteAt} />
            </Metric>
          </Attributes>
        </Card>
        <Card title="데이터베이스">
          {mismatch && (
            <Alert variant="warning" role={undefined}>
              <AlertTitle>스키마 불일치</AlertTitle>
              <AlertDescription>현재 배포의 마이그레이션 적용 상태를 확인하세요.</AlertDescription>
            </Alert>
          )}
          <CheckNotice check={database} target="database" />
          <Attributes>
            <Metric name="연결 상태">
              <StatusValue status={database.status} />
            </Metric>
            <Metric name="마지막 상태 확인">
              <TimeValue value={database.checkedAt} />
            </Metric>
            <Metric name="엔진">{database.engine}</Metric>
            <Metric name="엔진 버전">{database.engineVersion ?? '확인 불가'}</Metric>
            <Metric name="확인된 스키마 리비전">{database.schemaRevision ?? '확인 불가'}</Metric>
            <Metric name="배포 요구 리비전">{database.expectedRevision}</Metric>
          </Attributes>
        </Card>
      </div>
    </>
  )
}

function errorMessage(error: Error) {
  if (error instanceof AccountError && error.code === 'FORBIDDEN') return '시스템 정보를 볼 권한이 없습니다.'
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
      <PageHeader>
        <h1>시스템 정보</h1>
        {!query.isError && (
          <IconButton
            label="새로고침"
            variant="outline"
            size="icon"
            blocked={query.isFetching}
            aria-describedby={query.isFetching ? 'system-refresh-status' : undefined}
            onClick={() => void query.refetch()}
          >
            <RefreshCw aria-hidden="true" />
          </IconButton>
        )}
      </PageHeader>
      {query.isFetching && (
        <p id="system-refresh-status" role="status" className={query.isPending ? undefined : 'sr-only'}>
          시스템 정보를 불러오는 중
        </p>
      )}
      {query.isError ? (
        <div className="stack items-start rounded-[10px] border border-zinc-200 bg-white p-4">
          <p role="alert">{errorMessage(query.error)}</p>
          <Button variant="outline" type="button" disabled={query.isFetching} onClick={() => void query.refetch()}>
            다시 시도
          </Button>
        </div>
      ) : (
        query.isSuccess && <SystemCards info={query.data} />
      )}
    </section>
  )
}
