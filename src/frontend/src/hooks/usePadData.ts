import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import type { ExcalidrawImperativeAPI, AppState, BinaryFiles } from "@atyrode/excalidraw/types";
import type { ExcalidrawElement } from "@atyrode/excalidraw/element/types";
import { normalizeCanvasData, adaptSceneToTheme } from '../lib/canvas';
import { INITIAL_APP_DATA } from '../constants';
import { apiV1 } from '../api/client';

interface PadData {
    elements?: readonly ExcalidrawElement[];
    appState?: Pick<AppState, keyof AppState>;
    files?: BinaryFiles;
}

const fetchPadById = async (padId: string): Promise<PadData> => {
    const response = await apiV1.getPadContent(padId);
    return response.data as PadData;
};

export const usePad = (
    padId: string | null,
    excalidrawAPI: ExcalidrawImperativeAPI | null,
    themeColors?: { bg: string; ink: string; dark: boolean },
) => {
    const isTemporaryPad = padId?.startsWith('temp-');
    const previousInkRef = useRef<string | undefined>(undefined);

    const { data, isLoading, error, isError } = useQuery<PadData, Error>({
        queryKey: ['pad', padId],
        queryFn: () => {
            if (!padId) throw new Error("padId is required");
            return fetchPadById(padId);
        },
        enabled: !!padId && !isTemporaryPad,
    });

    useEffect(() => {
        const applyThemeOverride = (scene: PadData) =>
            themeColors ? adaptSceneToTheme(scene, themeColors.bg, themeColors.ink, themeColors.dark, previousInkRef.current) : scene;

        if (isTemporaryPad && excalidrawAPI) {
            console.debug(`[alcove] Initializing new temporary pad ${padId}`);
            // INITIAL_APP_DATA only specifies the fields we actually care about;
            // Excalidraw fills the ~80 other AppState fields with defaults at
            // runtime. Cast is safe — this has been the behavior forever.
            const normalizedData = normalizeCanvasData(applyThemeOverride(INITIAL_APP_DATA as unknown as PadData));
            excalidrawAPI.updateScene(normalizedData);
            if (themeColors) previousInkRef.current = themeColors.ink;
            return;
        }

        if (themeColors) previousInkRef.current = themeColors.ink;

        if (data && excalidrawAPI && !isTemporaryPad) {
            const normalizedData = normalizeCanvasData(applyThemeOverride(data));
            console.debug(`[alcove] Loading pad ${padId}`);
            excalidrawAPI.updateScene(normalizedData);
        }
    }, [data, excalidrawAPI, padId, isTemporaryPad, themeColors?.bg, themeColors?.ink, themeColors?.dark]);

    if (isTemporaryPad) {
        return {
            padData: INITIAL_APP_DATA,
            isLoading: false,
            error: null,
            isError: false,
        };
    }

    return {
        padData: data,
        isLoading,
        error,
        isError
    };
};
