import { defineStore } from "pinia";
import { computed, ref } from "vue";

import {
  DEFAULT_BRAND,
  fetchAppConfig,
  type AuthMode,
  type Brand,
} from "../api/appConfig";

function applyDocumentTitle(name: string): void {
  if (typeof document !== "undefined") {
    document.title = name;
  }
}

/** Runtime brand and sign-in mode backed by the public app-config endpoint. */
export const useAppConfigStore = defineStore("appConfig", () => {
  const brand = ref<Brand>({ ...DEFAULT_BRAND });
  const authMode = ref<AuthMode>("password");
  const isLoaded = ref(false);
  const isCookieAuth = computed(() => authMode.value === "cookie");
  let loadPromise: Promise<void> | null = null;

  async function loadOnce(): Promise<void> {
    try {
      const response = await fetchAppConfig();
      brand.value = response.brand;
      authMode.value = response.authMode === "cookie" ? "cookie" : "password";
      isLoaded.value = true;
    } catch {
      brand.value = { ...DEFAULT_BRAND };
      authMode.value = "password";
      isLoaded.value = true;
    } finally {
      applyDocumentTitle(brand.value.name);
    }
  }

  /**
   * Load the deployment brand and sign-in mode once and mirror the name into the title.
   *
   * Transport or payload failures keep the shipped defaults (password mode) and
   * never throw, so application mounting is never blocked by branding.
   * @returns No value.
   */
  async function load(): Promise<void> {
    loadPromise ??= loadOnce();
    await loadPromise;
  }

  return { brand, authMode, isCookieAuth, isLoaded, load };
});
