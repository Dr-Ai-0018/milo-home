<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type {
  AutonomousAttempt,
  AutonomousFilePage,
  AutonomousPublication,
  AutonomousReceipt,
  AutonomousStopReceipt,
} from '../../api/activities'
import { observedClockLabel } from '../../utils/activities'
import {
  collapseRedundantPublications,
  describeAttemptStatus,
  describePublication,
  describeReceiptChoice,
} from '../../utils/activityAttempt'
import { stampTime } from '../../utils/time'
import HandNote from '../ink/HandNote.vue'
import ActivityFilesSection from './ActivityFilesSection.vue'
import '../../styles/activity-attempt.css'

const props = defineProps<{
  attempt: AutonomousAttempt
  nowSeconds: number
  receipt: AutonomousReceipt | null
  receiptLoading: boolean
  receiptProblem: string
  filesPage: AutonomousFilePage | null
  filesLoading: boolean
  filesProblem: string
  publications: AutonomousPublication[] | null
  publicationsLoading: boolean
  publicationsProblem: string
  stopBusy: boolean
  stopReceipt: AutonomousStopReceipt | null
  stopProblem: string
  stopPending: boolean
}>()

const emit = defineEmits<{
  retryReceipt: [event: MouseEvent]
  retryFiles: [event: MouseEvent]
  retryPublications: [event: MouseEvent]
  stop: [event: MouseEvent]
}>()

const confirmingStop = ref(false)
const stopAskEl = ref<HTMLButtonElement | null>(null)
const stopCancelEl = ref<HTMLButtonElement | null>(null)
const stopConfirmEl = ref<HTMLElement | null>(null)

const attemptInfo = computed(() =>
  describeAttemptStatus(props.attempt, props.nowSeconds, props.stopReceipt),
)
const receiptInfo = computed(() =>
  props.receipt?.state === 'available' ? describeReceiptChoice(props.receipt) : null,
)
const visiblePublications = computed(() => collapseRedundantPublications(props.publications))

watch(
  () => [props.attempt.id, attemptInfo.value.canStop, props.stopPending],
  async ([attemptId, canStop, pending], [previousAttemptId]) => {
    if (!confirmingStop.value) return
    if (attemptId === previousAttemptId && canStop && !pending) return
    const focusedInside = !!stopConfirmEl.value?.contains(document.activeElement)
    confirmingStop.value = false
    if (!focusedInside) return
    await nextTick()
    if (document.activeElement === document.body) {
      document.getElementById('attempt-panel-heading')?.focus({ preventScroll: true })
    }
  },
)

async function openStopConfirm() {
  if (props.stopBusy) return
  confirmingStop.value = true
  await nextTick()
  stopCancelEl.value?.focus({ preventScroll: true })
}

async function cancelStopConfirm() {
  if (props.stopBusy) return
  confirmingStop.value = false
  await nextTick()
  stopAskEl.value?.focus({ preventScroll: true })
}
</script>

