import { ref } from 'vue'
import {
  activitiesApi,
  type AutonomousAttempt,
  type AutonomousStopReceipt,
} from '../api/activities'
import { ApiFailure, explain } from '../api/client'
import { usePrivateSession } from './usePrivateSession'

// Keep the original operation through lost responses, revision changes and 202 confirmation.
export function createActivityStop(afterReceipt: () => Promise<void>) {
  const session = usePrivateSession()
  const busy = ref(false)
  const receipt = ref<AutonomousStopReceipt | null>(null)
  const problem = ref('')
  const pending = ref(false)
  let operation: { attemptId: string; revision: number; key: string } | null = null
  let epoch = 0

  function reset() {
    epoch += 1
    operation = null
    busy.value = false
    receipt.value = null
    problem.value = ''
    pending.value = false
  }

  async function run(attempt: AutonomousAttempt) {
    if (busy.value) return
    const own = session.activitySignal()
    const version = epoch
    const active = () => !own.aborted && version === epoch
    if (!operation || operation.attemptId !== attempt.id) {
      operation = { attemptId: attempt.id, revision: attempt.revision, key: crypto.randomUUID() }
    }
    const request = operation
    busy.value = true
    pending.value = true
    problem.value = ''
    try {
      const result = await activitiesApi.stopAttempt(
        request.attemptId,
        { expected_revision: request.revision },
        request.key,
        own,
      )
      if (!active()) return
      receipt.value = result
      if (result.state === 'confirmed') {
        operation = null
        pending.value = false
      }
      // The stop receipt confirms process facts; GET remains the authority on business state.
      await afterReceipt()
    } catch (error) {
      if (!active() || session.failActivity(error, own)) return
      if (error instanceof ApiFailure && error.status >= 400 && error.status < 500) {
        operation = null
        pending.value = false
      }
      problem.value = explain(error)
    } finally {
      if (active()) busy.value = false
    }
  }

  return { busy, receipt, problem, pending, run, reset }
}
