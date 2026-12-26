import { useEffect, useState, Suspense } from 'react';
import { lazyWithRetry } from './lib/lazyWithRetry';
import { Lock } from 'lucide-react';
import { debounce } from './lib/debounce';
import type { NonDeleted, ExcalidrawEmbeddableElement } from '@atyrode/excalidraw/element/types';
import type { AppState, ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';
// Direct lazy imports: the './pad' barrel statically pulled Monaco (Editor)
// and marked/DOMPurify (MarkdownViewer) into the initial bundle even though
// embeddables only render when a canvas actually contains one.
const Dashboard = lazyWithRetry(() => import('./pad/Dashboard'), 'Dashboard');
const StateIndicator = lazyWithRetry(() => import('./pad/StateIndicator'), 'StateIndicator');
const ControlButton = lazyWithRetry(() => import('./pad/buttons/ControlButton'), 'ControlButton');
const Editor = lazyWithRetry(() => import('./pad/editors/Editor'), 'Editor');
const Terminal = lazyWithRetry(() => import('./pad/Terminal'), 'Terminal');
const MarkdownViewer = lazyWithRetry(() => import('./pad/MarkdownViewer'), 'MarkdownViewer');
const TerminalLocal = lazyWithRetry(() => import('./pad/TerminalLocal'), 'TerminalLocal');
import { ActionButton } from './pad/buttons';
import "./CustomEmbeddableRenderer.scss";
import i18n from './i18n';

export const renderCustomEmbeddable = (
  element: NonDeleted<ExcalidrawEmbeddableElement>,
  appState: AppState,
  excalidrawAPI?: ExcalidrawImperativeAPI
) => {

  if (element.link && element.link.startsWith('!')) {

    let path = element.link.split('!')[1];
    let content;
    let title;

    switch (path) {
      case 'html':
        content = <Editor 
          element={element} 
          language="html" 
          excalidrawAPI={excalidrawAPI} 
        />;
        title = i18n.t('embed.htmlEditor');
        break;
      case 'editor':
        content = <Editor element={element} excalidrawAPI={excalidrawAPI} />;
        title = i18n.t('embed.codeEditor');
        break;
      case 'terminal':
        content = <Terminal element={element} appState={appState} excalidrawAPI={excalidrawAPI} />;
        title = i18n.t('terminal.title');
        break;
      case 'state':
        content = <StateIndicator />;
        title = i18n.t('embed.stateIndicator');
        break;
      case 'control':
        content = <ControlButton />;
        title = i18n.t('embed.controlButton');
        break;
      case 'button':
        content = <ActionButton
          target="code"
          element={element}
          excalidrawAPI={excalidrawAPI}
          settingsEnabled={true}
        />;
        title = i18n.t('embed.actionButton');
        break;
      case 'dashboard':
        content = <Dashboard element={element} appState={appState} excalidrawAPI={excalidrawAPI} />;
        title = i18n.t('embed.dashboard');
        break;
      case 'markdown':
        content = <MarkdownViewer element={element} excalidrawAPI={excalidrawAPI} />;
        title = i18n.t('embed.markdown');
        break;
      case 'terminal-local':
        content = <TerminalLocal />;
        title = i18n.t('terminal.title');
        break;
      default:
        title = i18n.t('common.untitled');
        return null;
    }

    if (element.customData?.title) {
      title = element.customData.title;
    }
    
    return (
      <div className="custom-embed">
        <div className="custom-embed__title-bar">
          <div className="custom-embed__title-bar__text">{title}</div>
          <LockIndicator appState={appState} />
        </div>
        <div className="custom-embed__content">
          <Suspense fallback={null}>{content}</Suspense>
        </div>
      </div>
    );
  } else {
    const title = element.customData?.title || element.link || i18n.t('common.untitled');

    return (
      <div className="custom-embed">
        <div className="custom-embed__title-bar">
          <div className="custom-embed__title-bar__text">{title}</div>
          <LockIndicator appState={appState} />
        </div>
        <div className="custom-embed__content">
          <iframe className="custom-embed__content--iframe" src={element.link ?? undefined} />
        </div>
      </div>
    );
  }
};

// Lock icon component that shows when scrolling or when hand tool is active
const LockIndicator = ({ appState }: { appState?: AppState }) => {
  const [isScrolling, setIsScrolling] = useState(false);
  const [isHandToolActive, setIsHandToolActive] = useState(false);
  
  useEffect(() => {
    const handleScrollStateChange = (event: CustomEvent<{ isScrolling: boolean }>) => {
      setIsScrolling(event.detail.isScrolling);
    };
    
    document.addEventListener('scrollStateChange', handleScrollStateChange as EventListener);
    
    return () => {
      document.removeEventListener('scrollStateChange', handleScrollStateChange as EventListener);
    };
  }, []);
  
  useEffect(() => {
    const handToolActive = appState?.activeTool?.type === "hand";
    const wasHandToolActive = isHandToolActive;
    setIsHandToolActive(handToolActive);
    
    if (wasHandToolActive && !handToolActive) {
      globalIsScrolling = false;
      document.documentElement.style.setProperty('--embeddable-pointer-events', 'all');
      
      scrollStateChangeEvent.detail.isScrolling = false;
      document.dispatchEvent(scrollStateChangeEvent);
      
      setIsScrolling(false);
    } else if (handToolActive) {
      document.documentElement.style.setProperty('--embeddable-pointer-events', 'none');
    }
  }, [appState]);
  
  const visible = isScrolling || isHandToolActive;
  
  return (
    <div className={`custom-embed__lock-icon ${visible ? 'visible' : ''}`}>
      <Lock size={16} />
      {isHandToolActive && (
        <span className="custom-embed__lock-icon__text visible">
          {i18n.t('embed.handTool')}
        </span>
      )}
    </div>
  );
};

let globalIsScrolling = false;
const scrollStateChangeEvent = new CustomEvent('scrollStateChange', { detail: { isScrolling: false } });

const getDebouncedScrollEnd = (() => {
  let lastDebounceTime = 0;
  let debouncedFn: ReturnType<typeof debounce> | null = null;
  
  return (currentDebounceTime: number) => {
    if (currentDebounceTime !== lastDebounceTime || !debouncedFn) {
      lastDebounceTime = currentDebounceTime;
      debouncedFn = debounce(() => {
        globalIsScrolling = false;
        document.documentElement.style.setProperty('--embeddable-pointer-events', 'all');
        scrollStateChangeEvent.detail.isScrolling = false;
        document.dispatchEvent(scrollStateChangeEvent);
      }, currentDebounceTime);
    }
    return debouncedFn;
  };
})();

export const lockEmbeddables = (appState?: AppState) => {
  const debounceTime = appState?.pad?.userSettings?.embedLockDebounceTime || 350;
  
  const handToolActive = appState?.activeTool?.type === "hand";
  
  if (!globalIsScrolling) {
    globalIsScrolling = true;
    document.documentElement.style.setProperty('--embeddable-pointer-events', 'none');
    scrollStateChangeEvent.detail.isScrolling = true;
    document.dispatchEvent(scrollStateChangeEvent);
  }
  
  // If hand tool is not active, use debounce to unlock after scrolling stops
  // If hand tool is active, we don't want to unlock
  if (!handToolActive) {
    const debouncedScrollEnd = getDebouncedScrollEnd(debounceTime);
    debouncedScrollEnd();
  }
};
