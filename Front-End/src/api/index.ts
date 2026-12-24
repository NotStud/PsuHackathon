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

// Keep the full camera frame for on-device hit detection only.
async function compressProof(src: string): Promise<Blob> {
  const image = new Image()
  image.src = src
  await image.decode()
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('Unable to resize photo.')
  try {
    for (const [edge, quality] of [[1280, 0.8], [1024, 0.72], [800, 0.62], [640, 0.5]] as const) {
      const ratio = Math.min(1, edge / Math.max(image.naturalWidth, image.naturalHeight))
      canvas.width = Math.max(1, Math.round(image.naturalWidth * ratio))
      canvas.height = Math.max(1, Math.round(image.naturalHeight * ratio))
      ctx.drawImage(image, 0, 0, canvas.width, canvas.height)
      const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', quality))
      if (blob && blob.size <= 256 * 1024) return blob
    }
    throw new Error('Photo is too large. Please retake it.')
  } finally {
    canvas.width = canvas.height = 0
  }
}

type Ticket = { uploadUrl: string; uploadId: string } | { uploadUrl: null }

async function uploadProof(leagueId: string, src: string) {
  const photo = await compressProof(src)
  const ticket = await request<Ticket>(`/leagues/${leagueId}/uploads`, { size: photo.size })
  if (ticket.uploadUrl === null) {
    // Local development without an R2 account.
    const photoUrl = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(reader.result as string)
      reader.onerror = () => reject(new Error('Unable to read photo.'))
      reader.readAsDataURL(photo)
    })
    return { photoUrl }
  }
  // A Blob has a known length. The browser adds the signed Content-Length header.
  const result = await fetch(ticket.uploadUrl, {
    method: 'PUT', body: photo, credentials: 'omit', redirect: 'error',
    headers: { 'Content-Type': 'image/jpeg', 'If-None-Match': '*' },
  })
  if (!result.ok) throw new Error('Photo upload failed. Please try again.')
  return { uploadId: ticket.uploadId }
}
