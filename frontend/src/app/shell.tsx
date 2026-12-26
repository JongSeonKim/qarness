import { Link, Outlet, useLocation, useRouter } from '@tanstack/react-router'
import { cn } from 'cn'
import {
  Check,
  ChevronDown,
  ChevronsUpDown,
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
import { useRef, useState } from 'react'

import type { CurrentUser, ProjectView } from '@/api/schema.gen'
import { EnvironmentChip } from '@/app/environment-chip'
import { InboxBadge } from '@/app/inbox-badge'
import { ProjectProvider } from '@/app/project'
import { useProject } from '@/app/project-context'
import { useSession } from '@/app/session'
import { ConnectionNotice } from '@/domain/connection-notice'
import { EnvironmentProvider } from '@/domain/environment-provider'
import { LiveProvider } from '@/domain/live-provider'
import { noProject } from '@/domain/project-messages'
import { PcArrivalNotice } from '@/features/daemon/pc-arrival'
import { Button } from '@/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/ui/dropdown-menu'
import { mainScrollId } from '@/ui/main-scroll'
import { returnFocus } from '@/ui/return-focus'
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuLabel,
  SidebarProvider,
  SidebarTooltip,
  SidebarTopSlot,
  SidebarTrigger,
} from '@/ui/sidebar'
import { Toaster } from '@/ui/sonner'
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
      { label: 'TC', to: '/tcs', icon: FileText },
      { label: 'Tool', to: '/tools', icon: Wrench },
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

const menuBoxClass =
  'border-border bg-popover flex max-h-[440px] w-[288px] max-w-[calc(100vw-16px)] flex-col gap-1 overflow-x-hidden overflow-y-auto rounded-[10px] border p-[9px]'
const menuRowClass =
  'text-foreground relative flex h-8 w-full shrink-0 cursor-default items-center gap-1.5 rounded-md px-2 py-0 text-sm leading-5 font-normal no-underline select-none hover:no-underline'
const menuTitleClass = 'text-muted-foreground h-4 shrink-0 text-xs leading-4 font-medium'

function normalizePath(pathname: string) {
  return pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
}

function isCurrent(pathname: string, to: MenuItem['to']) {
  const path = normalizePath(pathname).toLowerCase()
  if (to === '/') return path === '/'
  if (to === '/environment') return path === '/environment'
  return path === to || path.startsWith(`${to}/`)
}

function MenuLink({ item, current }: { item: MenuItem; current: boolean }) {
  const router = useRouter()
  const Icon = item.icon
  async function navigateFromSheet() {
    const previous = router.state.location.pathname
    const focused = document.activeElement
    await router.navigate({ to: item.to })
    if (
      router.state.location.pathname !== previous &&
      (document.activeElement === focused || document.activeElement === document.body)
    ) {
      returnFocus(null)
    }
  }
  const content = (
    <>
      <Icon aria-hidden="true" className="size-4 shrink-0" />
      <SidebarMenuLabel>{item.label}</SidebarMenuLabel>
    </>
  )
  return (
    <SidebarMenuButton asChild active={current} tooltip={item.label} onMobileSelect={() => void navigateFromSheet()}>
      <Link to={item.to} activeOptions={{ exact: true }}>
        {content}
      </Link>
    </SidebarMenuButton>
  )
}

function ProjectMenuItem({
  project,
  current,
  onSelect,
}: {
  project: ProjectView
  current: boolean
  onSelect: (project: ProjectView) => void
}) {
  return (
    <DropdownMenuRadioItem
      value={project.id}
      className={cn(
        menuRowClass,
        current && 'bg-muted focus:bg-sidebar-accent data-[highlighted]:bg-sidebar-accent font-semibold',
      )}
      onSelect={() => onSelect(project)}
    >
      <span className="min-w-0 flex-1 truncate">{project.name}</span>
      {current && <Check aria-hidden="true" className="size-4 shrink-0" />}
    </DropdownMenuRadioItem>
  )
}

