import { createRootRoute, createRoute, createRouter, type RouterHistory } from '@tanstack/react-router'

import { LoginPage } from '@/features/auth/LoginPage'
import { SetupPage } from '@/features/auth/SetupPage'

import { Entry } from './Entry'
import { Shell } from './Shell'

const root = createRootRoute({
  component: Entry,
  notFoundComponent: () => <main className="p-6">페이지를 찾을 수 없습니다.</main>,
})

const setup = createRoute({ getParentRoute: () => root, path: '/setup', component: SetupPage })
const login = createRoute({ getParentRoute: () => root, path: '/login', component: LoginPage })
const shell = createRoute({ getParentRoute: () => root, id: 'shell', component: Shell })

// 화면별 기능은 이어지는 PR에서 붙인다.
const home = createRoute({ getParentRoute: () => shell, path: '/' })
const tc = createRoute({
  getParentRoute: () => shell,
  path: '/tc',
  component: () => <p className="text-muted">TC 목록은 준비 중입니다.</p>,
})
const tools = createRoute({
  getParentRoute: () => shell,
  path: '/tools',
  component: () => <p className="text-muted">Tool 목록은 준비 중입니다.</p>,
})

const routeTree = root.addChildren([setup, login, shell.addChildren([home, tc, tools])])

export function makeRouter(history?: RouterHistory) {
  return createRouter({ routeTree, history })
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof makeRouter>
  }
}
