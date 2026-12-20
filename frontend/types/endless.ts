// Endless (PRD 26): a video that continues itself, one clip at a time, each
// clip starting from the last frame of the one before. Shapes mirror the
// `/v1/endless` API described in docs/prd/26-endless-video.md.
import type { Visibility } from '@/types'

export type EndlessStatus = 'queued' | 'running' | 'paused' | 'stopped' | 'done' | 'error'
export type EndlessSceneStatus = 'pending' | 'running' | 'done' | 'failed'
export type EndlessKind = 'continue' | 'camera' | 'cut' | 'callback'
export type EndlessBoldness = 'subtle' | 'clear' | 'bold'
export type EndlessFrameSource = 'generated' | 'carried' | 'refreshed' | 'cut'
export type EndlessStepKind = 'look' | 'ideate' | 'write' | 'frame' | 'refresh' | 'film' | 'last_frame'
export type EndlessRefreshPolicy = 'never' | 'auto' | 'every_n' | 'always'

/** A media asset as the API returns it on a scene. */
export interface EndlessAsset {
  id: string
  url: string
}

export interface EndlessSettings {
  models: { language: string; vision: string; image: string; video: string }
  clip: {
    seconds: number
    width: number
    height: number
    fps: number
    quality: 'fast' | 'hq' | string
    steps: number | null
    guidance: number | null
    image_strength: number | null
    negative_prompt: string
  }
  image: { steps: number | null; guidance: number | null }
  ideas: { count: number; temperature: number; top_p: number }
  writing: { temperature: number }
  dice: {
    continue: number
    camera: number
    cut: number
    callback: number
    subtle: number
    clear: number
    bold: number
    cards: number
  }
  refresh: { policy: EndlessRefreshPolicy; threshold: number; every: number; recut_below: number }
  style: string
}

/** A deep-partial of the settings, the shape POST /v1/endless accepts. */
export type EndlessSettingsInput = {
  [K in keyof EndlessSettings]?: EndlessSettings[K] extends object ? Partial<EndlessSettings[K]> : EndlessSettings[K]
}

export interface EndlessLook {
  subject?: string
  setting?: string
  camera?: string
  light?: string
  mood?: string
  motion_hint?: string
  quality?: number | null
  problems?: string[]
}

export interface EndlessOption {
  title: string
  beat: string
  why?: string
}

/** A stimulus card; the deck is plain strings, but tolerate objects. */
export type EndlessCard = string | { title?: string; text?: string; id?: string | number }

export interface EndlessStepRequest {
  id: number | string
  model: string
  inference_type: string
  status: string
}

export interface EndlessStep {
  kind: EndlessStepKind
  attempt: number
  status: string
  started_at: string | null
  finished_at: string | null
  seconds: number | null
  request: EndlessStepRequest | null
  detail: Record<string, unknown> | null
}

export interface EndlessScene {
  index: number
  status: EndlessSceneStatus
  kind: EndlessKind | null
  boldness: EndlessBoldness | null
  cards: EndlessCard[]
  look: EndlessLook | null
  options: EndlessOption[]
  picked: number | null
  draw: Record<string, unknown> | null
  beat: string
  video_prompt: string
  image_prompt: string
  reference_scenes: number[]
  start_frame: EndlessAsset | null
  refreshed_from: EndlessAsset | null
  clip: EndlessAsset | null
  last_frame: EndlessAsset | null
  frame_source: EndlessFrameSource | null
  seconds: number | null
  error: string
  steps: EndlessStep[]
  started_at?: string | null
  finished_at?: string | null
  created?: string
  modified?: string
}

export interface EndlessNote {
  text: string
  from_scene: number
  at: string
}

export interface EndlessEvent {
  at?: string
  message?: string
  text?: string
}

/** The run as listed (GET /v1/endless). */
export interface EndlessRun {
  id: string
  title: string
  brief: string
  status: EndlessStatus
  target_scenes: number
  scenes_done: number
  seconds: number
  cover_url: string | null
  film_url: string | null
  created: string
  started_at: string | null
  finished_at: string | null
  error: string
  current: { scene: number | null; step: EndlessStepKind | null } | null
  visibility?: Visibility
  /** True while a film is being assembled. */
  assembling?: boolean
  prompt_version?: string
}

/** The run with its whole trace (GET /v1/endless/{id}). */
export interface EndlessRunDetail extends EndlessRun {
  seed: number | string
  settings: EndlessSettings
  notes: EndlessNote[]
  events: EndlessEvent[]
  scenes: EndlessScene[]
  assemble_error?: string
  assembled?: unknown
}

export interface EndlessCreate {
  brief: string
  title?: string
  scenes?: number
  start_image?: string
  seed?: number
  settings?: EndlessSettingsInput
}

export interface EndlessDefaults {
  settings: EndlessSettings
  dice?: EndlessSettings['dice']
  deck_size?: number
  prompt_version?: string
  /** The models a run would use right now, per role. */
  models?: Partial<EndlessSettings['models']>
  limits?: Record<string, unknown>
}
