/**
 * Read-only canvas for the guest page (issue #63).
 *
 * Split behind a dynamic import from GuestPage, exactly like
 * CanvasView is split out of App.tsx (issue #34): the ~4 MB
 * @atyrode/excalidraw fork and its stylesheet only download when a
 * guest actually opens a canvas pad, never for document / kanban /
 * gantt / folder links.
 *
 * The scene arrives already prepared by lib/guestCanvas (links and
 * customData stripped, only referenced inline images kept). This
 * component mounts it in view mode with every editing surface hidden,
 * no onChange persistence, no collab socket and no embeddable
 * rendering: a guest can pan and zoom, nothing else. Matte paper from
 * the active theme, violet kept to the fit button hover.
 */
import React, { useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { bcp47 } from '../i18n';
import { Maximize2 } from 'lucide-react';
import { Excalidraw } from '@atyrode/excalidraw';
import type { ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';
// Excalidraw's stylesheet ships with this lazy chunk (issue #34).
import '@atyrode/excalidraw/index.css';
import type { GuestCanvasScene } from '../lib/guestCanvas';
import { adaptSceneToTheme, canvasPaperColor, normalizeCanvasData } from '../lib/canvas';
import { loadSavedTheme } from '../themes';

export default function GuestCanvasView({ scene }: { scene: GuestCanvasScene }) {
  const { t, i18n } = useTranslation();
  const apiRef = useRef<ExcalidrawImperativeAPI | null>(null);

  const guestTheme = useMemo(() => loadSavedTheme(), []);
  const initialData = useMemo(() => {
    const theme = guestTheme;
    const bg = canvasPaperColor(theme.vars['--ap-bg0'] ?? '#fafafa', theme.dark);
    const ink = theme.vars['--ap-text0'] ?? (theme.dark ? '#cdd6f4' : '#1f2328');
    // Same normalisation + paper adaptation as the authenticated
    // canvas (usePadData), minus any per-user appState: guests get
    // defaults, never the owner's view state.
    return normalizeCanvasData(adaptSceneToTheme(
      {
        elements: scene.elements,
        files: scene.files,
        appState: { gridModeEnabled: false },
      } as { elements: unknown; files: unknown; appState?: unknown },
      bg, ink, theme.dark,
    ));
    // The scene is immutable for the life of a guest link view; a
    // folder guest opening another pad remounts via the pad key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fit = () => {
    const api = apiRef.current;
    if (api) api.scrollToContent(api.getSceneElements(), { fitToViewport: true });
  };

  return (
    <div className="guest-page__canvas" data-testid="guest-canvas">
      <Excalidraw
        excalidrawAPI={api => {
          apiRef.current = api;
          // Frame the whole drawing once mounted; guests land on the
          // content, not on wherever the author last scrolled.
          requestAnimationFrame(fit);
        }}
        initialData={initialData as never}
        theme={guestTheme.dark ? 'dark' : 'light'}
        langCode={bcp47(i18n.language)}
        viewModeEnabled
        renderScrollbars={false}
        gridModeEnabled={false}
        handleKeyboardGlobally={false}
        autoFocus={false}
        validateEmbeddable={false}
        renderEmbeddable={() => (
          <div className="guest-page__canvas-embed">{t('guest.canvasEmbed')}</div>
        )}
        onLinkOpen={(_element, event) => event.preventDefault()}
        UIOptions={{
          hiddenElements: {
            toolbar: true,
            zoomControls: true,
            undoRedo: true,
            helpButton: true,
            mainMenu: true,
            sidebar: true,
          },
          canvasActions: {
            changeViewBackgroundColor: false,
            clearCanvas: false,
            export: false,
            loadScene: false,
            saveToActiveFile: false,
            toggleTheme: null,
            saveAsImage: false,
          },
          tools: { image: false },
        }}
      />
      {/* Own fit button: the fork does not render renderTopRightUI in
          view mode, so it lives outside Excalidraw, over the frame. */}
      <button
        type="button"
        className="guest-page__canvas-fit"
        onClick={fit}
        title={t('canvas.fitToContent')}
        aria-label={t('canvas.fitToContent')}
      >
        <Maximize2 size={15} aria-hidden="true" />
      </button>
    </div>
  );
}
