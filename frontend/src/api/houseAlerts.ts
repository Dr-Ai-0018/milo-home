import type { components } from './schema'
import { request } from './client'

export type HouseAlert = components['schemas']['AlertEventView']
export type HouseAlertPage = components['schemas']['AlertEventPage']
export type HouseOperation = components['schemas']['OperationView']
export type HouseOperationPage = components['schemas']['OperationPage']

export const houseAlerts = {
  target: (signal: AbortSignal) =>
    request<components['schemas']['AlertConversationView']>('/house-alerts/conversation', signal),
  events: (conversation: string, before: number | null, signal: AbortSignal) => {
    const query = new URLSearchParams({ limit: '30' })
    if (before !== null) query.set('before', String(before))
    return request<HouseAlertPage>(
      `/conversations/${encodeURIComponent(conversation)}/alerts?${query}`,
      signal,
    )
  },
  operations: (conversation: string, before: number | null, signal: AbortSignal) => {
    const query = new URLSearchParams({ limit: '30' })
    if (before !== null) query.set('before', String(before))
    return request<HouseOperationPage>(
      `/conversations/${encodeURIComponent(conversation)}/operations?${query}`,
      signal,
    )
  },
}
