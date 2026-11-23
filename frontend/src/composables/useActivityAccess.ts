import { computed, ref } from 'vue'
import { ApiFailure, type User } from '../api/client'
import { createObservationClock, isObservationFresh } from '../utils/observation'

// Activity revocation invalidates activity requests, leaving letters and chat signed in.
export function createActivityAccess(
  identity: () => User | null,
  identityState: () => string,
  privateSignal: () => AbortSignal,
  unauthorized: (error: unknown) => void,
) {
  const clock = createObservationClock(() => [identity()?.activity_access])
  const revoked = ref(false)
  let controller = new AbortController()
  let revision = 0

  function invalidate() {
    revision += 1
    controller.abort()
    controller = new AbortController()
  }

  function reset() {
    invalidate()
    revoked.value = false
    clock.reset()
  }

  function observe(user: User, ticket: number) {
    if (ticket === revision) {
      revoked.value = false
      if (user.activity_access?.state === 'denied') invalidate()
    }
    clock.observe()
  }

  function fail(error: unknown, own: AbortSignal) {
    if (own.aborted) return true
    if (error instanceof ApiFailure && error.status === 403) {
      invalidate()
      revoked.value = true
      return true
    }
    if (error instanceof ApiFailure && error.status === 401) {
      unauthorized(error)
      return true
    }
    return false
  }

  const access = computed(() => {
    if (identityState() !== 'signed-in') return identityState()
    if (revoked.value) return 'denied'
    const value = identity()?.activity_access
    return !isObservationFresh(value, clock.now.value) ? 'unknown' : value!.state
  })

  return {
    access,
    reset,
    observe,
    fail,
    capture: () => revision,
    signal: () => AbortSignal.any([privateSignal(), controller.signal]),
  }
}