<template>
  <section
    class="attempt-panel"
    aria-labelledby="attempt-panel-heading"
  >
    <header class="attempt-panel-head">
      <div class="attempt-panel-meta">
        <span class="attempt-seq">第 {{ attempt.sequence }} 次尝试</span>
        <span aria-hidden="true">·</span>
        <span
          class="attempt-state-label"
          :class="`is-${attemptInfo.tone}`"
          >{{ attemptInfo.label }}</span
        >
        <span aria-hidden="true">·</span>
        <span>{{ observedClockLabel(attempt.observed_at) }}</span>
      </div>
      <p
        class="attempt-state-detail"
        :class="{ 'is-warn': attemptInfo.tone === 'warn' }"
      >
        {{ attemptInfo.detail }}
      </p>
      <div
        v-if="stopPending"
        class="attempt-stop-bar"
      >
        <button
          type="button"
          class="text-button attempt-stop-btn"
          :aria-disabled="stopBusy"
          :aria-busy="stopBusy"
          @click="!stopBusy && emit('stop', $event)"
        >
          {{ stopBusy ? '正在核对停止请求…' : '核对停止请求' }}
        </button>
        <span class="attempt-stop-hint">仅停下正在进行的这一轮，已发生的改动会保留。</span>
      </div>
      <div
        v-else-if="attemptInfo.canStop && !confirmingStop"
        class="attempt-stop-bar"
      >
        <button
          ref="stopAskEl"
          type="button"
          class="text-button attempt-stop-btn"
          :aria-disabled="stopBusy"
          @click="openStopConfirm"
        >
          停下这一次
        </button>
        <span class="attempt-stop-hint">仅停下正在进行的这一轮，已发生的改动会保留。</span>
      </div>
      <div
        v-else-if="attemptInfo.canStop && confirmingStop"
        ref="stopConfirmEl"
        class="attempt-stop-confirm"
        role="region"
        aria-label="确认停下这一轮"
      >
        <p class="attempt-stop-confirm-note">
          只停下正在进行的这一轮，已经做完的部分不会撤销，确定停下吗？
        </p>
        <div class="attempt-stop-confirm-actions">
          <button
            type="button"
            class="text-button attempt-stop-confirm-yes"
            :aria-disabled="stopBusy"
            :aria-busy="stopBusy"
            @click="!stopBusy && emit('stop', $event)"
          >
            {{ stopBusy ? '正在核对停止请求…' : '确定停下' }}
          </button>
          <button
            ref="stopCancelEl"
            type="button"
            class="text-button attempt-stop-confirm-cancel"
            :aria-disabled="stopBusy"
            @click="cancelStopConfirm"
          >
            先不停
          </button>
        </div>
      </div>
      <p
        v-if="stopReceipt"
        class="attempt-inline-note"
        role="status"
      >
        <template v-if="stopReceipt.state === 'confirmed'">
          已确认停下（{{
            stampTime(stopReceipt.confirmed_at ?? stopReceipt.requested_at)
          }}），已发生的改动会保留。
        </template>
        <template v-else>
          已递出停止请求（{{
            stampTime(stopReceipt.requested_at)
          }}），正在等待确认停稳，尚未当作已结束。
        </template>
      </p>
      <p
        v-if="stopProblem"
        class="attempt-inline-note is-warn"
        role="alert"
      >
        {{ stopProblem }}
      </p>
    </header>

    <div class="attempt-section">
      <h3
        id="attempt-panel-heading"
        class="attempt-section-title"
        tabindex="-1"
      >
        这次的决定与回执
      </h3>
      <div
        v-if="receiptProblem"
        class="attempt-section-alert"
        role="alert"
      >
        <p>{{ receiptProblem }}</p>
        <button
          type="button"
          class="text-button"
          :aria-disabled="receiptLoading"
          :aria-busy="receiptLoading"
          @click="!receiptLoading && emit('retryReceipt', $event)"
        >
          {{ receiptLoading ? '正在重试…' : '重新读取回执' }}
        </button>
      </div>
      <p
        v-if="receiptLoading && !receipt"
        class="attempt-muted"
        role="status"
      >
        正在读取回执…
      </p>
      <template v-else-if="receipt?.state === 'available' && receiptInfo">
        <div class="receipt-choice-row">
          <strong class="receipt-choice-badge">{{ receiptInfo.badge }}</strong>
          <HandNote
            v-if="receiptInfo.aside && receiptInfo.asideHand"
            size="sm"
            class="receipt-hand-aside"
            >{{ receiptInfo.aside }}</HandNote
          >
          <span
            v-else-if="receiptInfo.aside"
            class="receipt-note-aside"
            >{{ receiptInfo.aside }}</span
          >
        </div>
        <p class="receipt-body">{{ receipt.text }}</p>
        <p
          v-if="receiptInfo.goalLine || receiptInfo.nextLine"
          class="receipt-followup"
        >
          {{ [receiptInfo.goalLine, receiptInfo.nextLine].filter(Boolean).join(' ') }}
        </p>
      </template>
      <p
        v-else-if="receipt?.state === 'pending'"
        class="attempt-muted"
      >
        这一轮还没有留下最终回执。
      </p>
      <p
        v-else-if="!receiptProblem"
        class="attempt-muted"
      >
        这次尝试没有可读取的回执记录。
      </p>
    </div>

    <ActivityFilesSection
      :attempt-id="attempt.id"
      :attempt-sequence="attempt.sequence"
      :files-page="filesPage"
      :files-loading="filesLoading"
      :files-problem="filesProblem"
      @retry="(event) => emit('retryFiles', event)"
    />

    <div class="attempt-section">
      <h3
        id="activity-publications-heading"
        class="attempt-section-title"
        tabindex="-1"
      >
        草稿与公开情况
      </h3>
      <div
        v-if="publicationsProblem"
        class="attempt-section-alert"
        role="alert"
      >
        <p>{{ publicationsProblem }}</p>
        <button
          type="button"
          class="text-button"
          :aria-disabled="publicationsLoading"
          :aria-busy="publicationsLoading"
          @click="!publicationsLoading && emit('retryPublications', $event)"
        >
          {{ publicationsLoading ? '正在重试…' : '重新读取公开关联' }}
        </button>
      </div>
      <p
        v-if="publicationsLoading && publications === null"
        class="attempt-muted"
        role="status"
      >
        正在读取公开关联…
      </p>
      <ul
        v-else-if="visiblePublications.length"
        class="publication-list"
      >
        <li
          v-for="pub in visiblePublications"
          :key="pub.action_id"
          class="publication-row"
        >
          <span
            class="publication-tag"
            :class="{
              'is-published': describePublication(pub).isPublishedStamp,
              'is-warn': describePublication(pub).isWarn,
            }"
            >{{ describePublication(pub).stateLabel }}</span
          >
          <span class="publication-note">{{ describePublication(pub).note }}</span>
          <RouterLink
            v-if="describePublication(pub).publicRoute"
            class="publication-link"
            :to="describePublication(pub).publicRoute!"
            >查看公开页 →</RouterLink
          >
        </li>
      </ul>
      <p
        v-else-if="!publicationsProblem"
        class="attempt-muted"
      >
        这次没有生成公开近况或公开作品；成果默认留在私密记录里。
      </p>
    </div>
  </section>
</template>
