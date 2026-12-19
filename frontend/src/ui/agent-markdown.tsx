import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

export function AgentMarkdown({ children }: { children: string }) {
  return (
    <Markdown skipHtml disallowedElements={['img']} remarkPlugins={[remarkGfm]}>
      {children}
    </Markdown>
  )
}
