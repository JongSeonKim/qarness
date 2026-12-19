import { useId } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'

function withoutNode<T extends { node?: unknown }>(props: T): Omit<T, 'node'> {
  const rest = { ...props }
  delete rest.node
  return rest
}

const components: Components = {
  table: (props) => (
    <div className="max-w-full min-w-0 overflow-x-auto [contain:inline-size]">
      <table {...withoutNode(props)} className="w-full table-auto border-collapse" />
    </div>
  ),
  th: (props) => (
    <th
      {...withoutNode(props)}
      className="min-w-[80px] text-left align-top [overflow-wrap:anywhere] whitespace-normal"
    />
  ),
  td: (props) => (
    <td {...withoutNode(props)} className="min-w-[80px] align-top [overflow-wrap:anywhere] whitespace-normal" />
  ),
}

export function AgentMarkdown({ children }: { children: string }) {
  const id = useId()
  const clobberPrefix = `user-content-${id.replace(/[^a-zA-Z0-9_-]/g, '')}-`
  return (
    <Markdown
      skipHtml
      disallowedElements={['img']}
      remarkPlugins={[[remarkGfm, { singleTilde: false }]]}
      remarkRehypeOptions={{ clobberPrefix }}
      components={components}
    >
      {children}
    </Markdown>
  )
}
