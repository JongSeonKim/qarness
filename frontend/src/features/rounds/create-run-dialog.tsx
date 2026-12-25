// S5 「만들고 실행」의 확인 창이다. 회차를 만들기 전에 창에 보인 프로필이 그대로인지 확인한다.
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import { tabUser } from '@/api/accounts'
import type { EnvironmentView, RoundOption } from '@/api/schema.gen'
import { filterCases } from '@/domain/catalog-filter'
import { ConnectionNotice } from '@/domain/connection-notice'
import { useEnvironment } from '@/domain/environment-context'
import { Button } from '@/ui/button'
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/ui/dialog'
import { lockedButtonClass } from '@/ui/form'
import { Switch } from '@/ui/switch'
import { useMountedRef } from '@/ui/use-mounted-ref'

import { ImpactTable, LoadFailed, Reason } from './run-parts'
import { freshEnvironment } from './run-request'
import { connectionBlock, counts, profileBlock, type SeenProfile, seenProfile } from './run-rules'
import { Loading } from './screen'
import { useCategorySearch } from './search'

interface Snapshot {
  view: EnvironmentView
  seen: SeenProfile | null
}

export function CreateRunDialog({
  user,
  choice,
  cases,
  confirm,
  close,
  restore,
}: {
  user: string
  choice: string | null
  /** 고른 TC다. */
  cases: RoundOption[]
  confirm: (run: { tcIds: string[]; seen: SeenProfile }) => void
  close: () => void
  restore: () => void
}) {
  const client = useQueryClient()
  const { view: liveView, disconnected } = useEnvironment()
  const [category] = useCategorySearch()
  const [onlyCategory, setOnlyCategory] = useState(false)
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [failed, setFailed] = useState(false)
  const [changed, setChanged] = useState(false)
  const [checking, setChecking] = useState(false)
  const busy = useRef(false)
  const activeRef = useMountedRef()
  const title = useRef<HTMLHeadingElement>(null)

  const read = useCallback(async () => {
    const view = await freshEnvironment(client, user)
    return view ? { view, seen: seenProfile(view, choice) } : null
  }, [client, user, choice])
  const known = useRef<SeenProfile | null>(null)
  // 앞서 읽은 것과 프로필이 다르면 어느 길로 읽었든 알린다.
  const show = useCallback((next: Snapshot) => {
    const before = known.current?.ref
    const after = next.seen?.ref
    if (before && (after?.profileId !== before.profileId || after.revision !== before.revision)) setChanged(true)
    known.current = next.seen ?? known.current
    setSnapshot(next)
  }, [])
  const load = useCallback(async () => {
    const next = await read()
    if (!activeRef.current) return
    setFailed(!next)
    if (next) show(next)
  }, [activeRef, read, show])
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return
    started.current = true
    void load()
  }, [load])

  const inCategory = new Set(
    filterCases(
      cases.map((tc) => ({ ...tc, key: tc.tcKey })),
      '',
      undefined,
      category,
    ).map((tc) => tc.tcId),
  )
  const included = cases.filter((tc) => !onlyCategory || inCategory.has(tc.tcId))
  const skipped = cases.length - included.length
  const blockOf = (value: Snapshot, live = value.view) => connectionBlock(live) ?? profileBlock(value.view, choice)
  const block = snapshot ? blockOf(snapshot, liveView) : null
  const disabled = failed || !snapshot?.seen || !!block || !included.length || disconnected

  async function submit() {
    if (disconnected) {
      document.getElementById('create-run-connection')?.focus()
      return
    }
    if (disabled || busy.current || !snapshot?.seen || tabUser() !== user) return
    busy.current = true
    setChecking(true)
    try {
      const latest = await read()
      if (!activeRef.current || tabUser() !== user) return
      if (!latest) {
        setFailed(true)
        return
      }
      setFailed(false)
      const { seen } = snapshot
      const same = latest.seen?.ref.profileId === seen.ref.profileId && latest.seen.ref.revision === seen.ref.revision
      if (!same || blockOf(latest)) {
        show(latest)
        return
      }
      confirm({ tcIds: included.map((tc) => tc.tcId), seen })
    } finally {
      busy.current = false
      if (activeRef.current) setChecking(false)
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <DialogContent
        aria-describedby={undefined}
        className="max-w-[min(36rem,calc(100vw_-_2rem))] [overflow-wrap:anywhere]"
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          restore()
        }}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          title.current?.focus()
        }}
      >
        <DialogHeader>
          <DialogTitle ref={title} tabIndex={-1} className="outline-none">
            회차를 만들고 실행할까요?
          </DialogTitle>
        </DialogHeader>
        <ConnectionNotice id="create-run-connection" />
        <DialogBody>
          {failed && (
            <LoadFailed
              id="create-run-failed"
              retry={() => {
                title.current?.focus()
                void load()
              }}
            />
          )}
          {!snapshot ? (
            !failed && <Loading area="options" />
          ) : (
            <>
              <ImpactTable
                rows={cases.map((tc) => {
                  const excluded = onlyCategory && !inCategory.has(tc.tcId)
                  return {
                    id: tc.tcId,
                    name: `${tc.tcKey} ${tc.name}`,
                    excluded,
                    action: excluded ? '실행 제외 · 현재 분류 아님' : '첫 시도 #1',
                  }
                })}
              />
              <p role="status" className="text-sm">
                {skipped
                  ? [
                      `회차에 ${cases.length}개 추가`,
                      counts([['첫 시도', included.length]]),
                      counts([['실행 제외', skipped]]),
                    ]
                      .filter(Boolean)
                      .join(' · ')
                  : `TC ${cases.length}개를 추가하고 실행합니다.`}
              </p>
              {category && (
                <label className="flex items-center gap-2 text-sm">
                  <Switch checked={onlyCategory} onCheckedChange={setOnlyCategory} />
                  현재 분류만 실행
                </label>
              )}
              {changed && !failed && snapshot.seen && !block?.profile && (
                <p className="text-sm">프로필 · {snapshot.seen.line}</p>
              )}
              {changed && !failed && (
                <p role="alert" className="text-destructive text-sm">
                  그사이 프로필이나 모델이 바뀌어 아직 회차를 만들지 않았습니다.{' '}
                  {block || !snapshot.seen
                    ? '「취소」를 누르고 확인하세요.'
                    : '위 프로필로 실행하려면 「만들고 실행」을 다시 누르세요.'}
                </p>
              )}
              {block && (
                <p id="create-run-block" className="text-destructive text-sm">
                  <Reason text={block.text} link={block.link} />
                </p>
              )}
            </>
          )}
        </DialogBody>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={close}>
            취소
          </Button>
          <Button
            type="button"
            className={lockedButtonClass}
            aria-disabled={checking || disabled}
            aria-describedby={
              disconnected
                ? 'create-run-connection'
                : failed
                  ? 'create-run-failed'
                  : block
                    ? 'create-run-block'
                    : undefined
            }
            onClick={() => void submit()}
          >
            만들고 실행
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
