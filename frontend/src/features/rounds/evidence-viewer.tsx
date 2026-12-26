// 증거 창이다. 원본은 한 번 받아 보기와 내려받기에 함께 쓰고, 창을 닫으면 요청을 취소하고 객체 주소를 해제한다.
import { Download, X } from 'lucide-react'
import {
  type MouseEvent,
  type RefObject,
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'

import { AccountError } from '@/api/accounts'
import { evidenceFile } from '@/api/rounds'
import type { Evidence, Step } from '@/api/schema.gen'
import { Button } from '@/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogTitle } from '@/ui/dialog'
import { IconButton } from '@/ui/icon-button'

import { fileLabel, isImage } from './evidence-rules'

type Load = { status: 'loading' } | { status: 'ready'; url: string; text: string | null } | { status: 'failed' }

/** 그림의 원본 좌표다. */
interface Point {
  x: number
  y: number
}

const accessLost = (error: unknown) => error instanceof AccountError && [401, 403, 404].includes(error.status)

export function EvidenceViewer({
  runId,
  step,
  file,
  fallback,
  close,
  denied,
}: {
  runId: string
  step: Step
  file: Evidence
  /** 연 파일 버튼이 없으면 초점을 받는다. */
  fallback: RefObject<HTMLElement | null>
  close: () => void
  /** 원본을 볼 권한이 사라졌다. 창을 닫고 실행 상세를 다시 읽는다. */
  denied: () => void
}) {
  const image = isImage(file)
  const label = fileLabel(step, file)
  const name = `${step.position}단계 ${label}`
  const { evidenceId } = file

  const [tries, setTries] = useState(0)
  const [load, setLoad] = useState<Load>({ status: 'loading' })
  /** 파일은 받았지만 그림이 깨져 보이지 않는다. 내려받기는 할 수 있다. */
  const [broken, setBroken] = useState(false)
  /** 원본이 창에 다 들어가지 않아 키울 수 있다. */
  const [large, setLarge] = useState(false)
  const [original, setOriginal] = useState(false)
  const body = useRef<HTMLDivElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const retryButton = useRef<HTMLButtonElement>(null)
  const lost = useRef(false)
  /** 원래 크기로 바꿀 때 창 가운데에 놓을 자리다. 없으면 왼쪽 위에서 시작한다. */
  const center = useRef<Point>(null)

  const lose = useEffectEvent(() => {
    lost.current = true
    denied()
  })
  useEffect(() => {
    const controller = new AbortController()
    let url: string | null = null
    evidenceFile(runId, evidenceId, controller.signal)
      .then(async (blob) => {
        const text = image ? null : await blob.text()
        if (controller.signal.aborted) return
        url = URL.createObjectURL(blob)
        setLoad({ status: 'ready', url, text })
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        if (accessLost(error)) lose()
        else setLoad({ status: 'failed' })
      })
    return () => {
      controller.abort()
      if (url) URL.revokeObjectURL(url)
    }
  }, [runId, evidenceId, image, tries])

  const failed = load.status === 'failed' || broken
  const url = load.status === 'ready' ? load.url : null
  const picture = image && !failed ? url : null

  // 「다시 시도」를 누른 뒤에는 본문에 초점이 있다. 다시 실패하면 「다시 시도」로 옮긴다.
  useLayoutEffect(() => {
    if (failed && document.activeElement === body.current) retryButton.current?.focus()
  }, [failed])

  useLayoutEffect(() => {
    const node = body.current
    if (!node) return
    const point = original ? center.current : null
    node.scrollTo(point ? point.x - node.clientWidth / 2 : 0, point ? point.y - node.clientHeight / 2 : 0)
  }, [original])

  function zoom(point: Point | null) {
    center.current = point
    setOriginal(!original)
  }

  const downloadReason = useId()

  function retry() {
    body.current?.focus()
    setBroken(false)
    setLarge(false)
    setOriginal(false)
    setLoad({ status: 'loading' })
    setTries(tries + 1)
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <DialogContent
        // 위쪽 위치와 폭을 고정해 파일을 받은 뒤에도 머리의 버튼이 움직이지 않는다. 글 창의 높이만 내용에 맞춘다.
        className={`top-[max(16px,calc((100dvh-780px)/2))] max-h-[min(780px,calc(100dvh-32px))] w-[min(1240px,calc(100vw-32px))] max-w-none translate-y-0 ${image ? 'h-[min(780px,calc(100dvh-32px))]' : ''}`}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          closeButton.current?.focus()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          const opener = lost.current ? null : document.querySelector<HTMLElement>(`[data-evidence="${evidenceId}"]`)
          ;(opener ?? fallback.current)?.focus()
        }}
      >
        <header className="flex shrink-0 items-center gap-3 border-b px-4 py-3">
          <div className="flex min-w-0 flex-1 items-baseline gap-2">
            <DialogTitle className="shrink-0">{label}</DialogTitle>
            <DialogDescription
              className="min-w-0 truncate text-xs leading-4"
              title={`${step.position}단계 · ${step.title}`}
            >
              {step.position}단계 · {step.title}
            </DialogDescription>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {picture && large && (
              <Button type="button" variant="outline" size="sm" onClick={() => zoom(null)}>
                {original ? '창에 맞춤' : '원래 크기'}
              </Button>
            )}
            <IconButton
              asChild
              label="내려받기"
              variant="outline"
              size="icon"
              blocked={!url}
              aria-describedby={url ? undefined : downloadReason}
            >
              <a
                href={url ?? undefined}
                download={file.name}
                role={url ? undefined : 'button'}
                tabIndex={url ? undefined : 0}
                onKeyDown={(event) => {
                  if (!url && event.key === ' ') event.preventDefault()
                }}
              >
                <Download aria-hidden="true" />
              </a>
            </IconButton>
            <DialogClose asChild>
              <Button ref={closeButton} type="button" variant="ghost" size="icon" aria-label="닫기">
                <X aria-hidden="true" />
              </Button>
            </DialogClose>
          </div>
        </header>
        <div
          ref={body}
          role="region"
          aria-label={`${name} 내용`}
          aria-busy={load.status === 'loading'}
          tabIndex={0}
          className={`focus-visible:outline-ring min-h-0 overflow-auto overscroll-contain focus-visible:outline-2 focus-visible:-outline-offset-2 ${image ? 'flex-1' : 'flex-initial'} ${
            picture
              ? `bg-viewer-canvas ${original ? 'flex' : 'grid grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)]'}`
              : ''
          }`}
        >
          {failed ? (
            <div
              role="alert"
              className="text-foreground flex h-full min-h-40 flex-col items-center justify-center gap-3 p-4"
            >
              <p id={downloadReason}>증거 파일을 열지 못했습니다.</p>
              <Button ref={retryButton} type="button" variant="outline" size="sm" onClick={retry}>
                다시 시도
              </Button>
            </div>
          ) : load.status !== 'ready' ? (
            <p
              id={downloadReason}
              role="status"
              className="text-muted-foreground flex h-full min-h-40 items-center justify-center p-4"
            >
              불러오는 중
            </p>
          ) : image ? (
            <Picture
              url={load.url}
              alt={`${step.position}단계 증거 ${label}`}
              box={body}
              large={large}
              original={original}
              measured={(next) => {
                setLarge(next)
                // 창이 넓어져 다 들어가면 버튼과 함께 원래 크기 상태도 푼다.
                if (!next) setOriginal(false)
              }}
              zoom={zoom}
              broken={() => setBroken(true)}
            />
          ) : (
            <pre className="p-4 font-mono text-[13px] leading-5 [overflow-wrap:anywhere] whitespace-pre-wrap">
              {load.text}
            </pre>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** 처음에는 창에 맞춰 줄여 보이고 원본보다 키우지 않는다. */
function Picture({
  url,
  alt,
  box,
  large,
  original,
  measured,
  zoom,
  broken,
}: {
  url: string
  alt: string
  box: RefObject<HTMLDivElement | null>
  large: boolean
  original: boolean
  measured: (large: boolean) => void
  zoom: (point: Point | null) => void
  broken: () => void
}) {
  const image = useRef<HTMLImageElement>(null)
  function measure() {
    const node = image.current
    const area = box.current
    if (!node?.naturalWidth || !area) return
    // 스크롤 막대가 있어도 같은 값인 바깥 크기로 재야 원래 크기로 보는 동안에도 잴 수 있다.
    measured(node.naturalWidth > area.offsetWidth || node.naturalHeight > area.offsetHeight)
  }
  const resized = useEffectEvent(measure)
  useEffect(() => {
    const observer = new ResizeObserver(() => resized())
    observer.observe(box.current!)
    return () => observer.disconnect()
  }, [box])

  function click(event: MouseEvent<HTMLImageElement>) {
    if (!large) return
    if (original) return zoom(null)
    // 줄여 보인 그림은 칸 가운데에 놓이므로 여백을 빼고 원본 좌표로 바꾼다.
    const { clientWidth, clientHeight, naturalWidth, naturalHeight } = event.currentTarget
    const scale = Math.min(1, clientWidth / naturalWidth, clientHeight / naturalHeight)
    const inside = (offset: number, size: number, natural: number) =>
      Math.min(natural, Math.max(0, (offset - (size - natural * scale) / 2) / scale))
    zoom({
      x: inside(event.nativeEvent.offsetX, clientWidth, naturalWidth),
      y: inside(event.nativeEvent.offsetY, clientHeight, naturalHeight),
    })
  }

  return (
    <img
      ref={image}
      src={url}
      alt={alt}
      className={
        original
          ? 'm-auto max-w-none flex-none cursor-zoom-out'
          : `h-full min-h-0 w-full min-w-0 object-scale-down ${large ? 'cursor-zoom-in' : ''}`
      }
      onLoad={measure}
      onError={broken}
      onClick={click}
    />
  )
}
