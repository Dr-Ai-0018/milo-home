<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import PrivateGate from '../components/PrivateGate.vue'
import ActivitiesDayPage from '../components/activities/ActivitiesDayPage.vue'
import ActivitiesPolicyControl from '../components/activities/ActivitiesPolicyControl.vue'
import { useActivitiesOverview } from '../composables/useActivitiesOverview'
import { usePrivateSession } from '../composables/usePrivateSession'
import { useSchedule } from '../composables/useSchedule'
import {
  activityStateLabel,
  describePublicationPolicy,
  describeServiceStatus,
  isObservationFresh,
} from '../utils/activities'
import { isAttemptInFlight } from '../utils/activityDayPage'
import { keepActionFocus } from '../utils/interactionFocus'
import { dayLabel } from '../utils/time'
import '../styles/activities.css'

const session = usePrivateSession()
const { schedule } = useSchedule()
const {
  overview,
  activities,
  accessState,
  loadedOnce,
  loading,
  loadingOlder,
  problem,
  listProblem,
  olderProblem,
  clockNow,
  controlBusy,
  controlNotice,
  controlProblem,
  controlPending,
  stopBusy,
  stopReceipt,
  stopProblem,
  stopPending,
  returnTargetId,
  returningFromDetail,
  hasMore,
  load,
  reload,
  loadOlder,
  setFuturePaused,
  stopCurrentAttempt,
  markOpened,
  clearReturnFlag,
} = useActivitiesOverview()

const listEl = ref<HTMLElement | null>(null)
const listHeadingEl = ref<HTMLElement | null>(null)
const serviceInfo = computed(() =>
  overview.value ? describeServiceStatus(overview.value.service, clockNow.value) : null,
)
const publicationRule = computed(() =>
  overview.value ? describePublicationPolicy(overview.value.policy) : '',
)

async function restoreReturnFocus() {
  if (!returningFromDetail.value) return
  const targetId = returnTargetId.value
  clearReturnFlag()
  await nextTick()
  await nextTick()
  const activeEl = document.activeElement
  if (activeEl && activeEl !== document.body && activeEl.id !== 'main-content') return
  if (targetId) {
    const link = listEl.value?.querySelector<HTMLElement>(
      `[data-activity-id="${CSS.escape(targetId)}"]`,
    )
    if (link) {
      link.focus({ preventScroll: true })
      return
    }
  }
  listHeadingEl.value?.focus({ preventScroll: true })
}

watch(
  () => session.user.value?.id,
  async (id) => {
    if (!id) return
    if (loadedOnce.value && accessState.value === 'ready') {
      const pendingFocus = restoreReturnFocus()
      await load(true)
      await pendingFocus
      return
    }
    await load()
  },
  { immediate: true },
)
</script>

