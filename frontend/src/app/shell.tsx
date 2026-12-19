import { Link, Outlet, useRouterState } from '@tanstack/react-router'
import { cn } from 'cn'
import {
  CircleHelp,
  CircleUser,
  ClipboardList,
  FileText,
  Folder,
  House,
  Inbox,
  Lightbulb,
  ListChecks,
  type LucideIcon,
  Monitor,
  Plug,
  Server,
  Shield,
  SlidersHorizontal,
  User,
  Users,
  Wrench,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { logout, tabUser } from '@/api/accounts'
import type { CurrentUser } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/ui/dropdown-menu'
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuLabel,
  SidebarProvider,
  SidebarTrigger,
} from '@/ui/sidebar'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/ui/tooltip'

type MenuPath =
  | '/'
  | '/inbox'
  | '/rounds'
  | '/proposals'
  | '/tcs'
  | '/tools'
  | '/environment'
  | '/environment/providers'
  | '/environment/profiles'
  | '/account'
  | '/admin/projects'
  | '/admin/users'
  | '/admin/permissions'
  | '/admin/audit'
  | '/admin/system'

interface MenuItem {
  label: string
  to: MenuPath
  icon: LucideIcon
  search?: { project: undefined }
}

interface MenuGroup {
  label: string
  items: MenuItem[]
}

const groups: MenuGroup[] = [
  {
    label: '작업',
    items: [
      { label: '홈', to: '/', icon: House },
      { label: '받은 일', to: '/inbox', icon: Inbox },
      { label: '회차', to: '/rounds', icon: ListChecks },
      { label: '제안', to: '/proposals', icon: Lightbulb },
    ],
  },
  {
    label: '테스트 자산',
    items: [
      { label: 'TC', to: '/tcs', icon: FileText, search: { project: undefined } },
      { label: 'Tool', to: '/tools', icon: Wrench, search: { project: undefined } },
    ],
  },
  {
    label: '내 환경',
    items: [
      { label: '실행 환경', to: '/environment', icon: Monitor },
      { label: '프로바이더', to: '/environment/providers', icon: Plug },
      { label: 'Agent 프로필', to: '/environment/profiles', icon: SlidersHorizontal },
      { label: '계정 설정', to: '/account', icon: CircleUser },
    ],
  },
]

const adminGroup: MenuGroup = {
  label: '관리자',
  items: [
    { label: '프로젝트', to: '/admin/projects', icon: Folder },
    { label: '사용자', to: '/admin/users', icon: Users },
    { label: '권한', to: '/admin/permissions', icon: Shield },
    { label: '감사 기록', to: '/admin/audit', icon: ClipboardList },
    { label: '시스템 정보', to: '/admin/system', icon: Server },
  ],
}

function normalizePath(pathname: string) {
  return pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
}

function isCurrent(pathname: string, to: MenuItem['to']) {
  const path = normalizePath(pathname)
  if (to === '/') return path === '/'
  if (to === '/environment') return path === '/environment'
  return path === to || path.startsWith(`${to}/`)
}

function MenuLink({ item, current }: { item: MenuItem; current: boolean }) {
  const Icon = item.icon
  const content = (
    <>
      <Icon aria-hidden="true" className="size-4 shrink-0" />
      <SidebarMenuLabel>{item.label}</SidebarMenuLabel>
    </>
  )
  return (
    <SidebarMenuButton asChild active={current} tooltip={item.label}>
      {item.search ? (
        <Link to={item.to} search={item.search} activeOptions={{ exact: true }}>
          {content}
        </Link>
      ) : (
        <Link to={item.to} activeOptions={{ exact: true }}>
          {content}
        </Link>
      )}
    </SidebarMenuButton>
  )
}

