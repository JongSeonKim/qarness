import { useQuery } from '@tanstack/react-query'
import { Navigate, Outlet, useLocation } from '@tanstack/react-router'

import { currentUserQuery, readinessQuery } from '@/api/queries'
import { LoadError, Loading } from '@/ui/Feedback'

export function Entry() {
  const readiness = useQuery(readinessQuery)
  const session = useQuery({ ...currentUserQuery, enabled: readiness.data === 'ready' })
  const { pathname } = useLocation()
  const checkingSession = readiness.data === 'ready' && pathname !== '/setup'
  const failed = readiness.isError ? readiness : checkingSession && session.isError ? session : undefined

  if (failed) {
    return (
      <main className="grid min-h-dvh place-items-center p-6">
        <LoadError retry={() => void failed.refetch()} />
      </main>
    )
  }
  if (readiness.isPending || (checkingSession && session.isPending)) {
    return (
      <main className="grid min-h-dvh place-items-center p-6">
        <Loading />
      </main>
    )
  }
  if (readiness.data === 'setup_required' && pathname !== '/setup') return <Navigate to="/setup" replace />
  if (readiness.data === 'ready' && pathname === '/setup') return <Navigate to="/login" replace />
  if (checkingSession && !session.data && pathname !== '/login') return <Navigate to="/login" replace />
  if (checkingSession && session.data && pathname === '/login') return <Navigate to="/" replace />
  return <Outlet />
}
