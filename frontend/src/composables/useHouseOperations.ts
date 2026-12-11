import { onBeforeUnmount, ref, watch } from 'vue'
import { ApiFailure, explain } from '../api/client'
import { houseAlerts, type HouseOperation } from '../api/houseAlerts'
import { usePrivateScope } from './usePrivateScope'
import { usePrivateSession } from './usePrivateSession'

export function useHouseOperations(conversation: () => string) {
  const session = usePrivateSession()
  const scope = usePrivateScope(conversation)
  const records = ref<HouseOperation[]>([])
  const cursor = ref<number | null>(null)
  const more = ref(false)
  const loading = ref(false)
  const loaded = ref(false)
  const problem = ref('')
  let request: AbortController | null = null

  async function read(earlier = false) {
    if (loading.value || (earlier && !more.value)) return false
    const active = scope.capture()
    const controller = new AbortController()
    request = controller
    loading.value = true
    problem.value = ''
    try {
      const page = await houseAlerts.operations(
        conversation(),
        earlier ? cursor.value : null,
        AbortSignal.any([session.signal(), controller.signal]),
      )
      if (!active()) return false
      const combined = earlier ? [...records.value, ...page.records] : page.records
      records.value = [...new Map(combined.map((record) => [record.sequence, record])).values()]
      cursor.value = page.next_before
      more.value = page.has_more
      loaded.value = true
      return true
    } catch (error) {
      if (!active() || controller.signal.aborted) return false
      if (error instanceof ApiFailure && error.status === 401) session.fail(error)
      problem.value = explain(error)
      return false
    } finally {
      if (active()) loading.value = false
    }
  }

  watch(
    [conversation, () => session.user.value?.id],
    () => {
      request?.abort()
      records.value = []
      cursor.value = null
      more.value = false
      loaded.value = false
      loading.value = false
      problem.value = ''
      if (session.user.value) void read()
    },
    { immediate: true, flush: 'sync' },
  )
  onBeforeUnmount(() => request?.abort())
  return {
    records,
    more,
    loading,
    loaded,
    problem,
    read,
    current: scope.capture,
  }
}