export function Shell({ user, refresh }: { user: CurrentUser; refresh: () => Promise<void> }) {
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  const searchStr = useRouterState({ select: (state) => state.location.searchStr })
  const hash = useRouterState({ select: (state) => state.location.hash })
  const main = useRef<HTMLElement>(null)
  const [logoutError, setLogoutError] = useState(false)

  const help = normalizePath(pathname) === '/settings/help'
  const menuGroups = user.isAdmin ? [...groups, adminGroup] : groups
  const active = menuGroups.flatMap((group) => group.items).find((item) => isCurrent(pathname, item.to))
  const locationLabel = active?.label ?? (help ? '도움말' : '')

  useEffect(() => {
    if (help && hash) return
    if (main.current) main.current.scrollTop = 0
  }, [help, hash, pathname, searchStr])

  async function endSession() {
    try {
      await logout()
      setLogoutError(false)
      await refresh()
    } catch {
      setLogoutError(true)
    }
  }

  return (
    <SidebarProvider>
      <TooltipProvider>
        <div className="bg-sidebar flex h-dvh w-full overflow-hidden">
          <Sidebar activePath={pathname}>
            <div aria-hidden="true" className="h-8 shrink-0" />
            <SidebarContent>
              {menuGroups.map((group, index) => (
                <SidebarGroup
                  key={group.label}
                  label={group.label}
                  separated={index > 0}
                  className={group.label === '관리자' ? 'mt-auto' : undefined}
                >
                  {group.items.map((item) => (
                    <SidebarMenuItem key={item.to}>
                      <MenuLink item={item} current={isCurrent(pathname, item.to)} />
                    </SidebarMenuItem>
                  ))}
                </SidebarGroup>
              ))}
            </SidebarContent>
          </Sidebar>
          <div className="flex min-h-0 min-w-0 flex-1 flex-col py-2 pr-2">
            <div className="bg-background flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-[14px] shadow-sm">
              <header className="bg-background flex h-12 shrink-0 items-center justify-between border-b px-4">
                <div className="flex items-center gap-2">
                  <SidebarTrigger />
                  <span className="flex h-8 items-center px-2 text-sm leading-5 font-medium">{locationLabel}</span>
                </div>
                <div className="flex items-center gap-2">
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        asChild
                        variant="ghost"
                        size="icon-sm"
                        className={cn(
                          'text-foreground hover:bg-muted no-underline hover:no-underline',
                          help ? 'bg-muted' : undefined,
                        )}
                      >
                        <Link to="/settings/help" aria-label="도움말" aria-current={help ? 'page' : undefined}>
                          <CircleHelp aria-hidden="true" />
                        </Link>
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom" align="center">
                      도움말
                    </TooltipContent>
                  </Tooltip>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="icon-sm" aria-label="계정 메뉴">
                        <User aria-hidden="true" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent
                      align="end"
                      sideOffset={14}
                      className="border-border flex w-60 flex-col gap-1 rounded-[10px] border p-1 ring-0"
                    >
                      <div
                        className="text-muted-foreground truncate px-2.5 py-1.5 text-xs leading-4"
                        title={user.email}
                      >
                        {user.email}
                      </div>
                      <DropdownMenuItem
                        asChild
                        className="text-foreground h-8 px-2.5 py-0 text-sm leading-5 font-medium no-underline hover:no-underline"
                      >
                        <Link to="/account">계정 설정</Link>
                      </DropdownMenuItem>
                      {tabUser() === user.id ? (
                        <DropdownMenuItem
                          className="h-8 px-2.5 py-0 text-sm leading-5 font-medium"
                          onSelect={() => void endSession()}
                        >
                          로그아웃
                        </DropdownMenuItem>
                      ) : (
                        <DropdownMenuItem
                          asChild
                          className="text-foreground h-8 px-2.5 py-0 text-sm leading-5 font-medium no-underline hover:no-underline"
                        >
                          <Link to="/login">다시 로그인</Link>
                        </DropdownMenuItem>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              </header>
              {logoutError && (
                <p role="alert" className="shrink-0 px-4 py-2 text-sm">
                  로그아웃하지 못했습니다. 다시 시도하세요.
                </p>
              )}
              <main ref={main} className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto px-6 py-6">
                <Outlet />
              </main>
            </div>
          </div>
        </div>
      </TooltipProvider>
    </SidebarProvider>
  )
}
