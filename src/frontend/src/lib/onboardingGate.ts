/**
 * First-launch onboarding mount gate.
 *
 * Regression (2026-12-18, Mac): the onboarding was seen before sign-in,
 * in front of / behind the login flow, on a stale cached bundle. The
 * onboarding creates pads and probes local AI, so it must never mount
 * until authentication is *confirmed*: not while the auth status is
 * still loading, not when the session is unknown (`undefined`), not
 * when signed out, and not when the status check itself failed (the
 * AuthDialog "verification unavailable" state owns that screen).
 * It also stays out of the read-only public demo, as before.
 */
export interface OnboardingGateState {
  onboardingOpen: boolean;
  /** `undefined` while the session is unknown — never enough. */
  isAuthenticated: boolean | undefined;
  isLoadingAuth: boolean;
  isAuthStatusError: boolean;
  config?: { demoMode?: boolean } | null | undefined;
  configError?: unknown;
}

export function shouldMountOnboarding(state: OnboardingGateState): boolean {
  if (!state.onboardingOpen) return false;
  if (state.isLoadingAuth || state.isAuthStatusError) return false;
  if (state.isAuthenticated !== true) return false;
  return Boolean(state.configError) || Boolean(state.config && !state.config.demoMode);
}
