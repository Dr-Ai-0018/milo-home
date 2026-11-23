<script setup lang="ts">
import { computed, watch } from 'vue'
import { useRoute } from 'vue-router'
import PrivateGate from '../components/PrivateGate.vue'
import ActivityAttemptPanel from '../components/activities/ActivityAttemptPanel.vue'
import { useActivityDetail } from '../composables/useActivityDetail'
import { usePrivateSession } from '../composables/usePrivateSession'
import { activityStateLabel, describeOpportunity } from '../utils/activities'
import { describeAttemptStatus } from '../utils/activityAttempt'
import { keepActionFocus } from '../utils/interactionFocus'
import { dayLabel, stampTime } from '../utils/time'
import '../styles/activities.css'

const route = useRoute()
const session = usePrivateSession()
const activityId = computed(() =>
  typeof route.params.id === 'string' && route.params.id ? route.params.id : null,
)

const {
  detail,
  attempts,
  hasMoreAttempts,
  selectedAttemptId,
  selectedAttempt,
  loading,
  loadingOlderAttempts,
  notFound,
  forbidden,
  problem,
  attemptsProblem,
  receipt,
  receiptLoading,
  receiptProblem,
  filesPage,
  filesLoading,
  filesProblem,
  publications,
  publicationsLoading,
  publicationsProblem,
  stopBusy,
  stopReceipt,
  stopProblem,
  stopPending,
  clockNow,
  load,
  reload,
  selectAttempt,
  loadOlderAttempts,
  retryReceipt,
  retryFiles,
  retryPublications,
  stopSelectedAttempt,
  reset,
} = useActivityDetail(() => activityId.value)

const nextOppLine = computed(() => describeOpportunity(detail.value?.next_opportunity))

watch(
  [activityId, () => session.user.value?.id],
  async ([id, userId]) => {
    reset()
    if (!id || !userId) return
    await load()
  },
  { immediate: true },
)
</script>

<template>
  <div class="activities-page">
    <div class="activities-back-row">
      <RouterLink
        class="activities-back-link"
        to="/activities"
        >← 回到手边的事</RouterLink
      >
    </div>

    <PrivateGate
      below
      @reload="reload"
    >
      <p
        v-if="loading && !detail"
        class="activities-state-note"
        role="status"
      >
        正在翻这件事的记录…
      </p>

      <div
        v-else-if="forbidden"
        class="activities-state-note"
        role="status"
      >
        这个账号没有查看这件事的权限。
      </div>

      <div
        v-else-if="notFound"
        class="activities-state-note"
        role="status"
      >
        没有找到这件事的记录，它可能已不可访问。
      </div>

      <div
        v-else-if="problem && !detail"
        class="activities-alert"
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
          {{ loading ? '正在重试…' : '重新读取' }}
        </button>
      </div>

      <template v-else-if="detail">
        <div
          v-if="problem"
          class="activities-inline-alert"
          role="alert"
        >
          <p>这次没能核对最新记录（{{ problem }}），下方保留上次读到的内容。</p>
          <button
            type="button"
            class="text-button"
            :aria-disabled="loading"
            :aria-busy="loading"
            @click="!loading && keepActionFocus($event, reload, 'private-title')"
          >
            再看一眼
          </button>
        </div>
        <!-- 一、自选的事本身 -->
        <header class="activity-detail-head">
          <div class="activity-detail-meta">
            <span class="activity-row-state">{{ activityStateLabel(detail.state) }}</span>
            <span>记于 {{ dayLabel(detail.created_at) }}</span>
            <span>更新于 {{ stampTime(detail.updated_at) }}</span>
          </div>
          <h1
            id="private-title"
            class="activities-title overprint"
            tabindex="-1"
          >
            {{ detail.title }}
          </h1>
          <p class="activity-detail-description">{{ detail.description }}</p>
          <p
            v-if="nextOppLine"
            class="activity-detail-next"
          >
            {{ nextOppLine }}
          </p>
        </header>

        <!-- 二、当前查看的这次尝试（回执、文件、公开关联各自独立） -->
        <ActivityAttemptPanel
          v-if="selectedAttempt"
          :attempt="selectedAttempt"
          :now-seconds="clockNow"
          :receipt="receipt"
          :receipt-loading="receiptLoading"
          :receipt-problem="receiptProblem"
          :files-page="filesPage"
          :files-loading="filesLoading"
          :files-problem="filesProblem"
          :publications="publications"
          :publications-loading="publicationsLoading"
          :publications-problem="publicationsProblem"
          :stop-busy="stopBusy"
          :stop-receipt="stopReceipt"
          :stop-problem="stopProblem"
          :stop-pending="stopPending"
          @retry-receipt="(event) => keepActionFocus(event, retryReceipt, 'attempt-panel-heading')"
          @retry-files="(event) => keepActionFocus(event, retryFiles, 'activity-files-heading')"
          @retry-publications="
            (event) => keepActionFocus(event, retryPublications, 'activity-publications-heading')
          "
          @stop="(event) => keepActionFocus(event, stopSelectedAttempt, 'attempt-panel-heading')"
        />
        <p
          v-else
          class="activities-empty"
        >
          这件事还没有实际做过一轮；安排到点后才会留下尝试记录。
        </p>

        <!-- 三、尝试历史切换 -->
        <section
          v-if="attempts.length > 1 || attemptsProblem || hasMoreAttempts"
          class="attempts-history"
          aria-labelledby="attempts-history-title"
        >
          <h2
            id="attempts-history-title"
            class="activities-section-heading"
            tabindex="-1"
          >
            各次尝试记录
          </h2>
          <p
            v-if="attemptsProblem"
            class="attempt-inline-note is-warn"
            role="alert"
          >
            {{ attemptsProblem }}
          </p>
          <ul
            v-if="attempts.length"
            class="attempts-list"
          >
            <li
              v-for="item in attempts"
              :key="item.id"
            >
              <button
                type="button"
                class="attempt-history-btn"
                :class="{ 'is-selected': item.id === selectedAttemptId }"
                :aria-current="item.id === selectedAttemptId ? 'true' : undefined"
                @click="selectAttempt(item)"
              >
                <span class="attempt-seq">第 {{ item.sequence }} 次</span>
                <span class="attempt-history-state">{{
                  describeAttemptStatus(item, clockNow).label
                }}</span>
                <span class="attempt-history-time">{{ stampTime(item.created_at) }}</span>
              </button>
            </li>
          </ul>
          <div
            v-if="hasMoreAttempts"
            class="activities-more-row"
          >
            <button
              type="button"
              class="text-button"
              :aria-disabled="loadingOlderAttempts"
              :aria-busy="loadingOlderAttempts"
              @click="keepActionFocus($event, loadOlderAttempts, 'attempts-history-title')"
            >
              {{ loadingOlderAttempts ? '正在翻更早的尝试…' : '更早的尝试' }}
            </button>
          </div>
        </section>
      </template>
    </PrivateGate>
  </div>
</template>
