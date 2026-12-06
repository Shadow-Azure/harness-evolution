<script setup lang="ts">
import { computed, onMounted } from "vue";

import { loginEntryUrl, redirectToLogin } from "../../auth/runtime";

defineOptions({ name: "CookieLoginRedirect" });

const props = defineProps<{
  /** Route query value naming the app-relative path to return to. */
  redirect?: unknown;
}>();

const returnPath = computed(() => (typeof props.redirect === "string" ? props.redirect : "/"));
const entry = computed(() => loginEntryUrl(returnPath.value));

onMounted(() => {
  redirectToLogin(returnPath.value);
});
</script>

<template>
  <section
    class="cookie-redirect"
    data-testid="cookie-login-redirect"
  >
    <p data-testid="cookie-login-status">
      正在跳转到统一登录…
    </p>
    <p class="hint">
      如果浏览器没有自动跳转，<a
        :href="entry"
        data-testid="cookie-login-link"
      >点击这里</a>。
    </p>
  </section>
</template>

<style scoped>
.cookie-redirect {
  padding: var(--space-md) 0;
  color: var(--text-dim);
  font-size: 13px;
}

.cookie-redirect p {
  margin: 0;
}

.hint {
  margin-top: var(--space-xs) !important;
  color: var(--text-faint);
  font-size: 12px;
}

.hint a {
  color: var(--blue);
}
</style>
