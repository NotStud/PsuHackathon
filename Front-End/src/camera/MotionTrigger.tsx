import { useEffect, useRef, useState } from 'react'
import { DEFAULT_THRESHOLD, FlickTrigger, type FireInfo } from '../../../trigger_camera/trigger.js'
import { unlockAudio } from './feedback'
import { CameraIcon } from '../components/Icons'

/** Start enables the shutter even if motion permission is unavailable. */
export function MotionTrigger({ started, motion, onStart, armed, onFire }: {
  started: boolean
  motion: boolean
  onStart: (allowMotion: boolean) => void
  armed: boolean
  onFire: (info: FireInfo) => void
}) {
  const triggerRef = useRef<FlickTrigger | null>(null)
  const fireRef = useRef(onFire)
  const [threshold, setThreshold] = useState(DEFAULT_THRESHOLD)
  const [strength, setStrength] = useState(0)
  const [starting, setStarting] = useState(false)
  const [sensor, setSensor] = useState(false)
  useEffect(() => { fireRef.current = onFire }, [onFire])

  useEffect(() => {
    const trigger = new FlickTrigger({
      onFire: (info) => fireRef.current(info),
      onSample: ({ strength }) => { setStrength(strength); setSensor(true) },
    })
    triggerRef.current = trigger
    return () => { trigger.disarm(); trigger.destroy(); triggerRef.current = null }
  }, [])

  useEffect(() => {
    if (triggerRef.current) triggerRef.current.threshold = threshold
  }, [threshold])

  useEffect(() => {
    const trigger = triggerRef.current
    if (started && armed) trigger?.arm(motion)
    else trigger?.disarm()
  }, [started, armed, motion])

  async function start() {
    if (starting || !armed) return
    setStarting(true)
    // Both prompts have to originate in a user gesture on iOS.
    const permission = FlickTrigger.requestPermission()
    unlockAudio()
    const granted = await permission.then(() => true, () => false)
    setStarting(false)
    onStart(granted && window.isSecureContext && typeof DeviceMotionEvent !== 'undefined')
  }

  if (!started) {
    return (
      <div className="motion-trigger">
        <button type="button" className="button button-primary button-block start-button"
          disabled={!armed || starting} onClick={() => void start()}>
          {starting ? 'Starting...' : 'Start'}
        </button>
      </div>
    )
  }

  const flick = motion && sensor
  return (
    <div className="motion-trigger trigger-controls">
      <div>
        <p role="status">{!armed ? 'Trigger paused' : flick ? 'Tap or flick to shoot' : 'Tap to take a photo'}</p>
        {flick && (
          <>
            <label>Sensitivity: {threshold}&deg;/s
              <input aria-label="Flick threshold" type="range" min={20} max={360} value={threshold}
                onChange={(e) => setThreshold(Number(e.target.value))} />
            </label>
            <div className="flick-meter" aria-label="Flick strength">
              <div className={strength >= threshold ? 'hot' : undefined}
                style={{ width: `${Math.min(100, strength / threshold * 100)}%` }} />
            </div>
          </>
        )}
      </div>
      <button type="button" className="photo-shutter" aria-label="Take photo" disabled={!armed}
        onClick={() => triggerRef.current?.takePhoto()}>
        <CameraIcon width={30} height={30} aria-hidden />
      </button>
    </div>
  )
}
