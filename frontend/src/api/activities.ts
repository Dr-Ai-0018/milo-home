import type { components } from './schema'
import { request } from './client'
import { downloadApiFile } from './download'

export type AutonomousAccess = components['schemas']['AutonomousAccessView']
export type AutonomousOverview = components['schemas']['AutonomousOverview']
export type AutonomousPolicy = components['schemas']['AutonomousPolicyView']
export type AutonomousPublicationPolicy = components['schemas']['AutonomousPublicationPolicy']
export type AutonomousService = components['schemas']['AutonomousServiceView']
export type AutonomousReadiness = components['schemas']['AutonomousReadiness']
export type AutonomousOpportunity = components['schemas']['AutonomousOpportunityView']
export type AutonomousAttempt = components['schemas']['AutonomousAttemptView']
export type AutonomousActivity = components['schemas']['AutonomousActivityView']
export type AutonomousActivityDetail = components['schemas']['AutonomousActivityDetail']
export type AutonomousActivityPage = components['schemas']['AutonomousActivityPage']
export type AutonomousAttemptPage = components['schemas']['AutonomousAttemptPage']
export type AutonomousControlInput = components['schemas']['AutonomousControlInput']
export type AutonomousControlReceipt = components['schemas']['AutonomousControlReceipt']
export type AutonomousStopInput = components['schemas']['AutonomousStopInput']
export type AutonomousStopReceipt = components['schemas']['AutonomousStopReceipt']
export type AutonomousReceipt = components['schemas']['AutonomousReceiptView']
export type AutonomousFile = components['schemas']['AutonomousFileView']
export type AutonomousFilePage = components['schemas']['AutonomousFilePage']
export type AutonomousArchiveInput = components['schemas']['AutonomousArchiveInput']
export type AutonomousPublication = components['schemas']['AutonomousPublicationView']
export type AutonomousPublicationPage = components['schemas']['AutonomousPublicationPage']

export interface AutonomousStopResult {
  status: number
  receipt: AutonomousStopReceipt
}

export const activitiesApi = {
  overview: (signal: AbortSignal) => request<AutonomousOverview>('/activities/overview', signal),
  activities: (limit: number, before: number | null, signal: AbortSignal) => {
    const query = new URLSearchParams({ limit: String(limit) })
    if (before !== null) query.set('before', String(before))
    return request<AutonomousActivityPage>(`/activities?${query.toString()}`, signal)
  },
  control: (body: AutonomousControlInput, key: string, signal: AbortSignal) =>
    request<AutonomousControlReceipt>('/activities/control', signal, body, key),
  activity: (activityId: string, signal: AbortSignal) =>
    request<AutonomousActivityDetail>(`/activities/${encodeURIComponent(activityId)}`, signal),
  attempts: (activityId: string, limit: number, before: number | null, signal: AbortSignal) => {
    const query = new URLSearchParams({ limit: String(limit) })
    if (before !== null) query.set('before', String(before))
    return request<AutonomousAttemptPage>(
      `/activities/${encodeURIComponent(activityId)}/attempts?${query.toString()}`,
      signal,
    )
  },
  attempt: (attemptId: string, signal: AbortSignal) =>
    request<AutonomousAttempt>(`/activity-attempts/${encodeURIComponent(attemptId)}`, signal),
  stopAttempt: (attemptId: string, body: AutonomousStopInput, key: string, signal: AbortSignal) =>
    request<AutonomousStopReceipt>(
      `/activity-attempts/${encodeURIComponent(attemptId)}/stop`,
      signal,
      body,
      key,
    ),
  receipt: (attemptId: string, signal: AbortSignal) =>
    request<AutonomousReceipt>(
      `/activity-attempts/${encodeURIComponent(attemptId)}/receipt`,
      signal,
    ),
  files: (attemptId: string, signal: AbortSignal) =>
    request<AutonomousFilePage>(
      `/activity-attempts/${encodeURIComponent(attemptId)}/files`,
      signal,
    ),
  downloadFile: (attemptId: string, fileId: string, fallbackName: string, signal: AbortSignal) =>
    downloadApiFile(
      `/activity-attempts/${encodeURIComponent(attemptId)}/files/${encodeURIComponent(fileId)}/download`,
      signal,
      fallbackName,
      'application/octet-stream',
    ),
  downloadArchive: (
    attemptId: string,
    fileIds: AutonomousArchiveInput['file_ids'],
    fallbackName: string,
    signal: AbortSignal,
  ) =>
    downloadApiFile(
      `/activity-attempts/${encodeURIComponent(attemptId)}/files/archive`,
      signal,
      fallbackName,
      'application/zip',
      { file_ids: fileIds },
    ),
  publications: (attemptId: string, signal: AbortSignal) =>
    request<AutonomousPublicationPage>(
      `/activity-attempts/${encodeURIComponent(attemptId)}/publications`,
      signal,
    ),
}
