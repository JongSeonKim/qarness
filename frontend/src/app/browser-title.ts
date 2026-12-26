import { useLayoutEffect } from 'react'

export function useBrowserTitle() {
  useLayoutEffect(() => {
    const previous = document.title
    function update() {
      // 세션 만료 덮개는 편집 중이던 화면을 DOM에 남겨 둔다.
      const heading =
        document.querySelector('[data-relogin][open] h1') ??
        document.querySelector('h1:not([hidden], [hidden] *, [data-markdown-heading])') ??
        document.querySelector(':is([data-slot="empty-title"], [data-screen-message]):not([hidden], [hidden] *)')
      const headingText = (heading?.getAttribute('data-browser-title') ?? heading?.textContent)?.trim()
      const title = headingText?.length ? `${headingText} | qarness` : 'qarness'
      if (document.title !== title) document.title = title
    }

    const observer = new MutationObserver(update)
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['hidden', 'open', 'data-browser-title'],
    })
    update()
    return () => {
      observer.disconnect()
      document.title = previous
    }
  }, [])
}
