import type { ReactNode } from 'react'

import type { CaseDetail, StepView, ToolDetail, ToolListItem } from '@/api/schema.gen'
import { categoryLabel, sortCategories } from '@/domain/category'
import { LineDiff } from '@/ui/line-diff'

function booleanLines(before: boolean, after: boolean, yes: string, no: string) {
  return { before: before ? yes : no, after: after ? yes : no }
}

function toolReferenceIds(ids: string[]) {
  return [...new Set(ids)].sort()
}

function toolReferenceText(ids: string[], names: ReadonlyMap<string, string>) {
  return ids.map((id) => names.get(id) ?? id).join('\n')
}

type Category = CaseDetail['categories'][number]

/** 분류는 ID로 비교한다. 순서는 변경이 아니고, 같은 ID의 다른 이름은 이름 변경이다. */
function categoryChanges(before: Category[], after: Category[]) {
  const old = new Map(before.map((item) => [item.id, item.name]))
  const next = new Set(after.map((item) => item.id))
  return {
    removed: sortCategories(before).filter((item) => !next.has(item.id)),
    renamed: sortCategories(after).flatMap((item) => {
      const name = old.get(item.id)
      return name === undefined || name === item.name ? [] : [{ id: item.id, before: name, after: item.name }]
    }),
    added: sortCategories(after).filter((item) => !old.has(item.id)),
  }
}

function CategoryChangeList({
  changes,
  deletedIds,
}: {
  changes: ReturnType<typeof categoryChanges>
  deletedIds: ReadonlySet<string> | undefined
}) {
  const label = (item: Category) => categoryLabel(item.name) + (deletedIds?.has(item.id) ? ' (삭제됨)' : '')
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <h3 className="text-sm leading-5 font-semibold">분류 변경</h3>
      <ul
        aria-label="분류 변경"
        className="flex min-w-0 flex-col gap-2 rounded-[10px] border p-4 text-sm leading-5 [overflow-wrap:anywhere]"
      >
        {changes.removed.map((item) => (
          <li key={item.id}>− {label(item)}</li>
        ))}
        {changes.renamed.map((item) => (
          <li key={item.id}>
            {categoryLabel(item.before)} → {categoryLabel(item.after)} · 이름 변경
          </li>
        ))}
        {changes.added.map((item) => (
          <li key={item.id}>+ {label(item)}</li>
        ))}
      </ul>
    </div>
  )
}

function categoryDiffs(changes: ReturnType<typeof categoryChanges>) {
  return [
    ...changes.removed.map((item) => (
      <LineDiff key={item.id} title="분류 제거" before={categoryLabel(item.name)} after="" />
    )),
    ...changes.renamed.map((item) => (
      <LineDiff
        key={item.id}
        title="분류 이름 변경"
        before={categoryLabel(item.before)}
        after={categoryLabel(item.after)}
      />
    )),
    ...changes.added.map((item) => (
      <LineDiff key={item.id} title="분류 추가" before="" after={categoryLabel(item.name)} />
    )),
  ]
}

function stepText(step: StepView, index: number) {
  return `S${index + 1} ${step.title}\n${step.bodyMarkdown}`
}

interface StepDiff {
  key: string
  title: string
  before: string
  after: string
}

function stepDiffs(before: StepView[], after: StepView[]) {
  const beforeByNo = new Map(before.map((step, index) => [step.stepNo, { step, index }]))
  const afterByNo = new Map(after.map((step, index) => [step.stepNo, { step, index }]))
  const diffs: StepDiff[] = []
  for (const [index, step] of after.entries()) {
    const old = beforeByNo.get(step.stepNo)
    if (!old) {
      diffs.push({
        key: `step-added-${step.stepNo}`,
        title: '추가된 단계',
        before: '',
        after: stepText(step, index),
      })
    } else if (old.step.title !== step.title || old.step.bodyMarkdown !== step.bodyMarkdown) {
      diffs.push({
        key: `step-changed-${step.stepNo}`,
        title: '단계',
        before: stepText(old.step, old.index),
        after: stepText(step, index),
      })
    }
  }
  for (const [index, step] of before.entries()) {
    if (afterByNo.has(step.stepNo)) continue
    diffs.push({
      key: `step-removed-${step.stepNo}`,
      title: '삭제된 단계',
      before: stepText(step, index),
      after: '',
    })
  }
  const beforeCommon = before.map((step, index) => ({ step, index })).filter(({ step }) => afterByNo.has(step.stepNo))
  const afterCommon = after.map((step, index) => ({ step, index })).filter(({ step }) => beforeByNo.has(step.stepNo))
  if (beforeCommon.some((entry, index) => entry.step.stepNo !== afterCommon[index]?.step.stepNo)) {
    const beforeIndex = new Map(beforeCommon.map((entry) => [entry.step.stepNo, entry.index]))
    diffs.push({
      key: 'step-order',
      title: '단계 순서',
      before: beforeCommon.map(({ step, index }) => `S${index + 1} ${step.title}`).join('\n'),
      after: afterCommon
        .map(({ step, index }) => {
          const previousIndex = beforeIndex.get(step.stepNo) ?? index
          const moved = previousIndex === index ? '' : ` (변경 전 S${previousIndex + 1})`
          return `S${index + 1} ${step.title}${moved}`
        })
        .join('\n'),
    })
  }
  return diffs
}

