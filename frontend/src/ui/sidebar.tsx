import { cn } from 'cn'
import { PanelLeft, X } from 'lucide-react'
import { Slot } from 'radix-ui'
import * as React from 'react'

import { Button } from '@/ui/button'
import { Sheet, SheetContent, SheetTitle } from '@/ui/sheet'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/ui/tooltip'

const STORAGE_KEY = 'qarness-web:sidebar'
const NARROW_QUERY = '(width < 1024px)'

function readExpanded() {
  try {
    return localStorage.getItem(STORAGE_KEY) !== 'collapsed'
  } catch {
    return true
  }
}

function isTextEntry(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return true
  if (target.isContentEditable) return true
  if (target.closest('[contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]')) return true
  return Boolean(target.closest('[role="combobox"], [role="listbox"], [role="menu"]'))
}

function hasOpenOverlay() {
  const overlays = document.querySelectorAll<HTMLElement>(
    '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"], [role="listbox"]:not([data-state="closed"]), [role="menu"]:not([data-state="closed"])',
  )
  return [...overlays].some((overlay) => !overlay.hasAttribute('data-sidebar-sheet'))
}

interface SidebarContextProps {
  expanded: boolean
  openMobile: boolean
  isNarrow: boolean
  toggleSidebar: (returnTo?: HTMLElement | null) => void
  closeMobile: (afterClose?: () => void) => void
  restoreFocus: () => void
}

const SidebarContext = React.createContext<SidebarContextProps | null>(null)

function useSidebar() {
  const context = React.useContext(SidebarContext)
  if (!context) throw new Error('SidebarProvider 안에서 사용해야 합니다.')
  return context
}

function SidebarProvider({ children }: { children: React.ReactNode }) {
  const [isNarrow, setIsNarrow] = React.useState(() => window.matchMedia(NARROW_QUERY).matches)
  const [expanded, setExpanded] = React.useState(readExpanded)
  const [openMobile, setOpenMobile] = React.useState(false)
  const returnFocus = React.useRef<HTMLElement | null>(null)

  React.useEffect(() => {
    const query = window.matchMedia(NARROW_QUERY)
    const update = () => {
      setIsNarrow(query.matches)
      if (!query.matches) setOpenMobile(false)
    }
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])

  const afterMobileClose = React.useRef<(() => void) | null>(null)
  const closeMobile = React.useCallback((afterClose?: () => void) => {
    if (afterClose) {
      // 메뉴가 닫히는 사이 폭이 바뀔 수 있으므로 호출 시점에 열려 있는 시트를 확인한다.
      if (!document.querySelector('[data-sidebar-sheet][data-state="open"]')) {
        afterClose()
        return
      }
      afterMobileClose.current = afterClose
    }
    setOpenMobile(false)
  }, [])

  const restoreFocus = React.useCallback(() => {
    const target = returnFocus.current
    returnFocus.current = null
    if (target && document.contains(target)) target.focus({ preventScroll: true })
    const afterClose = afterMobileClose.current
    afterMobileClose.current = null
    afterClose?.()
  }, [])

  const toggleSidebar = React.useCallback(
    (returnTo?: HTMLElement | null) => {
      if (isNarrow) {
        if (!openMobile) {
          if (afterMobileClose.current) return
          returnFocus.current =
            returnTo ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null)
          setOpenMobile(true)
        } else {
          setOpenMobile(false)
        }
        return
      }
      setExpanded((previous) => {
        const next = !previous
        try {
          localStorage.setItem(STORAGE_KEY, next ? 'expanded' : 'collapsed')
        } catch {
          // 저장소를 쓸 수 없으면 현재 화면의 상태만 바꾼다.
        }
        return next
      })
    },
    [isNarrow, openMobile],
  )

  React.useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return
      if (event.key.toLowerCase() !== 'b') return
      if (isTextEntry(event.target) || hasOpenOverlay()) return
      event.preventDefault()
      const active = document.activeElement
      toggleSidebar(active instanceof HTMLElement ? active : null)
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [toggleSidebar])

  const value = React.useMemo(
    () => ({ expanded, openMobile, isNarrow, toggleSidebar, closeMobile, restoreFocus }),
    [expanded, openMobile, isNarrow, toggleSidebar, closeMobile, restoreFocus],
  )

  return <SidebarContext.Provider value={value}>{children}</SidebarContext.Provider>
}

interface SidebarAppearance {
  compact: boolean
  sheet: boolean
}

const SidebarAppearanceContext = React.createContext<SidebarAppearance | null>(null)

function useSidebarAppearance() {
  const context = React.useContext(SidebarAppearanceContext)
  if (!context) throw new Error('Sidebar 안에서 사용해야 합니다.')
  return context
}

const SidebarContentContext = React.createContext<string | undefined>(undefined)