<template>
  <div class="activities-page">
    <header class="activities-header">
      <div class="activities-header-copy">
        <h1
          id="private-title"
          class="activities-title overprint"
          tabindex="-1"
        >
          手边的事
        </h1>
        <p class="activities-sub">
          没有新来信时，米洛在授权范围内自己想做的事、留下的结果，以及选择歇一歇的记录。
        </p>
      </div>
    </header>

    <PrivateGate
      below
      @reload="reload"
    >
      <p
        v-if="loading && !loadedOnce"
        class="activities-state-note"
        role="status"
      >
        正在翻米洛手边的记录…
      </p>

      <div
        v-else-if="accessState === 'forbidden'"
        class="activities-state-note"
        role="status"
      >
        这个账号没有查看米洛手边事务的权限。
      </div>

      <div
        v-else-if="accessState === 'legacy'"
        class="activities-state-note"
        role="status"
      >
        现在这边还没有打开自主活动功能，暂时读不到这部分记录。
      </div>

      <div
        v-else-if="accessState === 'unavailable' && !overview"
        class="activities-alert"
        role="alert"
      >
        <p>{{ problem || '自主活动记录暂时无法读取，请稍后再试。' }}</p>
        <button
          type="button"
          class="text-button"
          :aria-disabled="loading"
          :aria-busy="loading"
          @click="!loading && keepActionFocus($event, reload, 'private-title')"
        >
          {{ loading ? '正在重试…' : '再看一眼' }}
        </button>
      </div>

      <template v-else-if="overview">
        <div
          v-if="problem"
          class="activities-inline-alert"
          role="alert"
        >
          <p>{{ problem }}</p>
          <button
            type="button"
            class="text-button"
            :aria-disabled="loading"
            :aria-busy="loading"
            @click="!loading && keepActionFocus($event, reload, 'private-title')"
          >
            {{ loading ? '正在核对…' : '再看一眼' }}
          </button>
        </div>

        <ActivitiesDayPage
          :overview="overview"
          :activities="activities"
          :schedule="schedule"
          :now-seconds="clockNow"
          :loading="loading"
          :stop-busy="stopBusy"
          :stop-receipt="stopReceipt"
          :stop-problem="stopProblem"
          :stop-pending="stopPending"
          @reload="(event) => keepActionFocus(event, reload, 'activities-now-title')"
          @stop-current="
            (attempt, event) =>
              keepActionFocus(event, () => stopCurrentAttempt(attempt), 'activities-now-title')
          "
          @open-activity="markOpened"
        />

        <ActivitiesPolicyControl
          :policy="overview.policy"
          :has-active-attempt="
            isAttemptInFlight(overview.current_attempt) && isObservationFresh(overview, clockNow)
          "
          :control-busy="controlBusy"
          :control-notice="controlNotice"
          :control-problem="controlProblem"
          :control-pending="controlPending"
          @toggle-pause="
            (action, event) =>
              keepActionFocus(event, () => setFuturePaused(action), 'activities-now-title')
          "
        />

        <section
          class="activities-directory"
          aria-labelledby="activities-list-heading"
        >
          <h2
            id="activities-list-heading"
            ref="listHeadingEl"
            class="activities-section-heading"
            tabindex="-1"
          >
            自选的事
          </h2>

          <div
            v-if="listProblem"
            class="activities-inline-alert"
            role="alert"
          >
            <p>{{ listProblem }}</p>
            <button
              type="button"
              class="text-button"
              :aria-disabled="loading"
              :aria-busy="loading"
              @click="!loading && keepActionFocus($event, reload, 'activities-list-heading')"
            >
              重试读取列表
            </button>
          </div>

          <p
            v-else-if="!activities.length"
            class="activities-empty"
          >
            还没有记下来打算做的事；等有自由选择机会时，米洛会自己决定想做什么，或者先歇着。
          </p>

          <ul
            v-else
            ref="listEl"
            class="activities-list"
          >
            <li
              v-for="item in activities"
              :key="item.id"
              class="activity-item"
            >
              <RouterLink
                class="activity-row-link"
                :data-activity-id="item.id"
                :to="`/activities/${item.id}`"
                @click="markOpened(item.id)"
              >
                <div class="activity-row-top">
                  <span class="activity-row-title">{{ item.title }}</span>
                  <span class="activity-row-state">{{ activityStateLabel(item.state) }}</span>
                </div>
                <p class="activity-row-summary">{{ item.summary }}</p>
                <span class="activity-row-date">更新于 {{ dayLabel(item.updated_at) }}</span>
              </RouterLink>
            </li>
          </ul>

          <div
            v-if="olderProblem"
            class="activities-inline-alert"
            role="alert"
          >
            <p>{{ olderProblem }}</p>
            <button
              type="button"
              class="text-button"
              :aria-disabled="loadingOlder"
              :aria-busy="loadingOlder"
              @click="keepActionFocus($event, loadOlder, 'activities-list-heading')"
            >
              重试加载更早的活动
            </button>
          </div>

          <div
            v-if="hasMore"
            class="activities-more-row"
          >
            <button
              type="button"
              class="text-button"
              :aria-disabled="loadingOlder"
              :aria-busy="loadingOlder"
              @click="keepActionFocus($event, loadOlder, 'activities-list-heading')"
            >
              {{ loadingOlder ? '正在翻更早的记录…' : '更早的活动' }}
            </button>
          </div>
        </section>

        <section
          v-if="serviceInfo"
          class="activities-rules"
          aria-labelledby="activities-rules-heading"
        >
          <h2
            id="activities-rules-heading"
            class="activities-rules-heading"
          >
            这页的规矩
          </h2>
          <dl class="activities-rules-list">
            <div
              v-if="overview.policy?.purpose"
              class="activities-rule-row"
            >
              <dt>能做什么</dt>
              <dd>{{ overview.policy.purpose }}</dd>
            </div>
            <div
              v-if="overview.policy"
              class="activities-rule-row"
            >
              <dt>能发表吗</dt>
              <dd>{{ publicationRule }}</dd>
            </div>
            <div class="activities-rule-row">
              <dt>自主活动</dt>
              <dd>
                <span
                  class="policy-service-state"
                  :class="`is-${serviceInfo.tone}`"
                  >{{ serviceInfo.label }}</span
                >，{{ serviceInfo.note }}
              </dd>
            </div>
          </dl>
        </section>
      </template>
    </PrivateGate>
  </div>
</template>
