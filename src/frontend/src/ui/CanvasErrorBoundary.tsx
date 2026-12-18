import React from 'react';
import i18n from '../i18n';
import AlcoveArch from './AlcoveArch';
import { isChunkLoadError, recoverFromChunkError } from '../lib/staleBundleRecovery';

interface Props {
  children: React.ReactNode;
  onOpenLibrary: () => void;
  /** Injectable for tests; defaults to the guarded chunk recovery. */
  recoverChunk?: (error: unknown) => boolean;
}

interface State {
  error: Error | null;
  componentStack: string | null;
  mountKey: number;
  recovering: boolean;
}

/** Keep canvas render failures local so the app navigation remains available. */
export default class CanvasErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null, componentStack: null, mountKey: 0, recovering: false };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('[alcove] Canvas render error:', error, info.componentStack);
    const recover = this.props.recoverChunk ?? recoverFromChunkError;
    const recovering = isChunkLoadError(error) && recover(error);
    this.setState({ componentStack: info.componentStack ?? null, recovering });
  }

  private retryCanvas = () => {
    this.setState(state => ({
      error: null,
      componentStack: null,
      mountKey: state.mountKey + 1,
    }));
  };

  render() {
    const { error, componentStack, mountKey, recovering } = this.state;
    if (error && recovering) {
      return (
        <section className="canvas-error" role="status">
          <div className="canvas-error__card">
            <p>{i18n.t('errors.reloadPage')}…</p>
          </div>
        </section>
      );
    }
    if (error) {
      return (
        <section className="canvas-error" role="alert" aria-labelledby="canvas-error-title">
          <div className="canvas-error__card">
            <div className="canvas-error__mark" aria-hidden="true"><AlcoveArch size={28} /></div>
            <h1 id="canvas-error-title">{i18n.t('errors.canvasTitle')}</h1>
            <p>
              {i18n.t('errors.canvasBody')}
            </p>
            <details>
              <summary>{i18n.t('errors.technicalDetail')}</summary>
              <pre>{error.message}{componentStack ? `\n${componentStack.trim()}` : ''}</pre>
            </details>
            <div className="canvas-error__actions">
              <button type="button" onClick={this.retryCanvas}>{i18n.t('errors.retryCanvas')}</button>
              <button type="button" onClick={this.props.onOpenLibrary}>{i18n.t('errors.openHome')}</button>
            </div>
          </div>
        </section>
      );
    }

    return <React.Fragment key={mountKey}>{this.props.children}</React.Fragment>;
  }
}
