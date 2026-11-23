<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import InkScribble from './components/ink/InkScribble.vue'
import { usePrivateSession } from './composables/usePrivateSession'

// 主题预览只在开发环境加载，生产构建不包含它。
const InkPreviewSwitcher = import.meta.env.DEV
  ? defineAsyncComponent(() => import('./components/ink/InkPreviewSwitcher.vue'))
  : null

// 严格按路径边界标为当前，避免 /works 误标 /work。
const route = useRoute()
const isWorksRoute = computed(() => route.path === '/works' || route.path.startsWith('/works/'))
const isWorkRoute = computed(() => route.path === '/work' || route.path.startsWith('/work/'))
const isActivitiesRoute = computed(
  () => route.path === '/activities' || route.path.startsWith('/activities/'),
)
const isLettersRoute = computed(
  () => route.path === '/letters' || route.path.startsWith('/letters/'),
)

const { knownIdentity, identityState, activityAccess, homeAccess, refreshHomeAccess } =
  usePrivateSession()

const showAccountStrip = computed(
  () => identityState.value === 'signed-in' && knownIdentity.value !== null,
)
const accountName = computed(
  () => knownIdentity.value?.display_name || knownIdentity.value?.handle || '',
)

function isPublicRoute(path: string | undefined) {
  return (
    path === '/' ||
    path === '/notes' ||
    path === '/notes/:id' ||
    path === '/works' ||
    path === '/works/:id'
  )
}

// 公开页没有私密登录门；顶栏只确认登录与独立权限（活动资格与交办权限分开判定），不预读书信。
watch(
  () => route.matched[0]?.path,
  (path) => {
    if (isPublicRoute(path)) void refreshHomeAccess()
  },
  { immediate: true },
)

function recheckVisiblePage() {
  if (!document.hidden && isPublicRoute(route.matched[0]?.path)) void refreshHomeAccess()
}

onMounted(() => document.addEventListener('visibilitychange', recheckVisiblePage))
onBeforeUnmount(() => document.removeEventListener('visibilitychange', recheckVisiblePage))

function skipToContent() {
  const content = document.querySelector<HTMLElement>('#main-content')
  content?.focus()
  content?.scrollIntoView()
}

// 换页后把焦点交给正文，但不滚动：滚到哪里由路由的位置记忆和各页自己决定。
useRouter().afterEach(async () => {
  await nextTick()
  document.querySelector<HTMLElement>('#main-content')?.focus({ preventScroll: true })
})
</script>

<template>
  <a
    class="skip-link"
    href="#main-content"
    @click.prevent="skipToContent"
    >跳到正文</a
  >
  <div class="site-shell">
    <header class="site-header">
      <RouterLink
        class="wordmark overprint"
        to="/"
        aria-label="米洛在家，首页"
        >米洛在家</RouterLink
      >
      <div class="site-header-links">
        <nav
          class="site-nav"
          aria-label="主要导航"
        >
          <RouterLink
            to="/"
            exact-active-class="is-current"
            ><InkScribble>来坐坐</InkScribble></RouterLink
          >
          <RouterLink
            to="/works"
            :class="{ 'is-current': isWorksRoute }"
            :aria-current="isWorksRoute ? 'page' : undefined"
            ><InkScribble>作品</InkScribble></RouterLink
          >
          <RouterLink
            to="/letters"
            :class="{ 'is-current': isLettersRoute }"
            :aria-current="isLettersRoute ? 'page' : undefined"
            ><InkScribble>书信</InkScribble></RouterLink
          >
          <RouterLink
            to="/chat"
            active-class="is-current"
            ><InkScribble>传纸条</InkScribble></RouterLink
          >
        </nav>
        <!-- 纯文字轻量账号签（seq260 裁决）：仅登录后显示，不占公开导航、不做下拉浮层。 -->
        <div
          v-if="showAccountStrip"
          class="account-strip"
          role="navigation"
          aria-label="已登录账号入口"
        >
          <span class="account-strip-name">{{ accountName }}</span>
          <template v-if="activityAccess === 'granted'">
            <span
              class="account-strip-dot"
              aria-hidden="true"
              >·</span
            >
            <RouterLink
              to="/activities"
              class="account-strip-link"
              :class="{ 'is-current': isActivitiesRoute }"
              :aria-current="isActivitiesRoute ? 'page' : undefined"
              >手边的事</RouterLink
            >
          </template>
          <template v-if="homeAccess === 'granted'">
            <span
              class="account-strip-dot"
              aria-hidden="true"
              >·</span
            >
            <RouterLink
              to="/work"
              class="account-strip-link"
              :class="{ 'is-current': isWorkRoute }"
              :aria-current="isWorkRoute ? 'page' : undefined"
              >交办</RouterLink
            >
          </template>
        </div>
      </div>
    </header>
    <main
      id="main-content"
      tabindex="-1"
    >
      <RouterView />
    </main>
    <footer class="site-footer">
      <span>米洛的小家 · 慢慢添，认真住。</span>
      <span>时间都按北京时间</span>
    </footer>
  </div>
  <component
    :is="InkPreviewSwitcher"
    v-if="InkPreviewSwitcher"
  />
</template>
