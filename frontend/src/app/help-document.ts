export interface HelpSymptom {
  anchor: string
  title: string
  category: string
  search: string
  detail: Node[]
}

interface CommandExample {
  name: string
  command: string
}

export type HelpTopic =
  | { kind: 'troubleshooting'; id: string; title: string; symptoms: HelpSymptom[] }
  | { kind: 'install'; id: string; title: string; body: Node[]; anchors: { id: string; title: string }[] }
  | {
      kind: 'commands'
      id: string
      title: string
      examples: CommandExample[]
      intro: string
      command: string
      guidance: Node[]
    }

export interface HelpDocument {
  title: string
  topics: HelpTopic[]
}

export function readStandaloneHelp() {
  const fallback = document.getElementById('help-fallback')
  const node = fallback?.querySelector('#public-help')
  return node ? node.outerHTML : null
}

function elementChildren(element: Element) {
  return Array.from(element.children)
}

function meaningfulNodes(parent: Element) {
  return Array.from(parent.childNodes).filter(
    (node) =>
      node.nodeType === Node.ELEMENT_NODE || (node.nodeType === Node.TEXT_NODE && Boolean(node.textContent?.trim())),
  )
}

export function parseHelpHtml(html: string): HelpDocument | null {
  const parsed = new DOMParser().parseFromString(html, 'text/html')
  const root = parsed.getElementById('public-help')
  if (!root) return null
  const children = elementChildren(root)
  const heading = children.find((child) => child.tagName === 'H1')
  const title = heading?.textContent?.trim() ?? ''
  const sections = children.filter((child) => child.tagName === 'SECTION' && child.hasAttribute('data-help-topic'))
  if (sections.length === 0) return null

  const topics: HelpTopic[] = []
  for (const section of sections) {
    const id = section.id
    const topicHeading = elementChildren(section).find((child) => child.tagName === 'H2')
    const topicTitle = topicHeading?.textContent?.trim() ?? ''
    if (!id || !topicTitle) continue

    if (section.hasAttribute('data-command-topic')) {
      const examples = Array.from(section.querySelectorAll('[data-command-example]')).flatMap((example) => {
        const name = example.querySelector('[data-command-name]')?.textContent?.trim() ?? ''
        const command = example.querySelector('code')?.textContent?.trim() ?? ''
        return name && command ? [{ name, command }] : []
      })
      const intro = section.querySelector('[data-command-intro]')?.textContent?.trim() ?? ''
      const command = section.querySelector('[data-help-command] code')?.textContent?.trim() ?? ''
      const guidanceHost = section.querySelector('[data-command-guidance]')
      const guidance = guidanceHost ? meaningfulNodes(guidanceHost) : []
      topics.push({ kind: 'commands', id, title: topicTitle, examples, intro, command, guidance })
      continue
    }

    const symptomElements = Array.from(section.querySelectorAll('article[data-symptom]'))
    if (symptomElements.length > 0) {
      const symptoms = symptomElements.flatMap((element) => {
        const anchor = element.id
        const symptomTitle = element.querySelector('h3')?.textContent?.trim() ?? ''
        const category = element.getAttribute('data-category') ?? ''
        const dl = element.querySelector('dl')
        if (!anchor || !symptomTitle) return []
        const search = [symptomTitle, element.textContent ?? '', element.getAttribute('data-search') ?? '', anchor]
          .join(' ')
          .toLowerCase()
        return [
          {
            anchor,
            title: symptomTitle,
            category,
            search,
            detail: dl ? [dl] : [],
          },
        ]
      })
      topics.push({ kind: 'troubleshooting', id, title: topicTitle, symptoms })
      continue
    }

    const body = meaningfulNodes(section).filter((node) => node !== topicHeading)
    const anchors = body.flatMap((node) => {
      if (!(node instanceof Element) || node.tagName !== 'H3' || !node.id) return []
      node.setAttribute('tabindex', '-1')
      node.setAttribute('data-help-focus', `anchor:${node.id}`)
      return [{ id: node.id, title: node.textContent?.trim() ?? '' }]
    })
    topics.push({ kind: 'install', id, title: topicTitle, body, anchors })
  }
  return topics.length > 0 ? { title, topics } : null
}
