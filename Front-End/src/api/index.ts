import type { Challenge, FiredShot, League, LeagueRules, Member, Snipe, User } from '../types'

// Testing aid: open any page with ?simulate=first to see the app as if you were in
// first place in every league (only on this device; the server's scores don't change).
// ?simulate=off turns it back off.
const SIMULATE_KEY = 'snipe:simulate'
try {
  const simulate = new URLSearchParams(window.location.search).get('simulate')
  if (simulate === 'off') localStorage.removeItem(SIMULATE_KEY)
  else if (simulate) localStorage.setItem(SIMULATE_KEY, simulate)
} catch { /* storage unavailable: nothing to simulate */ }
const simulating = () => {
  try { return localStorage.getItem(SIMULATE_KEY) } catch { return null }
}

/** The leaderboard with `me` moved into sole first place (see ?simulate=first). */
function asFirstPlace(board: Member[], me: User): Member[] {
  const top = Math.max(0, ...board.filter((m) => m.user.id !== me.id).map((m) => m.points))
  return board
    .map((m) => (m.user.id === me.id ? { ...m, points: Math.max(m.points, top + 1), isKing: true } : { ...m, isKing: false }))
    .sort((a, b) => b.points - a.points)
}

const TOKEN_KEY = 'snipe:token'
export const getToken = () => localStorage.getItem(TOKEN_KEY)
function clearSession() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem('snipe:lastLeague')
}
export async function signOut() {
  await request('/logout', {})
  clearSession()
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const token = getToken()
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  })
  if (!response.ok) {
    if (response.status === 401 && path !== '/session') {
      clearSession()
      window.location.assign('/login')
    }
    const error = await response.json().catch(() => null)
    const detail = error?.detail
    const message = Array.isArray(detail) ? detail.map((item: { msg: string }) => item.msg).join(' ') : detail
    throw new Error(typeof message === 'string' ? message : `Request failed (${response.status})`)
  }
  return response.json() as Promise<T>
}

export async function signIn(email: string, password: string): Promise<User> {
  const result = await request<{ token: string; user: User }>('/session', { email, password })
  localStorage.setItem(TOKEN_KEY, result.token)
  return result.user
}
export async function signUp(name: string, email: string, password: string): Promise<User> {
  const result = await request<{ token: string; user: User }>('/signup', { name, email, password })
  localStorage.setItem(TOKEN_KEY, result.token)
  return result.user
}
export const getAuthStatus = () => request<{ authenticated: boolean; canUpgrade: boolean }>('/auth/status')
export const getCurrentUser = () => request<User>('/me')
export const getMyLeagues = () => request<League[]>('/leagues')
export const getLeague = (id: string) => request<League>(`/leagues/${id}`)
export async function getLeaderboard(id: string) {
  const board = await request<Member[]>(`/leagues/${id}/leaderboard`)
  return simulating() === 'first' ? asFirstPlace(board, await getCurrentUser()) : board
}
export const getActivity = (id: string) =>
  request<{ last: number; challenges: number; votes: number }>(`/leagues/${id}/feed/activity`)
export const getFeed = (id: string) => request<Snipe[]>(`/leagues/${id}/feed`)
export const joinLeague = (joinCode: string) => request<League>('/leagues/join', { joinCode })
export const createLeague = (name: string, rules: LeagueRules = {}) =>
  request<League>('/leagues', { name, ...rules })
/** Leave a league (not one you made: delete that instead). */
export const leaveLeague = (leagueId: string) => request<{ left: string }>(`/leagues/${leagueId}/leave`, {})
/** League creator only: delete the league for everyone. */
export const deleteLeague = (leagueId: string) => request<{ deleted: string }>(`/leagues/${leagueId}/delete`, {})
/** League creator only: kick another player out of the league. */
export const removeMember = (leagueId: string, userId: string) =>
  request<League>(`/leagues/${leagueId}/members/${userId}/remove`, {})
/** League creator only. */
export const updateLeagueRules = (leagueId: string, rules: LeagueRules) =>
  request<League>(`/leagues/${leagueId}/rules`, rules)
/** Tell the server a shot was fired: starts the sniper cooldown and pauses immunity at this moment. */
export const fireShot = (leagueId: string, requestId: string) =>
  request<FiredShot>(`/leagues/${leagueId}/shots`, { requestId })
/** A small image data URL, or null to remove the photo. */
export const setAvatar = (avatarUrl: string | null) => request<User>('/me/avatar', { avatarUrl })
/**
 * The target challenges a snipe: no hit ('reverse') or no headshot ('no-headshot'); the
 * shooter claims a headshot ('headshot'). The reason is optional.
 */
