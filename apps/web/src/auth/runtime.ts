import type { QueryClient } from "@tanstack/vue-query";
import type { Router } from "vue-router";
import type { Pinia } from "pinia";

import {
  setAccessTokenProvider,
  setAuthExpiredHandler,
  setPasswordChangeHandler,
  setRefreshHandler,
} from "../api/http";
import { safeRedirect } from "../router/safeRedirect";
import { useAppConfigStore } from "../stores/appConfig";
import { useAuthStore } from "../stores/auth";

let navigator: (url: string) => void = (url) => window.location.replace(url);

/**
 * Build the API login entry that redirects the browser to the deployment's login page.
 * @param appPath App-relative path to return to after signing in; unsafe values fall back to `/`.
 * @returns Same-origin URL carrying the sanitized return path.
 */
export function loginEntryUrl(appPath: string): string {
  return `/api/auth/login?redirect=${encodeURIComponent(safeRedirect(appPath, "/"))}`;
}

/**
 * Replace the full-page navigator used for unified-login redirects.
 * @param handler Replacement navigator; tests use it to observe the target URL.
 * @returns No value.
 */
export function setAuthNavigator(handler: (url: string) => void): void {
  navigator = handler;
}

/**
 * Send the browser to the deployment's login page and back to ``appPath`` afterwards.
 * @param appPath App-relative path to return to after signing in.
 * @returns No value.
 */
export function redirectToLogin(appPath: string): void {
  navigator(loginEntryUrl(appPath));
}

/**
 * Connect transport callbacks to the auth store and router.
 * @param router Application router receiving recovery navigation.
 * @param pinia Application Pinia instance, or the active test instance.
 * @param queryClient Server-state cache cleared when refresh cannot recover.
 * @returns No value.
 */
export function installAuthRuntime(
  router: Router,
  pinia?: Pinia,
  queryClient?: Pick<QueryClient, "clear">,
): void {
  const auth = useAuthStore(pinia);
  const appConfig = useAppConfigStore(pinia);
  setAccessTokenProvider(() => auth.accessToken);
  setRefreshHandler(() =>
    // Cookie deployments have no refresh endpoint; the 401 is final there.
    appConfig.isCookieAuth ? Promise.resolve(false) : auth.refresh(),
  );
  setAuthExpiredHandler((redirect) => {
    auth.clear();
    queryClient?.clear();
    void router.push({
      path: "/login",
      query: { redirect: safeRedirect(redirect) },
    });
  });
  setPasswordChangeHandler((redirect) => {
    auth.markPasswordChangeRequired();
    void router.push({
      path: "/change-password",
      query: { redirect: safeRedirect(redirect) },
    });
  });
}
