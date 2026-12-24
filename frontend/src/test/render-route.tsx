import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'

import { makeRouter } from '@/app/router'

/** 앱과 같이 StrictMode에서 `path`의 화면을 연다. 재시도 설정이 다른 시험은 `client`를 넘긴다. */
export function renderRoute(path: string, client = new QueryClient()) {
  const router = makeRouter(createMemoryHistory({ initialEntries: [path] }))
  const input = userEvent.setup()
  const view = render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
  return { client, input, router, view }
}
