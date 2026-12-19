import { cn } from 'cn'
import { PanelLeft, X } from 'lucide-react'
import { Slot } from 'radix-ui'
import * as React from 'react'

import { Button } from '@/ui/button'
import { Sheet, SheetContent, SheetTitle } from '@/ui/sheet'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/ui/tooltip'

const STORAGE_KEY = 'qarness-web:sidebar'
const NARROW_QUERY = '(max-width: 1023px)'

function readExpanded() {
  try {
    return localStorage.getItem(STORAGE_KEY) !== 'collapsed'
  } catch {
    return true
  }
}

function useNarrow() {
  const [narrow, setNarrow] = React.useState(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
    return window.matchMedia(NARROW_QUERY).matches
  })

  React.useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(NARROW_QUERY)
    const update = () => setNarrow(query.matches)
    update()
    if (typeof query.addEventListener === 'function') query.addEventListener('change', update)
    else query.addListener(update)
    window.addEventListener('resize', update)
    return () => {
      if (typeof query.removeEventListener === 'function') query.removeEventListener('change', update)
      else query.removeListener(update)
      window.removeEventListener('resize', update)
    }
  }, [])

  return narrow
}

function isTextEntry(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return true
  if (target.isContentEditable) return true
  if (target.closest('[contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]')) return true
  return Boolean(target.closest('[role="combobox"]'))
}

function hasOtherDialog() {
  const dialogs = document.querySelectorAll<HTMLElement>(
    '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]',
  )
  return [...dialogs].some((dialog) => !dialog.hasAttribute('data-sidebar-sheet'))
}

interface SidebarContextProps {
  expanded: boolean
  openMobile: boolean
  isNarrow: boolean
  toggleSidebar: (returnTo?: HTMLElement | null) => void
  closeMobile: () => void
  restoreFocus: () => void
}

const SidebarContext = React.createContext<SidebarContextProps | null>(null)

function useSidebar() {
  const context = React.useContext(SidebarContext)
  if (!context) throw new Error('SidebarProvider 안에서 사용해야 합니다.')
  return context
}

function SidebarProvider({ children }: { children: React.ReactNode }) {
  const isNarrow = useNarrow()
  const [expanded, setExpanded] = React.useState(readExpanded)
  const [openMobile, setOpenMobile] = React.useState(false)
  const returnFocus = React.useRef<HTMLElement | null>(null)

  React.useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(NARROW_QUERY)
    const closeOnWide = () => {
      if (!query.matches) setOpenMobile(false)
    }
    if (typeof query.addEventListener === 'function') query.addEventListener('change', closeOnWide)
    else query.addListener(closeOnWide)
    window.addEventListener('resize', closeOnWide)
    return () => {
      if (typeof query.removeEventListener === 'function') query.removeEventListener('change', closeOnWide)
      else query.removeListener(closeOnWide)
      window.removeEventListener('resize', closeOnWide)
    }
  }, [])

  const closeMobile = React.useCallback(() => {
    setOpenMobile(false)
  }, [])

  const restoreFocus = React.useCallback(() => {
    const target = returnFocus.current
    returnFocus.current = null
    if (target && document.contains(target)) target.focus()
  }, [])

  const toggleSidebar = React.useCallback(
    (returnTo?: HTMLElement | null) => {
      if (isNarrow) {
        if (!openMobile) {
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
      if (isTextEntry(event.target) || hasOtherDialog()) return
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
              onClick={closeMobile}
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
      className={className}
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

  React.useLayoutEffect(() => {
    const container = ref.current
    if (!container) return
    const focused =
      document.activeElement instanceof HTMLElement && container.contains(document.activeElement)
        ? document.activeElement
        : null
    const target = focused ?? container.querySelector<HTMLElement>('[aria-current="page"]')
    if (!target) return
    const box = container.getBoundingClientRect()
    const rect = target.getBoundingClientRect()
    if (rect.top < box.top) container.scrollTop -= box.top - rect.top
    else if (rect.bottom > box.bottom) container.scrollTop += rect.bottom - box.bottom
  }, [activePath, compact, sheet])

  return (
    <div
      ref={ref}
      data-slot="sidebar-content"
      className={cn('mt-2 flex min-h-0 flex-1 flex-col gap-2 overflow-x-hidden overflow-y-auto', className)}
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
      <div className={cn('flex w-full min-w-0 flex-col gap-0.5', compact ? 'mt-0' : 'mt-0.5')}>{children}</div>
    </div>
  )
}

function SidebarMenuItem({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-slot="sidebar-menu-item" className={cn('w-full', className)} {...props} />
}

function SidebarMenuButton({
  asChild = false,
  active = false,
  tooltip,
  className,
  children,
  onClick,
  ...props
}: React.ComponentProps<'button'> & {
  asChild?: boolean
  active?: boolean
  tooltip?: string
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
        'text-sidebar-foreground focus-visible:outline-ring hover:bg-sidebar-accent hover:text-sidebar-foreground active:bg-sidebar-accent data-[active=true]:bg-sidebar-accent flex h-8 min-w-0 items-center overflow-hidden rounded-md text-left text-sm leading-5 font-normal no-underline outline-hidden transition-colors hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 data-[active=true]:font-medium',
        compact ? 'w-8 justify-center px-0' : 'w-full gap-2 px-2',
        className,
      )}
      onClick={(event) => {
        onClick?.(event)
        if (sheet) closeMobile()
      }}
      {...props}
    >
      {children}
    </Comp>
  )

  if (!tooltip) return button
  return (
    <Tooltip>
      <TooltipTrigger asChild>{button}</TooltipTrigger>
      {compact && (
        <TooltipContent side="right" align="center">
          {tooltip}
        </TooltipContent>
      )}
    </Tooltip>
  )
}

function SidebarMenuLabel({ className, ...props }: React.ComponentProps<'span'>) {
  const { compact } = useSidebarAppearance()
  return <span className={cn('truncate', compact && 'sr-only', className)} {...props} />
}

export {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuLabel,
  SidebarProvider,
  SidebarTrigger,
}