function EmptyDiff() {
  return <p className="text-muted-foreground text-sm leading-5">변경 없음</p>
}

interface CaseDiffOptions {
  tools?: ToolListItem[]
  /** 제안 화면처럼 분류의 추가·제거·개명을 한 목록으로 모아 보인다. */
  groupCategories?: boolean
  deletedCategoryIds?: ReadonlySet<string>
}

function CaseDiff({
  before,
  after,
  tools,
  groupCategories,
  deletedCategoryIds,
}: { before: CaseDetail; after: CaseDetail } & CaseDiffOptions) {
  const fields: ReactNode[] = []
  if (before.name !== after.name) {
    fields.push(<LineDiff key="name" title="이름" before={before.name} after={after.name} />)
  }
  const changes = categoryChanges(before.categories, after.categories)
  if (changes.removed.length + changes.renamed.length + changes.added.length > 0) {
    if (groupCategories) {
      fields.unshift(<CategoryChangeList key="categories" changes={changes} deletedIds={deletedCategoryIds} />)
    } else fields.push(...categoryDiffs(changes))
  }
  if (before.exclusiveRun !== after.exclusiveRun) {
    const values = booleanLines(before.exclusiveRun, after.exclusiveRun, '예', '아니요')
    fields.push(<LineDiff key="exclusive" title="단독 실행" before={values.before} after={values.after} />)
  }
  const beforeTools = toolReferenceIds(before.toolIds)
  const afterTools = toolReferenceIds(after.toolIds)
  if (beforeTools.length !== afterTools.length || beforeTools.some((id, index) => id !== afterTools[index])) {
    const names = new Map((tools ?? []).map((tool) => [tool.id, tool.name]))
    fields.push(
      <LineDiff
        key="tools"
        title="참조 Tool"
        before={toolReferenceText(beforeTools, names)}
        after={toolReferenceText(afterTools, names)}
      />,
    )
  }
  if (before.outlineMarkdown !== after.outlineMarkdown) {
    fields.push(<LineDiff key="outline" title="개요" before={before.outlineMarkdown} after={after.outlineMarkdown} />)
  }
  for (const diff of stepDiffs(before.steps, after.steps)) {
    fields.push(<LineDiff key={diff.key} title={diff.title} before={diff.before} after={diff.after} />)
  }
  if (fields.length === 0) return <EmptyDiff />
  return <div className="flex min-w-0 flex-col gap-4">{fields}</div>
}

function ToolDiff({ before, after }: { before: ToolDetail; after: ToolDetail }) {
  const fields: ReactNode[] = []
  if (before.name !== after.name) {
    fields.push(<LineDiff key="name" title="이름" before={before.name} after={after.name} />)
  }
  if (before.purpose !== after.purpose) {
    fields.push(<LineDiff key="purpose" title="용도" before={before.purpose} after={after.purpose} />)
  }
  if (before.requiresBrowserSession !== after.requiresBrowserSession) {
    const values = booleanLines(before.requiresBrowserSession, after.requiresBrowserSession, '필요', '불필요')
    fields.push(<LineDiff key="browser" title="실행에 필요한 브라우저" before={values.before} after={values.after} />)
  }
  if (before.bodyMarkdown !== after.bodyMarkdown) {
    fields.push(<LineDiff key="body" title="사용법" before={before.bodyMarkdown} after={after.bodyMarkdown} />)
  }
  if (fields.length === 0) return <EmptyDiff />
  return <div className="flex min-w-0 flex-col gap-4">{fields}</div>
}

export function DefinitionDiff(
  props:
    | ({ kind: 'tc'; before: CaseDetail; after: CaseDetail } & CaseDiffOptions)
    | { kind: 'tool'; before: ToolDetail; after: ToolDetail },
) {
  return props.kind === 'tc' ? <CaseDiff {...props} /> : <ToolDiff before={props.before} after={props.after} />
}
