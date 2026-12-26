import { createRouter, type RouterHistory } from '@tanstack/react-router'

import { routeTree } from '@/routeTree.gen'
import { mainScrollSelector } from '@/ui/main-scroll'

export function makeRouter(history?: RouterHistory) {
  return createRouter({
    routeTree,
    history,
    notFoundMode: 'root',
    scrollRestoration: true,
    scrollToTopSelectors: [mainScrollSelector],
  })
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof makeRouter>
  }
}
