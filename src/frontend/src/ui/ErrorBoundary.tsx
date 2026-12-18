import React from 'react';
import i18n from '../i18n';
import AlcoveArch from './AlcoveArch';
import { isChunkLoadError, recoverFromChunkError } from '../lib/staleBundleRecovery';

interface Props {
  children: React.ReactNode;
  /** Injectable for tests; defaults to the guarded chunk recovery. */
  recoverChunk?: (error: unknown) => boolean;
}

interface State {
  error: Error | null;
  info: string | null;
  recovering: boolean;
}

/**
 * App-wide crash barrier for failures outside the isolated canvas. Canvas
 * errors are handled by CanvasErrorBoundary so global navigation can remain.
 */
export default class ErrorBoundary extends React.Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { error: null, info: null, recovering: false };
  }

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    // Keep the console trail for debugging; also stash the component stack.
    console.error('[alcove] Uncaught render error:', error, info.componentStack);
    // Defense in depth (GraphView incident 2026-12-18): a chunk-load
    // failure that reached here means the vite:preloadError handler
    // was missed or its claim was spent elsewhere. Trigger the same
    // per-asset guarded auto-reload instead of the crash screen;
    // only a refused claim (same asset / cap) shows the screen.
    const recover = this.props.recoverChunk ?? recoverFromChunkError;
    const recovering = isChunkLoadError(error) && recover(error);
    this.setState({ info: info.componentStack ?? null, recovering });
  }

  private handleReload = () => window.location.reload();

  render() {
    const { error, info, recovering } = this.state;
    if (!error) return this.props.children;
    if (recovering) {
      return (
        <div role="status" style={{ position: 'fixed', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--ap-bg0)', color: 'var(--ap-text2)', fontFamily: 'var(--ap-font-ui, sans-serif)', fontSize: 14 }}>
          {i18n.t('errors.reloadPage')}…
        </div>
      );
    }

    return (
      <div
        role="alert"
        style={{
          position: 'fixed',
          inset: 0,
          zIndex: 100000,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: 24,
          background: 'var(--ap-bg0)',
          color: 'var(--ap-text0)',
          fontFamily: 'var(--ap-font-ui, sans-serif)',
        }}
      >
        <div
          style={{
            maxWidth: 620,
            width: '100%',
            background: 'var(--ap-bg1)',
            border: '1px solid var(--ap-bg3)',
            borderRadius: 'var(--ap-radius-lg, 12px)',
            padding: '28px 28px 24px',
            boxShadow: 'var(--ap-shadow-lg, 0 12px 48px rgba(0,0,0,0.5))',
          }}
        >
          <div style={{ marginBottom: 12 }}><AlcoveArch size={28} /></div>
          <h1 style={{ fontSize: 18, margin: '0 0 8px' }}>
            {i18n.t('errors.appTitle')}
          </h1>
          <p style={{ fontSize: 13, color: 'var(--ap-text2)', margin: '0 0 16px' }}>
            {i18n.t('errors.appBody')}
          </p>

          <pre
            style={{
              background: 'var(--ap-bg0)',
              border: '1px solid var(--ap-bg2)',
              borderRadius: 'var(--ap-radius-sm, 6px)',
              padding: '10px 12px',
              fontSize: 11.5,
              fontFamily: 'var(--ap-font-mono, monospace)',
              color: 'var(--ap-red)',
              maxHeight: 200,
              overflow: 'auto',
              margin: '0 0 18px',
              whiteSpace: 'pre-wrap',
            }}
          >
            {error.message}
            {info ? `\n${info.trim()}` : ''}
          </pre>

          <div style={{ display: 'flex', gap: 10 }}>
            <button
              onClick={this.handleReload}
              style={{
                background: 'var(--ap-accent)',
                color: 'var(--ap-bg0)',
                border: 'none',
                borderRadius: 'var(--ap-radius-sm, 6px)',
                padding: '8px 18px',
                fontSize: 13,
                fontWeight: 600,
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              {i18n.t('errors.reloadPage')}
            </button>
          </div>
        </div>
      </div>
    );
  }
}
