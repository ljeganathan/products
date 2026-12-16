import axios from 'axios'

/** Single Axios instance. Money/units arrive as strings and must never be parsed with parseFloat. */
export const api = axios.create({ baseURL: '/api/v1', timeout: 15000, headers: { 'X-WP-Client': 'web' } })

/** When any call comes back "please sign in" (session ended), the app shell is told so it can show the sign-in screen. */
let onUnauthorized: (() => void) | null = null
export const setUnauthorizedHandler = (fn: () => void) => { onUnauthorized = fn }
api.interceptors.response.use((r) => r, (err) => {
  if (err?.response?.status === 401 && err.response.data?.code === 'NOT_AUTHENTICATED') onUnauthorized?.()
  return Promise.reject(err)
})

export interface ReadyStatus {
  status: 'ready' | 'migrations_pending' | 'unavailable'
  database?: string
  postgres_version?: string
  migration_current?: string | null
  migration_expected?: string | null
  migrations_up_to_date?: boolean
}

export async function fetchLiveness() {
  const { data } = await api.get<{ status: string; version: string }>('/health')
  return data
}

export async function fetchReadiness(): Promise<ReadyStatus> {
  // 503 carries a useful body, so don't throw on it
  const { data } = await api.get<ReadyStatus>('/health/ready', { validateStatus: () => true })
  return data
}
