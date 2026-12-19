import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'

import { caseDetail, catalogError, toolDetail } from '@/api/catalog'
import type { CaseDetail, ToolDetail } from '@/api/schema.gen'
import { AgentMarkdown } from '@/ui/agent-markdown'

export function RevisionDetail({
  userId,
  projectId,
  item,
  revision,
  kind,
}: {
  userId: string
  projectId: string
  item: string
  revision: number
  kind: 'tc' | 'tool'
}) {
  const detail = useQuery<CaseDetail | ToolDetail>({
    queryKey: ['catalog-revision', userId, projectId, kind, item, revision],
    queryFn: ({ signal }) =>
      kind === 'tc' ? caseDetail(projectId, item, signal, revision) : toolDetail(projectId, item, signal, revision),
  })
  const definition = detail.data

  return (
    <section className="stack">
      <Link to={kind === 'tc' ? '/tcs' : '/tools'}>목록으로</Link>
      {detail.isPending && <p role="status">리비전을 불러오는 중</p>}
      {detail.isError && <p role="alert">{catalogError(detail.error)}</p>}
      {definition && (
        <>
          <h1>{definition.name}</h1>
          <Link to="/proposals" search={{ project: projectId, targetId: item }}>
            이 항목 제안
          </Link>
          <p>
            {definition.key} · 리비전 {definition.revision}
          </p>
          {'steps' in definition ? (
            <>
              <AgentMarkdown>{definition.outlineMarkdown}</AgentMarkdown>
              <ol className="stack">
                {definition.steps.map((step) => (
                  <li key={step.stepNo}>
                    <h2>{step.title}</h2>
                    <AgentMarkdown>{step.bodyMarkdown}</AgentMarkdown>
                  </li>
                ))}
              </ol>
            </>
          ) : (
            <>
              <p>{definition.purpose}</p>
              <AgentMarkdown>{definition.bodyMarkdown}</AgentMarkdown>
            </>
          )}
        </>
      )}
    </section>
  )
}