export const challengeSnipe = (leagueId: string, snipeId: string, kind: Challenge['kind'], reason = '') =>
  request<Snipe>(`/leagues/${leagueId}/snipes/${snipeId}/challenge`, { kind, reason })
/** Vote yes on a challenge (there is no no vote). */
export const voteOnChallenge = (leagueId: string, challengeId: string) =>
  request<Snipe>(`/leagues/${leagueId}/challenges/${challengeId}/vote`, {})
/** How the shot went, and any challenge the shooter sends with it (`reason` explains it). */
export interface ShotClaim {
  /** The app saw a headshot. */
  headshot?: boolean
  /** The app called it a miss: sent as a challenge that it was a hit, which counts once voted yes. */
  missed?: boolean
  /** The shooter says it was a headshot (with a miss, a headshot hit); the bonus comes with a yes vote. */
  claimHeadshot?: boolean
  reason?: string
}

/** requestId makes retries safe: sending the same shot twice records it once. */
export async function submitSnipe(
  leagueId: string,
  targetId: string,
  photoUrl: string | null,
  requestId?: string,
  crosshair?: string,
  { headshot = false, missed = false, claimHeadshot = false, reason }: ShotClaim = {},
): Promise<Snipe> {
  const proof = photoUrl ? await uploadProof(leagueId, photoUrl) : {}
  return request<Snipe>(`/leagues/${leagueId}/snipes`, {
    targetId: Number(targetId), ...proof, requestId, crosshair, headshot, missed, claimHeadshot,
    challengeReason: reason,
  })
}

// Encode each version from the camera source. Never enlarge a small capture.
async function encodePhoto(image: HTMLImageElement, limit: number, attempts: [number, number][]) {
  const canvas = document.createElement('canvas')
  canvas.width = 0
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('Unable to resize photo.')
  try {
    for (const [edge, quality] of attempts) {
      const ratio = Math.min(1, edge / Math.max(image.naturalWidth, image.naturalHeight))
      const width = Math.max(1, Math.round(image.naturalWidth * ratio))
      const height = Math.max(1, Math.round(image.naturalHeight * ratio))
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width
        canvas.height = height
        ctx.imageSmoothingQuality = 'high'
        ctx.drawImage(image, 0, 0, width, height)
      }
      const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', quality))
      if (blob && blob.size <= limit) return blob
    }
    throw new Error('Photo is too large. Please retake it.')
  } finally {
    canvas.width = canvas.height = 0
  }
}

async function photoPair(src: string) {
  const image = new Image()
  image.src = src
  await image.decode()
  // Reuse the original JPEG when it fits instead of losing detail in another JPEG pass.
  const limit = 600 * 1024
  let photo: Blob | undefined
  if (src.startsWith('data:image/jpeg;base64,') && src.length <= limit * 4 / 3 + 23
      && Math.max(image.naturalWidth, image.naturalHeight) <= 1920) {
    const original = await (await fetch(src)).blob()
    if (original.size <= limit) photo = original
  }
  photo ??= await encodePhoto(image, limit, [
    [1920, 0.9], [1920, 0.83], [1600, 0.83], [1280, 0.78], [960, 0.72], [800, 0.6],
  ])
  const thumbnail = await encodePhoto(image, 60 * 1024, [
    [480, 0.8], [480, 0.68], [400, 0.62], [320, 0.55], [256, 0.5],
  ])
  return { photo, thumbnail }
}

function dataUrl(blob: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as string)
    reader.onerror = () => reject(new Error('Unable to read photo.'))
    reader.readAsDataURL(blob)
  })
}

type Ticket = { uploadUrl: string; thumbnailUploadUrl: string; uploadId: string } | { uploadUrl: null }

async function putPhoto(url: string, photo: Blob) {
  const result = await fetch(url, {
    method: 'PUT', body: photo, credentials: 'omit', redirect: 'error',
    headers: { 'Content-Type': 'image/jpeg', 'If-None-Match': '*' },
  })
  if (!result.ok) throw new Error('Photo upload failed. Please try again.')
}

async function uploadProof(leagueId: string, src: string) {
  const { photo, thumbnail } = await photoPair(src)
  const ticket = await request<Ticket>(`/leagues/${leagueId}/uploads`, {
    size: photo.size, thumbnailSize: thumbnail.size,
  })
  if (ticket.uploadUrl === null) {
    return { photoUrl: await dataUrl(photo), thumbnailUrl: await dataUrl(thumbnail) }
  }
  await Promise.all([putPhoto(ticket.uploadUrl, photo), putPhoto(ticket.thumbnailUploadUrl, thumbnail)])
  return { uploadId: ticket.uploadId }
}
