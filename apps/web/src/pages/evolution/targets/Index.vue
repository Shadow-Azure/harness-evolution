<script setup lang="ts">
import type {
  EvolutionTarget,
  EvolutionTargetWrite,
} from "@harness/contracts";
import { ElMessage } from "element-plus/es/components/message/index";
import { ElMessageBox } from "element-plus/es/components/message-box/index";
import { computed, ref } from "vue";

import {
  useEvolutionTargets,
  useEvolutionTargetVersions,
} from "../../../composables/useEvolutionTargets";
import { ApiError } from "../../../api/http";
import { useWorkspaceId } from "../../../composables/useWorkspaceId";
import { workspacePath } from "../../../router/workspace";
import { useAuthStore } from "../../../stores/auth";
import TargetTable from "./components/TargetTable.vue";
import AttributionRuntimeNotice from "./components/AttributionRuntimeNotice.vue";
import { useAttributionSkillPackages } from "../../../composables/useAttributionSkillPackages";
import TargetFormDialog from "./components/TargetFormDialog.vue";
import { targetServerError, type TargetServerError } from "./targetErrors";
import { targetDisplayName, targetMembers } from "./targetMembers";

defineOptions({ name: "TargetConfigPage" });

const auth = useAuthStore();
const workspaceId = useWorkspaceId();
const {
  createTarget,
  data,
  deleteTarget,
  error,
  isPending,
  refetch,
  updateTarget,
} = useEvolutionTargets(workspaceId);

const targets = computed(() => data.value?.items ?? []);
const canWrite = computed(() => auth.user?.role === "admin");
const dialogOpen = ref(false);
const editingTarget = ref<EvolutionTarget | null>(null);
const formError = ref<TargetServerError | null>(null);
const operationError = ref("");
const submitting = ref(false);
const editingTargetId = computed(() => editingTarget.value?.id ?? null);
const skillLibrary = useAttributionSkillPackages(workspaceId);
const runtimeUnavailable = computed(() => skillLibrary.packages.data.value?.runtimeEnabled === false);
const versionsQuery = useEvolutionTargetVersions(workspaceId, editingTargetId);
const versions = computed(() => versionsQuery.data.value?.versions ?? []);
const versionsLoading = computed(
  () => Boolean(editingTargetId.value) && versionsQuery.isFetching.value,
);
const versionsError = computed(
  () => Boolean(editingTargetId.value) && versionsQuery.isError.value,
);

function openCreate(): void {
  if (!canWrite.value) return;
  operationError.value = "";
  editingTarget.value = null;
  formError.value = null;
  dialogOpen.value = true;
}

function openEdit(target: EvolutionTarget): void {
  if (!canWrite.value) return;
  operationError.value = "";
  editingTarget.value = target;
  formError.value = null;
  dialogOpen.value = true;
}

function targetWrite(target: EvolutionTarget): EvolutionTargetWrite {
  return {
    repoUrl: target.repoUrl,
    defaultRef: target.defaultRef,
    validationProjectId: target.validationProjectId,
    testProjectId: target.testProjectId,
    primaryMetricKey: target.primaryMetricKey,
    enabled: target.enabled,
    members: targetMembers(target).map(
      ({ objectType, objectName, subDir, matchByName }) => ({
        objectType,
        objectName,
        subDir,
        matchByName,
      }),
    ),
  };
}

async function removeTarget(target: EvolutionTarget): Promise<void> {
  operationError.value = "";
  try {
    await ElMessageBox.confirm(
      `删除 ${targetDisplayName(target)} 的配置？有进行中 run 时不可删除。`,
      "删除进化对象",
      {
        type: "warning",
        confirmButtonText: "删除",
        cancelButtonText: "取消",
        distinguishCancelAndClose: true,
      },
    );
  } catch {
    return;
  }
  try {
    await deleteTarget(target.id);
    ElMessage.success("进化对象已删除");
  } catch (errorValue) {
    operationError.value =
      errorValue instanceof ApiError && errorValue.code === "TARGET_IN_USE"
        ? "该对象有进行中的运行，不能删除；可在自进化列表取消已阻塞的运行，待后台任务退出后重试。"
        : "删除进化对象失败，请稍后重试。";
  }
}

async function toggleTarget(target: EvolutionTarget): Promise<void> {
  operationError.value = "";
  try {
    await updateTarget(target.id, targetWrite(target));
    ElMessage.success(target.enabled ? "进化对象已启用" : "进化对象已停用");
  } catch {
    operationError.value = "更新进化对象状态失败，请稍后重试。";
  }
}

async function submitTarget(body: EvolutionTargetWrite): Promise<void> {
  formError.value = null;
  submitting.value = true;
  try {
    if (editingTarget.value) {
      await updateTarget(editingTarget.value.id, body);
    } else {
      await createTarget(body);
    }
    dialogOpen.value = false;
    editingTarget.value = null;
  } catch (errorValue) {
    formError.value = targetServerError(errorValue);
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <section
    class="evolution-page-frame target-config-page"
    data-testid="target-config-page"
  >
    <RouterLink
      class="back"
      data-testid="target-config-back"
      :to="workspacePath(workspaceId, 'evolution')"
    >
      ← 返回自进化
    </RouterLink>
    <header class="page-intro">
      <div class="page-head">
        <h1>进化对象配置</h1>
      </div>
      <p class="page-note">
        配置 skill / agent 的仓库、子目录、基线与测试工程。基线可直接填写分支或 tag；tag 建议来自已保存配置的仓库。
      </p>
    </header>

    <p
      v-if="operationError"
      class="operation-error"
      role="alert"
    >
      {{ operationError }}
    </p>

    <AttributionRuntimeNotice v-if="runtimeUnavailable" />
    <TargetTable
      :runtime-unavailable="runtimeUnavailable"
      :can-write="canWrite"
      :error="error"
      :loading="isPending"
      :targets="targets"
      @create="openCreate"
      @delete="removeTarget"
      @edit="openEdit"
      @retry="refetch"
      @toggle="toggleTarget"
    />

    <TargetFormDialog
      v-model="dialogOpen"
      :workspace-id="workspaceId"
      :packages="skillLibrary.packages.data.value?.items"
      :runtime-enabled="skillLibrary.packages.data.value?.runtimeEnabled"
      :packages-loading="skillLibrary.packages.isPending.value"
      :server-error="formError"
      :submitting="submitting"
      :target="editingTarget"
      :versions="versions"
      :versions-error="versionsError"
      :versions-loading="versionsLoading"
      @submit="submitTarget"
    />
  </section>
</template>

<style scoped>
.back {
  color: var(--text-dim);
  font-size: 12px;
  text-decoration: none;
}

.back:hover,
.back:focus-visible {
  color: var(--blue);
}

.target-config-page {
  display: grid;
  min-width: 0;
  gap: 16px;
}

.page-intro {
  min-width: 0;
  margin-bottom: 4px;
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 6px;
}

h1 {
  margin: 0;
  color: var(--text);
  font-size: 18px;
  font-weight: 700;
}

.page-note {
  margin: 0;
  color: var(--text-faint);
  font-size: 12px;
  line-height: 1.55;
}

.operation-error {
  margin: 0;
  padding: 9px 12px;
  border: 1px solid color-mix(in srgb, var(--red) 35%, var(--border));
  border-radius: 8px;
  background: color-mix(in srgb, var(--red) 6%, var(--bg-card));
  color: var(--red);
  font-size: 11.5px;
}

</style>
