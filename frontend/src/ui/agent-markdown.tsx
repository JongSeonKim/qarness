import Markdown from 'react-markdown'

export function AgentMarkdown({ children }: { children: string }) {
  return (
    <Markdown skipHtml disallowedElements={['img']}>
      {children}
    </Markdown>
  )
}
