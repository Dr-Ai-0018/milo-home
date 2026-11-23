import { nextTick } from 'vue'

// A disappearing action hands focus to its own heading, only if the reader stayed on it.
export async function keepActionFocus(
  event: Event,
  action: () => Promise<unknown>,
  fallbackId: string,
) {
  const trigger = event.currentTarget
  const route = location.hash
  const owned = trigger instanceof HTMLElement && document.activeElement === trigger
  await action()
  await nextTick()
  if (
    owned &&
    trigger instanceof HTMLElement &&
    !trigger.isConnected &&
    location.hash === route &&
    document.activeElement === document.body
  ) {
    ;(document.getElementById(fallbackId) ?? document.getElementById('main-content'))?.focus({
      preventScroll: true,
    })
  }
}
