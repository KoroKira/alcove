import { describe, expect, it } from 'vitest';
import { shouldMountOnboarding, type OnboardingGateState } from './onboardingGate';

const confirmed: OnboardingGateState = {
  onboardingOpen: true,
  isAuthenticated: true,
  isLoadingAuth: false,
  isAuthStatusError: false,
  config: { demoMode: false },
  configError: null,
};

describe('shouldMountOnboarding (never before confirmed sign-in)', () => {
  it('mounts once authentication is confirmed outside the demo', () => {
    expect(shouldMountOnboarding(confirmed)).toBe(true);
  });

  it('never mounts while the session is unknown', () => {
    expect(shouldMountOnboarding({ ...confirmed, isAuthenticated: undefined })).toBe(false);
  });

  it('never mounts when signed out (login dialog owns the screen)', () => {
    expect(shouldMountOnboarding({ ...confirmed, isAuthenticated: false })).toBe(false);
  });

  it('never mounts while the auth status is still loading', () => {
    expect(shouldMountOnboarding({ ...confirmed, isLoadingAuth: true })).toBe(false);
  });

  it('never mounts when the auth status check failed', () => {
    expect(shouldMountOnboarding({ ...confirmed, isAuthStatusError: true })).toBe(false);
  });

  it('never mounts in the read-only public demo', () => {
    expect(shouldMountOnboarding({ ...confirmed, config: { demoMode: true } })).toBe(false);
  });

  it('waits for config unless the config read already failed', () => {
    expect(shouldMountOnboarding({ ...confirmed, config: undefined })).toBe(false);
    expect(
      shouldMountOnboarding({ ...confirmed, config: undefined, configError: new Error('down') }),
    ).toBe(true);
  });

  it('stays closed once onboarding was completed or dismissed', () => {
    expect(shouldMountOnboarding({ ...confirmed, onboardingOpen: false })).toBe(false);
  });
});