function Sidebar({ children, activePath }: { children: React.ReactNode; activePath?: string }) {
  const { expanded, openMobile, isNarrow, closeMobile, restoreFocus } = useSidebar()
  const handleOpenChange = React.useCallback(
    (open: boolean) => {
      if (!open) closeMobile()
    },
    [closeMobile],
  )
  const content = <SidebarContentContext.Provider value={activePath}>{children}</SidebarContentContext.Provider>

  if (isNarrow) {
    return (
      <>
        <nav
          aria-label="사이드바"
          aria-hidden={openMobile || undefined}
          inert={openMobile || undefined}
          data-state="collapsed"
          className="bg-sidebar text-sidebar-foreground flex h-dvh w-12 flex-none flex-col px-2 py-1"
        >
          <SidebarAppearanceContext.Provider value={{ compact: true, sheet: false }}>
            {content}
          </SidebarAppearanceContext.Provider>
        </nav>
        <Sheet open={openMobile} onOpenChange={handleOpenChange}>
          <SheetContent
            side="left"
            data-sidebar-sheet=""
            className="bg-sidebar text-sidebar-foreground border-border w-64 gap-0 border p-0 shadow-none data-[side=left]:w-64"
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              restoreFocus()
            }}
          >
            <SheetTitle className="sr-only">사이드바</SheetTitle>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="사이드바 닫기"
              className="absolute top-[3px] left-[7px]"
              onClick={() => closeMobile()}
            >
              <X aria-hidden="true" />
            </Button>
            <nav aria-label="사이드바" className="flex h-full min-h-0 flex-col px-[7px] pt-[39px] pb-1">
              <SidebarAppearanceContext.Provider value={{ compact: false, sheet: true }}>
                {content}
              </SidebarAppearanceContext.Provider>
            </nav>
          </SheetContent>
        </Sheet>
      </>
    )
  }

  return (
    <nav
      aria-label="사이드바"
      data-state={expanded ? 'expanded' : 'collapsed'}
      className={cn(
        'bg-sidebar text-sidebar-foreground flex h-dvh flex-none flex-col px-2 py-1 transition-[width] duration-200 ease-linear',
        expanded ? 'w-64' : 'w-12',
      )}
    >
      <SidebarAppearanceContext.Provider value={{ compact: !expanded, sheet: false }}>
        {content}
      </SidebarAppearanceContext.Provider>
    </nav>
  )
}

function SidebarTrigger({ className, onClick, ...props }: React.ComponentProps<typeof Button>) {
  const { expanded, openMobile, isNarrow, toggleSidebar } = useSidebar()
  const open = isNarrow ? openMobile : expanded
  return (
    <Button
      data-slot="sidebar-trigger"
      variant="ghost"
      size="icon-sm"
      aria-label={open ? '사이드바 접기' : '사이드바 펼치기'}
      aria-expanded={open}
      className={cn('aria-expanded:hover:bg-muted aria-expanded:bg-transparent', className)}
      onClick={(event) => {
        onClick?.(event)
        toggleSidebar(event.currentTarget)
      }}
      {...props}
    >
      <PanelLeft aria-hidden="true" />
    </Button>
  )
}

function SidebarContent({ className, ...props }: React.ComponentProps<'div'>) {
  const ref = React.useRef<HTMLDivElement>(null)
  const { compact, sheet } = useSidebarAppearance()
  const activePath = React.useContext(SidebarContentContext)

  const reveal = React.useCallback((preferFocused: boolean) => {
    const container = ref.current
    if (!container) return
    const focused =
      document.activeElement instanceof HTMLElement && container.contains(document.activeElement)
        ? document.activeElement
        : null
    const active = container.querySelector<HTMLElement>('[aria-current="page"]')
    const target = preferFocused ? (focused ?? active) : (active ?? focused)
    if (!target) return
    const box = container.getBoundingClientRect()
    const rect = target.getBoundingClientRect()
    if (rect.top < box.top) container.scrollTop -= box.top - rect.top
    else if (rect.bottom > box.bottom) container.scrollTop += rect.bottom - box.bottom
  }, [])

  React.useLayoutEffect(() => {
    reveal(false)
  }, [activePath, reveal])

  React.useLayoutEffect(() => {
    reveal(true)
  }, [compact, sheet, reveal])

  React.useEffect(() => {
    const container = ref.current
    if (!container) return
    const observer = new ResizeObserver(() => reveal(true))
    observer.observe(container)
    return () => observer.disconnect()
  }, [reveal])

  return (
    <div
      ref={ref}
      data-slot="sidebar-content"
      className={cn(
        'mt-2 flex min-h-0 flex-1 flex-col gap-2 overflow-x-hidden overflow-y-auto',
        compact && '[scrollbar-width:none] [&::-webkit-scrollbar]:hidden',
        className,
      )}
      {...props}
    />
  )
}

function SidebarGroup({
  label,
  separated = false,
  className,
  children,
}: {
  label: string
  separated?: boolean
  className?: string
  children: React.ReactNode
}) {
  const { compact } = useSidebarAppearance()
  return (
    <div role="group" aria-label={label} className={cn('flex w-full min-w-0 flex-col', className)}>
      {separated && compact && (
        <div aria-hidden="true" className="flex h-[5px] shrink-0 items-center justify-center">
          <span className="bg-border h-px w-5" />
        </div>
      )}
      {!compact && (
        <div className="text-muted-foreground flex h-5 shrink-0 items-center px-2 text-xs leading-4 font-medium">
          {label}
        </div>
      )}
      <div className={cn('flex w-full min-w-0 flex-col gap-0.5', compact && !separated ? 'mt-0' : 'mt-0.5')}>
        {children}
      </div>
    </div>
  )
}