function ProjectSwitcher({
  user,
  compact,
  sheet,
  closeMobile,
}: {
  user: CurrentUser
  compact: boolean
  sheet: boolean
  closeMobile: (afterClose?: () => void) => void
}) {
  const {
    project,
    projects,
    projectsLoading,
    projectsError,
    projectsFetching,
    missingProject,
    refetchProjects,
    selectProject,
  } = useProject()

  const label = projectsLoading ? '프로젝트 불러오는 중' : project ? `${project.name} · 프로젝트 선택` : '프로젝트 선택'
  const visibleText = projectsLoading ? '프로젝트 불러오는 중' : project ? project.name : '프로젝트 선택'

  const triggerRef = useRef<HTMLButtonElement>(null)
  const chosenProject = useRef<ProjectView | null>(null)

  const trigger = (
    <DropdownMenuTrigger asChild>
      <button
        ref={triggerRef}
        type="button"
        disabled={projectsLoading}
        aria-label={label}
        title={!compact && project ? project.name : undefined}
        className={cn(
          'border-border bg-background text-foreground focus-visible:ring-ring flex h-8 shrink-0 items-center rounded-md border text-sm leading-5 font-normal outline-none focus-visible:ring-2',
          compact ? 'w-8 justify-center px-0' : 'w-full gap-2 px-[7px] text-left',
        )}
      >
        <ChevronsUpDown aria-hidden="true" className="size-4 shrink-0" />
        {compact ? (
          <span className="sr-only">{visibleText}</span>
        ) : (
          <span className="min-w-0 flex-1 truncate">{visibleText}</span>
        )}
      </button>
    </DropdownMenuTrigger>
  )

  return (
    <DropdownMenu>
      {compact && project ? (
        <SidebarTooltip trigger={trigger}>
          <TooltipContent
            side="right"
            align="center"
            className="max-w-[min(20rem,calc(100vw-58px))] break-words whitespace-normal"
            data-project-tooltip=""
          >
            <span className="min-w-0 break-words">{project.name}</span>
          </TooltipContent>
        </SidebarTooltip>
      ) : (
        trigger
      )}
      <DropdownMenuContent
        align="start"
        side="bottom"
        sideOffset={4}
        collisionPadding={8}
        className={menuBoxClass}
        onCloseAutoFocus={(event) => {
          const next = chosenProject.current
          if (!next) return
          chosenProject.current = null
          event.preventDefault()
          if (sheet) closeMobile(() => selectProject(next))
          else {
            triggerRef.current?.focus({ preventScroll: true })
            selectProject(next)
          }
        }}
      >
        <div className={menuTitleClass}>프로젝트</div>
        {projects ? (
          projects.length === 0 ? (
            <p className="text-muted-foreground px-2 py-1 text-sm leading-5">{noProject(user.isAdmin)}</p>
          ) : (
            <DropdownMenuRadioGroup value={project?.id ?? ''} className="flex flex-col gap-1">
              {projects.map((item) => (
                <ProjectMenuItem
                  key={item.id}
                  project={item}
                  current={!missingProject && project?.id === item.id}
                  onSelect={(next) => {
                    chosenProject.current = next
                  }}
                />
              ))}
            </DropdownMenuRadioGroup>
          )
        ) : projectsError ? (
          <>
            <p className="text-muted-foreground px-2 py-1 text-sm leading-5">프로젝트 목록을 불러오지 못했습니다.</p>
            <DropdownMenuItem
              className={menuRowClass}
              disabled={projectsFetching}
              onSelect={(event) => {
                event.preventDefault()
                refetchProjects()
              }}
            >
              다시 시도
            </DropdownMenuItem>
          </>
        ) : null}
        {user.isAdmin && (
          <DropdownMenuItem
            asChild
            className={menuRowClass}
            onSelect={() => {
              if (sheet) closeMobile()
            }}
          >
            <Link to="/admin/projects">프로젝트 관리</Link>
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function LocationSwitcher({ pathname, label, items }: { pathname: string; label: string; items: MenuItem[] }) {
  // 회차 상세에서는 경로에 회차 번호를 더하고, 「회차」가 보던 검색과 그 행으로 돌아간다.
  const location = useLocation()
  const roundNo = /^\/rounds\/(\d+)(\/|$)/i.exec(pathname)?.[1]
  const { project, q, filter } = location.search as { project?: string; q?: string; filter?: string }
  // 목록의 행에 둘 초점을 메뉴가 닫히며 가져가지 않게 한다.
  const returning = useRef(false)
  const accessibleName = label ? `현재 위치 ${label} · 화면 전환` : '화면 전환'
  return (
    <nav aria-label="현재 위치" className="flex items-center gap-2">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={accessibleName}
            className="text-foreground hover:bg-muted focus-visible:ring-ring flex h-8 items-center gap-1 rounded-md px-2 text-sm leading-5 font-medium outline-none focus-visible:ring-2"
          >
            <span>{label}</span>
            <ChevronDown aria-hidden="true" className="size-4 shrink-0" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="start"
          side="bottom"
          sideOffset={5}
          collisionPadding={8}
          className={menuBoxClass}
          onCloseAutoFocus={(event) => {
            if (returning.current) event.preventDefault()
            returning.current = false
          }}
        >
          {items.map((item) => {
            const current = isCurrent(pathname, item.to)
            return (
              <DropdownMenuItem
                key={item.to}
                asChild
                className={cn(
                  menuRowClass,
                  current && 'bg-muted focus:bg-sidebar-accent data-[highlighted]:bg-sidebar-accent font-semibold',
                )}
              >
                <Link
                  to={item.to}
                  aria-current={current ? 'page' : undefined}
                  {...(roundNo && item.to === '/rounds'
                    ? {
                        search: { project, q, filter },
                        state: { catalogFocus: location.state.roundId },
                        onClick: () => (returning.current = true),
                      }
                    : null)}
                >
                  <span className="min-w-0 flex-1 truncate">{item.label}</span>
                  {current && <Check aria-hidden="true" className="size-4 shrink-0" />}
                </Link>
              </DropdownMenuItem>
            )
          })}
        </DropdownMenuContent>
      </DropdownMenu>
      {roundNo && <span className="text-sm leading-5 font-medium whitespace-nowrap">{roundNo}회차</span>}
    </nav>
  )
}

export function Shell({
  user,
  pathname,
  ended = false,
}: {
  user: CurrentUser
  pathname: string
  /** 세션이 끝나 화면을 덮고 다시 로그인하기를 기다린다. */
  ended?: boolean
}) {
  const { signOut, reload, confirmUserId } = useSession()
  const [logoutError, setLogoutError] = useState(false)
  const [logoutPending, setLogoutPending] = useState(false)

  const help = normalizePath(pathname).toLowerCase() === '/settings/help'
  const menuGroups = user.isAdmin ? [...groups, adminGroup] : groups
  const menuItems = menuGroups.flatMap((group) => group.items)
  const allMenuItems = [...groups, adminGroup].flatMap((group) => group.items)
  const active = allMenuItems.find((item) => isCurrent(pathname, item.to))
  const locationLabel = active?.label ?? (help ? '도움말' : '')

  async function endSession() {
    if (logoutPending) return
    setLogoutPending(true)
    setLogoutError(false)
    try {
      await signOut()
    } catch {
      setLogoutError(true)
    } finally {
      setLogoutPending(false)
    }
  }

  return (
    <ProjectProvider key={user.id} user={user}>
      <LiveProvider userId={user.id} paused={ended}>
        <EnvironmentProvider userId={user.id} onSessionLost={() => void reload()} reloadSession={confirmUserId}>
          <SidebarProvider>
            <TooltipProvider>
              <div className="bg-sidebar flex h-dvh w-full overflow-hidden">
                <Sidebar activePath={pathname}>
                  <SidebarTopSlot>{(top) => <ProjectSwitcher user={user} {...top} />}</SidebarTopSlot>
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
                            {item.to === '/inbox' && <InboxBadge user={user.id} />}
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
                        <LocationSwitcher pathname={pathname} label={locationLabel} items={menuItems} />
                      </div>
                      <div className="flex items-center gap-2">
                        <EnvironmentChip />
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
                            className="border-border flex w-60 flex-col gap-1 rounded-[10px] border p-[3px]"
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
                            <DropdownMenuItem
                              className="h-8 px-2.5 py-0 text-sm leading-5 font-medium"
                              disabled={logoutPending}
                              onSelect={() => void endSession()}
                            >
                              로그아웃
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    </header>
                    <ConnectionNotice />
                    {logoutError && (
                      <p role="alert" className="shrink-0 px-4 py-2 text-sm">
                        로그아웃하지 못했습니다. 다시 시도하세요.
                      </p>
                    )}
                    <main
                      data-scroll-restoration-id={mainScrollId}
                      className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto px-6 py-6 has-[[data-flush]]:p-0"
                    >
                      <Outlet />
                    </main>
                  </div>
                </div>
              </div>
              <Toaster />
              {/* 알림은 Toaster가 구독한 뒤에 띄워야 보인다. */}
              <PcArrivalNotice />
            </TooltipProvider>
          </SidebarProvider>
        </EnvironmentProvider>
      </LiveProvider>
    </ProjectProvider>
  )
}
