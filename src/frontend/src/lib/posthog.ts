// PostHog is loaded lazily: analytics must not weigh on the initial bundle.
// Events captured before the SDK arrives are queued and flushed on init.
type PostHogSdk = typeof import('posthog-js').default;

let sdk: PostHogSdk | null = null;
let initializing = false;
const queue: Array<[string, Record<string, unknown> | undefined]> = [];

interface PostHogConfigKeys {
  posthogKey: string;
  posthogHost: string;
}

export const initializePostHog = (config: PostHogConfigKeys) => {
  if (sdk || initializing) return;
  if (!config || !config.posthogKey || !config.posthogHost) {
    console.warn('[alcove] PostHog initialization skipped due to missing or invalid config.');
    return;
  }
  initializing = true;
  import('posthog-js')
    .then(({ default: posthog }) => {
      posthog.init(config.posthogKey, { api_host: config.posthogHost });
      sdk = posthog;
      for (const [event, props] of queue.splice(0)) sdk.capture(event, props);
    })
    .catch((error) => console.error('[alcove] Error initializing PostHog:', error))
    .finally(() => { initializing = false; });
};

export const capture = (eventName: string, properties?: Record<string, unknown>) => {
  if (sdk) sdk.capture(eventName, properties);
  else if (queue.length < 100) queue.push([eventName, properties]);
};