function SidebarMenuItem({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-slot="sidebar-menu-item" className={cn('relative w-full', className)} {...props} />
}

/** 메뉴 옆의 사람이 할 일 수다. 아이콘 레일에서는 아이콘 위에 작게 얹는다. */
function SidebarMenuBadge({ className, ...props }: React.ComponentProps<'span'>) {
  const { compact } = useSidebarAppearance()
  return (
    <span
      data-slot="sidebar-menu-badge"
      className={cn(
        'bg-human border-human-border text-human-foreground pointer-events-none absolute flex min-w-5 items-center justify-center rounded-full border font-medium tabular-nums',
        compact
          ? '-top-px right-0 h-4 px-[3px] text-[10px] leading-[14px]'
          : 'top-1.5 right-2 h-5 px-1.5 text-xs leading-4',
        className,
      )}
      {...props}
    />
  )
}

// 접힌 사이드바의 말풍선이다. 머물러야 뜨고 옆 아이콘에서도 다시 기다린다. 누른 뒤에는 뜨지 않는다.
function SidebarTooltip({ trigger, children }: { trigger: React.ReactNode; children: React.ReactNode }) {
  const [open, setOpen] = React.useState(false)
  // 누르기 전에 시작한 대기와 링크 이동은 Radix가 취소하지 않아 여기서 막는다.
  const pressed = React.useRef(false)
  const press = () => {
    pressed.current = true
    setOpen(false)
  }
  // 연 메뉴로 초점과 포인터가 옮겨 간 것은 벗어난 것이 아니다. 메뉴가 닫히며 돌려주는 초점에 다시 뜨지 않는다.
  const release = (event: React.SyntheticEvent) => {
    if (event.currentTarget.getAttribute('aria-expanded') !== 'true') pressed.current = false
  }
  return (
    <TooltipProvider delayDuration={700} skipDelayDuration={0} disableHoverableContent>
      <Tooltip open={open} onOpenChange={(next) => setOpen(next && !pressed.current)}>
        <TooltipTrigger
          asChild
          onPointerDownCapture={press}
          onClickCapture={press}
          onPointerEnter={release}
          onPointerLeave={release}
          onBlur={release}
        >
          {trigger}
        </TooltipTrigger>
        {children}
      </Tooltip>
    </TooltipProvider>
  )
}

function SidebarMenuButton({
  asChild = false,
  active = false,
  tooltip,
  className,
  children,
  onClick,
  onMobileSelect,
  ...props
}: React.ComponentProps<'button'> & {
  asChild?: boolean
  active?: boolean
  tooltip?: string
  onMobileSelect?: () => void
}) {
  const { compact, sheet } = useSidebarAppearance()
  const { closeMobile } = useSidebar()
  const Comp = asChild ? Slot.Root : 'button'
  const button = (
    <Comp
      data-slot="sidebar-menu-button"
      data-active={active}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-foreground active:bg-sidebar-accent data-[active=true]:bg-sidebar-accent focus-visible:inset-ring-ring flex h-8 min-w-0 items-center overflow-hidden rounded-md text-left text-sm leading-5 font-normal no-underline transition-colors hover:no-underline focus-visible:inset-ring-2 focus-visible:outline-none data-[active=true]:font-medium',
        compact ? 'w-8 justify-center px-0' : 'w-full gap-2 px-2',
        className,
      )}
      onClick={(event) => {
        onClick?.(event)
        if (!sheet || event.defaultPrevented || event.button !== 0) return
        if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return
        if (onMobileSelect) event.preventDefault()
        closeMobile(onMobileSelect)
      }}
      {...props}
    >
      {children}
    </Comp>
  )

  if (!tooltip) return button
  return (
    <SidebarTooltip trigger={button}>
      {compact && (
        <TooltipContent side="right" align="center">
          {tooltip}
        </TooltipContent>
      )}
    </SidebarTooltip>
  )
}

function SidebarMenuLabel({ className, ...props }: React.ComponentProps<'span'>) {
  const { compact } = useSidebarAppearance()
  return <span className={cn('truncate', compact && 'sr-only', className)} {...props} />
}

interface SidebarTopState {
  compact: boolean
  sheet: boolean
  closeMobile: (afterClose?: () => void) => void
}

function SidebarTopSlot({ children }: { children: (state: SidebarTopState) => React.ReactNode }) {
  const { compact, sheet } = useSidebarAppearance()
  const { closeMobile } = useSidebar()
  return <>{children({ compact, sheet, closeMobile })}</>
}

export {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuLabel,
  SidebarProvider,
  SidebarTooltip,
  SidebarTopSlot,
  SidebarTrigger,
}
