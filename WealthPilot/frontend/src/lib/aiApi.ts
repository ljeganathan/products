import { api } from './api'

export interface AiStatus {
  configured: boolean; enabled: boolean; opted_in: boolean; provider: string | null; model: string | null
  consent: { at: string | null; by: string | null; version: string | null } | null
  calls_today: number; daily_limit: number; never_sent: string[]; disclaimer: string
}
export interface Observation { title: string; detail: string; tone: 'positive' | 'watch' | 'neutral' }
export interface AiResult {
  id: string; feature: 'INSIGHTS' | 'QUESTION'; created_at: string; model: string; cached: boolean; status: 'OK' | 'ERROR'; error_code: string | null
  text: string | null; question: string | null; names: Record<string, string>; tokens: { prompt: number | null; completion: number | null }
  insights: { headline: string; observations: Observation[]; questions_for_adviser: string[] } | null; disclaimer: string
}
export interface AiPreview { payload: Record<string, unknown>; names: Record<string, string>; never_sent: string[]; disclaimer: string }

export const getAiStatus = async () => (await api.get<AiStatus>('/ai/status')).data
export const setAiEnabled = async (enabled: boolean) => (await api.put<AiStatus>('/ai/settings', { enabled })).data
export const getAiPreview = async () => (await api.get<AiPreview>('/ai/preview')).data
export const runInsights = async (refresh: boolean) => (await api.post<AiResult>('/ai/insights', { refresh })).data
export const askAi = async (question: string) => (await api.post<AiResult>('/ai/ask', { question })).data
export const getAiHistory = async () => (await api.get<{ items: AiResult[] }>('/ai/history', { params: { limit: 100 } })).data.items

/** The model only ever saw "Member 1" / "Goal 2". Put the real names back for reading on this computer. */
export function withNames(text: string, names: Record<string, string>): string {
  const keys = Object.keys(names).sort((a, b) => b.length - a.length)
  return keys.reduce((t, k) => t.replace(new RegExp(`\\b${k}\\b`, 'g'), names[k]), text)
}
