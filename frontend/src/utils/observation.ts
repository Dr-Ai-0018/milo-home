import { ref } from 'vue'

export interface TimedObservation {
  observed_at: number
  expires_at: number
}

export function observationRemainingMs(
  observation: TimedObservation | null | undefined,
  nowSeconds: number,
): number {
  if (
    !observation ||
    typeof observation.observed_at !== 'number' ||
    typeof observation.expires_at !== 'number' ||
    observation.expires_at <= observation.observed_at ||
    nowSeconds < observation.observed_at ||
    nowSeconds >= observation.expires_at
  )
    return 0
  return Math.max(0, observation.expires_at - nowSeconds) * 1000
}

export function isObservationFresh(
  observation: TimedObservation | null | undefined,
  nowSeconds: number,
): boolean {
  return observationRemainingMs(observation, nowSeconds) > 0
}

// One local clock, independently expiring each received observation; never polls the server.
export function createObservationClock(
  observations: () => (TimedObservation | null | undefined)[],
) {
  const now = ref(Date.now() / 1000)
  let receivedAt: number | null = null
  let receivedClock = 0
  let timer: ReturnType<typeof setTimeout> | null = null

  function clearTimer() {
    if (timer !== null) clearTimeout(timer)
    timer = null
  }

  function arm() {
    clearTimer()
    const wall = Date.now() / 1000
    now.value =
      receivedAt === null || wall < receivedClock
        ? wall
        : Math.max(wall, receivedClock + (performance.now() - receivedAt) / 1000)
    const waits = observations()
      .map((value) => observationRemainingMs(value, now.value))
      .filter((ms) => ms > 0)
    if (waits.length) timer = setTimeout(arm, Math.ceil(Math.min(...waits, 86400000)))
  }

  function observe() {
    receivedAt = performance.now()
    receivedClock = Date.now() / 1000
    arm()
  }

  function reset() {
    clearTimer()
    receivedAt = null
    now.value = Date.now() / 1000
  }

  return { now, observe, reset }
}
