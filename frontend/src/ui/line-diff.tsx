import { cn } from 'cn'
import { diffArrays } from 'diff'

const MAX_EDIT_LENGTH = 2000

type LineKind = 'same' | 'removed' | 'added'

interface DiffRow {
  kind: LineKind
  text: string
}

function splitLines(value: string) {
  return value.split(/\r\n|\n|\r/)
}

function replacedRows(before: string[], after: string[]): DiffRow[] {
  return [
    ...before.map((text): DiffRow => ({ kind: 'removed', text })),
    ...after.map((text): DiffRow => ({ kind: 'added', text })),
  ]
}

function sameLines(before: string[], after: string[]) {
  return before.length === after.length && before.every((line, index) => line === after[index])
}

function diffRows(before: string, after: string): DiffRow[] {
  const beforeLines = splitLines(before)
  const afterLines = splitLines(after)
  if (before === after) return beforeLines.map((text): DiffRow => ({ kind: 'same', text }))
  if (before === '' || after === '') return replacedRows(beforeLines, afterLines)
  if (sameLines(beforeLines, afterLines)) return []
  const changes = diffArrays(beforeLines, afterLines, { maxEditLength: MAX_EDIT_LENGTH })
  if (!changes) return replacedRows(beforeLines, afterLines)
  const rows: DiffRow[] = []
  for (const change of changes) {
    const kind: LineKind = change.added ? 'added' : change.removed ? 'removed' : 'same'
    for (const text of change.value) rows.push({ kind, text })
  }
  return rows
}

function DiffLine({ kind, text }: DiffRow) {
  const changed = kind !== 'same'
  const display = changed && text === '' ? '(빈 줄)' : text
  return (
    <div
      className={cn(
        'flex min-h-5 min-w-0 items-start gap-1 px-1 text-sm leading-5',
        kind === 'removed' && 'bg-danger text-danger-foreground',
        kind === 'added' && 'bg-success text-success-foreground',
      )}
    >
      {changed && (
        <span aria-hidden="true" className="shrink-0 select-none">
          {kind === 'removed' ? '−' : '+'}
        </span>
      )}
      {kind === 'removed' ? (
        <del className="min-w-0 flex-1 [overflow-wrap:anywhere] whitespace-pre-wrap no-underline">{display}</del>
      ) : kind === 'added' ? (
        <ins className="min-w-0 flex-1 [overflow-wrap:anywhere] whitespace-pre-wrap no-underline">{display}</ins>
      ) : (
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere] whitespace-pre-wrap">{display}</span>
      )}
    </div>
  )
}

function DiffBox({ title, rows }: { title: string; rows: DiffRow[] }) {
  return (
    <section className="flex min-w-0 flex-col gap-2 rounded-[10px] border p-3">
      <h4 className="text-[13px] leading-5 font-semibold">{title}</h4>
      <div className="flex min-w-0 flex-col">
        {rows.map((row, index) => (
          <DiffLine key={index} kind={row.kind} text={row.text} />
        ))}
      </div>
    </section>
  )
}

export function LineDiff({ title, before, after }: { title: string; before: string; after: string }) {
  const beforeLines = splitLines(before)
  const afterLines = splitLines(after)
  if (before !== after && sameLines(beforeLines, afterLines)) {
    return (
      <div className="@container flex min-w-0 flex-col gap-2">
        <h3 className="text-sm leading-5 font-semibold">{title}</h3>
        <p className="text-sm leading-5">줄바꿈 방식만 다릅니다.</p>
      </div>
    )
  }
  const rows = diffRows(before, after)
  const beforeRows = rows.filter((row) => row.kind !== 'added')
  const afterRows = rows.filter((row) => row.kind !== 'removed')
  return (
    <div className="@container flex min-w-0 flex-col gap-2">
      <h3 className="text-sm leading-5 font-semibold">{title}</h3>
      <div className="grid min-w-0 grid-cols-1 gap-3 min-[641px]:@min-[560px]:grid-cols-2">
        <DiffBox title="변경 전" rows={beforeRows} />
        <DiffBox title="변경 후" rows={afterRows} />
      </div>
    </div>
  )
}
