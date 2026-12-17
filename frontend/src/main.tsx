import './style.css'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { mayRestoreSession } from '@/api/accounts'
import { showHelpReason } from '@/app/help-location'
import { makeRouter } from '@/app/router'

const publicHelp = document.getElementById('public-help')

if (publicHelp) {
  const reveal = () => requestAnimationFrame(showHelpReason)
  if (document.readyState === 'complete') reveal()
  else window.addEventListener('load', reveal, { once: true })
}

if (!publicHelp || mayRestoreSession()) {
  const client = new QueryClient()
  const router = makeRouter()
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </StrictMode>,
  )
}
