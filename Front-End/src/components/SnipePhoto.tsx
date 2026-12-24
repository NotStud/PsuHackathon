import { useEffect, useRef, useState } from 'react'
import { Crosshair } from './Crosshair'
import { SnipeImage } from './SnipeImage'

type Props = { src: string; thumbnail?: string | null; crosshair?: string | null }

function Aim({ crosshair }: Pick<Props, 'crosshair'>) {
  const [style, color] = crosshair?.split(':') ?? []
  return style && color ? (
    <span className="feed-crosshair" aria-hidden>
      <Crosshair size={48} style={style} color={color} />
    </span>
  ) : null
}

/** The full-size request lives only as long as this dialog. */
function Viewer({ src, crosshair, close }: Props & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [attempt, setAttempt] = useState(0)
  const [zoom, setZoom] = useState(false)
  const [aim, setAim] = useState(true)
  const frame = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  useEffect(() => {
    const el = frame.current
    if (!el) return
    el.scrollLeft = (el.scrollWidth - el.clientWidth) / 2
    el.scrollTop = (el.scrollHeight - el.clientHeight) / 2
  }, [zoom])

  return (
    <dialog ref={dialog} aria-label="Snipe proof" className="proof-viewer"
      onCancel={(event) => { event.preventDefault(); close() }}>
      <div className="proof-toolbar">
        {crosshair && <button type="button" aria-pressed={aim} onClick={() => setAim(!aim)}>
          {aim ? 'Hide aim' : 'Show aim'}
        </button>}
        <button type="button" disabled={state !== 'ready'} onClick={() => setZoom(!zoom)}>
          {zoom ? 'Fit' : 'Zoom in'}
        </button>
        <button type="button" onClick={close}>Close</button>
      </div>
      <div className="proof-scroll" ref={frame}>
        <div className={zoom ? 'proof-frame enlarged' : 'proof-frame'}>
          <SnipeImage key={attempt} src={src} full onState={setState} />
          {state === 'ready' && aim && <Aim crosshair={crosshair} />}
          {state === 'loading' && <span role="status">Loading photo...</span>}
          {state === 'error' && <button type="button" onClick={() => {
            setState('loading')
            setAttempt(attempt + 1)
          }}>Photo unavailable. Retry</button>}
        </div>
      </div>
    </dialog>
  )
}

export function SnipePhoto({ src, thumbnail, crosshair }: Props) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" className="feed-shot" aria-label="Open full photo" aria-haspopup="dialog"
        onClick={() => setOpen(true)}>
        <SnipeImage src={thumbnail || src} />
        <Aim crosshair={crosshair} />
        <svg className="proof-expand" width="30" height="30" viewBox="0 0 24 24" fill="none"
          stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
          <path d="M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5" />
        </svg>
      </button>
      {open && <Viewer src={src} crosshair={crosshair} close={() => setOpen(false)} />}
    </>
  )
}
