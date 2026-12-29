import { appendUnique, pageUrl, type ListPage } from '../lib/listPage';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, useEffect, useRef } from 'react';
import { capture } from "../lib/posthog";
import { apiFetch } from '../api/client';
import { getWorkspaceScope } from '../lib/workspaceScope';
import { textList } from '../lib/textValue';
import { fetchPadPage, notifyLibraryChanged, tabFromSummary } from '../lib/padLibrary';
import type { PadVerification } from '../lib/padVerification';
import { useToast } from '../ui/primitives';
import { useTranslation } from 'react-i18next';
import i18n from '../i18n';

export enum SharingPolicy {
    PRIVATE = 'private',
    WHITELIST = 'whitelist',
    PUBLIC = 'public',
}

export interface BulkDeleteFailure { padId: string; reason: string }
export interface BulkDeleteResult { deletedIds: string[]; failures: BulkDeleteFailure[] }

/** Short human reason for a failed pad action: the server's own
 * detail/message when it sent one, else the HTTP status. Network
 * rejections keep their Error message (e.g. "Failed to fetch"). */
export async function padApiError(response: Response, fallback: string): Promise<Error> {
    try {
        const data = await response.json();
        const detail = data?.detail ?? data?.message;
        if (typeof detail === 'string' && detail.trim()) return new Error(detail);
    } catch { /* non-JSON error body */ }
    return new Error(`${fallback} (HTTP ${response.status})`);
}

export function errorReason(err: unknown): string {
    return err instanceof Error && err.message ? err.message : String(err);
}

export interface Tab {
    id: string;
    title: string;
    ownerId: string;
    sharingPolicy: SharingPolicy;
    createdAt: string;
    updatedAt: string;
    theme?: 'light' | 'dark';
    isScratch?: boolean;
    padType?: 'canvas' | 'document' | 'kanban' | 'gantt' | 'latex' | 'database' | 'sync_block';
    tags?: string[];
    folder?: string;
    // URL de la miniature affichée sur la carte Dashboard. Populée à
    // l'ingestion (YouTube thumbnail, OG-image, cover PDF page 1) ou par
    // un snapshot auto pour les pads natifs. undefined = fallback iconique
    // par type dans le composant carte.
    thumbnailUrl?: string;
    // URL canonique de la source ingérée. Sert à afficher la ligne
    // "favicon + domaine" sur la carte (le geste Recall) et à re-fetch
    // pour les actions "Regenerate".
    sourceUrl?: string;
    // Provenance (#121): type/author/transform/ingest date, when known.
    sourceType?: string;
    sourceAuthor?: string;
    sourceTransform?: string;
    ingestedAt?: string;
    createdVia?: string;
    // Dated verification (#465), absent = never verified.
    verification?: PadVerification;
    // #62 strict: the pad's single home workspace.
    workspaceId?: string;
}

interface PadResponse {
    tabs: Tab[];
    activeTabId: string;
    folders?: string[];
    foldersTotal?: number;
    foldersCursor?: string | null;
}

interface UserResponse {
    username: string;
    email: string;
    email_verified: boolean;
    name: string;
    given_name: string;
    family_name: string;
    roles: string[];
    last_selected_pad: string | null;
    folders?: string[];
    folders_total?: number;
    folders_next_cursor?: string | null;
    folders_has_more?: boolean;
    pads: {
        id: string;
        display_name: string;
        owner_id: string;
        sharing_policy: string;
        created_at: string;
        updated_at: string;
        theme?: string;
        is_scratch?: boolean;
        pad_type?: string;
        tags?: string[];
        folder?: string;
        thumbnail_url?: string;
        source_url?: string;
        source_type?: string;
        source_author?: string;
        source_transform?: string;
        ingested_at?: string;
        created_via?: string;
    }[];
}

const fetchUserPads = async (): Promise<PadResponse> => {
    // Paginated boot (2026-12-20): the shell no longer receives
    // the whole library. /users/me?slim=1 returns identity,
    // folders and only the scratch + last-selected pads (it still
    // consumes the pending_pad_id cookie, opening a shared pad as
    // a deliberate side effect); the known-tabs list is the first
    // sidebar-ordered index page (scratch first, then recency,
    // <=200 summaries). Dashboard, sidebar and Cmd+K page the
    // library themselves through lib/padLibrary, sharing this
    // first page through its cache. The v1 /me contract stays
    // read-only for external clients.
    const [response, firstPage] = await Promise.all([
        apiFetch('/api/users/me?slim=1'),
        fetchPadPage({ sort: 'sidebar', limit: 200 }).catch(() => null),
    ]);
    if (!response.ok) {
        let errorMessage = i18n.t('errors.padsLoad');
        try {
            const errorData = await response.json();
            if (errorData && errorData.message) errorMessage = errorData.message;
        } catch {
            // Ignore non-JSON error responses.
        }
        throw new Error(errorMessage);
    }
    const userData: UserResponse = await response.json();
    const slimTabs = (userData.pads ?? []).map(tabFromSummary);
    const pageTabs = firstPage?.items ?? [];
    const seen = new Set(pageTabs.map(tab => tab.id));
    // Scratch + last-selected must be known to the shell even when
    // they fall outside the recent page (editor mode/title/theme).
    const tabs = [...pageTabs, ...slimTabs.filter(tab => !seen.has(tab.id))];

    let activeTabId = '';
    if (userData.last_selected_pad && tabs.some(tab => tab.id === userData.last_selected_pad)) {
        activeTabId = userData.last_selected_pad;
    } else if (tabs.length > 0) {
        activeTabId = tabs[0]?.id ?? '';
    }

    return {
        tabs,
        activeTabId,
        folders: textList(userData.folders),
        foldersTotal: userData.folders_total ?? userData.folders?.length ?? 0,
        foldersCursor: userData.folders_has_more ? userData.folders_next_cursor ?? null : null,
    };
};

interface NewPadApiResponse {
    id: string;
    display_name: string;
    owner_id: string;
    sharing_policy: SharingPolicy;
    created_at: string;
    updated_at: string;
    pad_type?: string;
    folder?: string | null;
    workspace_id?: string | null;
}

type PadType = 'canvas' | 'document' | 'kanban' | 'gantt' | 'latex' | 'database';
/** Default name in the UI language (« Page de dessin » in French, #345),
    resolved at creation time so a language switch applies at once. */
const padDefaultName = (padType: PadType): string => i18n.t({
    canvas: 'command.nameCanvas', document: 'command.nameDocument',
    kanban: 'command.nameKanban', gantt: 'command.nameGantt',
    latex: 'command.nameLatex', database: 'command.nameDatabase',
}[padType]);

type CreatePadVars = PadType | {
    padType: PadType;
    displayName?: string;
    data?: Record<string, unknown>;
    /** #346: born filed in this folder, in the same round trip. */
    folder?: string;
    /** #346: explicit home workspace. undefined = current filter
        scope; null = send nothing (backend active/default). */
    workspaceId?: string | null | undefined;
};

const normalizeCreateVars = (vars: CreatePadVars | void): Exclude<CreatePadVars, PadType> =>
    typeof vars === 'object' && vars !== null ? vars : { padType: vars || 'canvas' };

const createNewPad = async (
    padType: PadType = 'canvas',
    displayName?: string,
    data?: Record<string, unknown>,
    folder?: string,
    workspaceIdOverride?: string | null,
): Promise<Tab> => {
    // #62 strict: a pad has exactly one home. When a workspace is
    // selected in the switcher, the new pad is created there;
    // "Tous" sends nothing and the backend uses the active/default
    // workspace. Never a shared pad. #346 folder creation passes an
    // explicit workspace (the folder's own home) so a pad filed
    // "here" never lands in another space than the one on screen.
    const workspaceId = workspaceIdOverride !== undefined
        ? workspaceIdOverride
        : getWorkspaceScope();
    const response = await apiFetch('/api/pad/new', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            pad_type: padType,
            locale: i18n.language,
            display_name: displayName?.trim() || padDefaultName(padType),
            // Initial scene (canvas template) rides the creation
            // request: the pad is born with its content, so nothing
            // is applied over the user's first strokes afterwards.
            ...(data ? { data } : {}),
            ...(folder ? { folder } : {}),
            ...(workspaceId ? { workspace_id: workspaceId } : {}),
        }),
    });
    if (!response.ok) {
        throw await padApiError(response, 'Failed to create new pad');
    }
    const newPadResponse: NewPadApiResponse = await response.json();
    const bornFolder = newPadResponse.folder || folder;
    const bornWorkspaceId = newPadResponse.workspace_id || workspaceId;
    return {
        id: newPadResponse.id,
        title: newPadResponse.display_name,
        ownerId: newPadResponse.owner_id,
        sharingPolicy: newPadResponse.sharing_policy as SharingPolicy,
        createdAt: newPadResponse.created_at,
        updatedAt: newPadResponse.updated_at,
        padType: (newPadResponse.pad_type as 'canvas' | 'document' | 'kanban' | 'gantt' | 'latex' | 'database') || padType,
        ...(bornFolder ? { folder: bornFolder } : {}),
        ...(bornWorkspaceId ? { workspaceId: bornWorkspaceId } : {}),
    };
};

export const usePadTabs = (isAuthenticated?: boolean) => {
    const queryClient = useQueryClient();
    const { toast } = useToast();
    const { t } = useTranslation();
    // Honest feedback: every optimistic pad mutation that rolls back must
    // say so. Identical failures fired in a burst (bulk folder/tags) are
    // announced once, not once per pad.
    const lastErrorToastRef = useRef<Map<string, number>>(new Map());
    const toastPadError = (key: string, err: unknown) => {
        const now = Date.now();
        if (now - (lastErrorToastRef.current.get(key) ?? 0) < 2000) return;
        lastErrorToastRef.current.set(key, now);
        toast({ message: t(key, { reason: errorReason(err) }), tone: 'error' });
    };
    // Bulk delete reports one honest summary itself; per-pad toasts are
    // suppressed while it runs so the user never sees both.
    const suppressDeleteToastRef = useRef(0);
    const [selectedTabId, setSelectedTabId] = useState<string>('');
    const selectedTabIdRef = useRef(selectedTabId);
    selectedTabIdRef.current = selectedTabId;
    const updateSelectedTabId = (id: string) => {
        selectedTabIdRef.current = id;
        setSelectedTabId(id);
    };

    const { data, isLoading, error, isError } = useQuery<PadResponse, Error>({
        queryKey: ['padTabs'],
        queryFn: fetchUserPads,
        enabled: isAuthenticated === true,
    });

    // Effect to manage tab selection based on data changes and selectedTabId validity
    useEffect(() => {
        if (isLoading || !data?.tabs) {
            return;
        }

        // If we don't have a selectedTabId yet, use the server's activeTabId
        if (!selectedTabId && data.activeTabId) {
            updateSelectedTabId(data.activeTabId);
            return;
        }

        // Only set a tab if we don't have a selection yet. Since the
        // paginated boot, data.tabs is one index page (scratch first),
        // not the whole library: a selected pad absent from this page
        // is not an invalid selection — yanking it to tabs[0] sent a
        // just-created canvas back to the Scratch document (#348).
        // Deletion/leave mutations move the selection themselves.
        if (!selectedTabId && data.tabs.length > 0) {
            updateSelectedTabId(data.tabs[0]?.id ?? '');
        }
    }, [data, isLoading]);

    const createPadMutation = useMutation<Tab, Error, CreatePadVars | void, { previousTabsResponse?: PadResponse, tempTabId?: string, previousSelectedTabId: string }>({
        mutationFn: (vars) => {
            const { padType, displayName, data, folder, workspaceId } = normalizeCreateVars(vars);
            return createNewPad(padType, displayName, data, folder, workspaceId);
        },
        onMutate: async (vars) => {
            const { padType, displayName, folder, workspaceId } = normalizeCreateVars(vars);
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);
            const previousSelectedTabId = selectedTabIdRef.current;

            const tempTabId = `temp-${Date.now()}`;
            const tempTab: Tab = {
                id: tempTabId,
                title: displayName?.trim() || padDefaultName(padType),
                ownerId: '',
                sharingPolicy: SharingPolicy.PRIVATE,
                createdAt: new Date().toISOString(),
                updatedAt: new Date().toISOString(),
                padType,
                ...(folder ? { folder } : {}),
                ...(workspaceId ? { workspaceId } : {}),
            };

            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                const newTabs = old ? [...old.tabs, tempTab] : [tempTab];
                return {
                    ...old,
                    tabs: newTabs,
                    activeTabId: old?.activeTabId || tempTab.id, // Keep old active or use new if first
                    folders: old?.folders ?? [],
                };
            });
            updateSelectedTabId(tempTabId);

            return { ...(previousTabsResponse ? { previousTabsResponse } : {}), tempTabId, previousSelectedTabId };
        },
        onError: (err, variables, context) => {
            toastPadError('sidebar.padCreateFailed', err);
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
            // Revert selectedTabId if it was the temporary one
            if (selectedTabIdRef.current === context?.tempTabId) {
                const previousSelection = context.previousSelectedTabId
                    || context.previousTabsResponse?.activeTabId
                    || context.previousTabsResponse?.tabs[0]?.id
                    || '';
                updateSelectedTabId(previousSelection);
            }
        },
        onSuccess: (newlyCreatedTab, variables, context) => {
            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return { tabs: [newlyCreatedTab], activeTabId: newlyCreatedTab.id, folders: [] };
                const newTabs = old.tabs.map(tab =>
                    tab.id === context?.tempTabId ? newlyCreatedTab : tab
                );
                if (!newTabs.find(tab => tab.id === newlyCreatedTab.id)) {
                    newTabs.push(newlyCreatedTab);
                }
                return {
                    ...old,
                    tabs: newTabs,
                    activeTabId: old.activeTabId === context?.tempTabId ? newlyCreatedTab.id : old.activeTabId,
                    folders: old.folders ?? [],
                };
            });
            if (selectedTabIdRef.current === context?.tempTabId) {
                updateSelectedTabId(newlyCreatedTab.id);
            }
        },
        onSettled: () => {
            // Clear the shared first-page cache BEFORE invalidating:
            // the refetch reads fetchPadPage through that cache, and
            // a stale page (without the new pad) used to win the race
            // and bounce the selection back to Scratch (#348).
            notifyLibraryChanged();
            queryClient.invalidateQueries({ queryKey: ['padTabs'] });
        },
    });

    const renamePadAPI = async ({ padId, newName }: { padId: string, newName: string }): Promise<void> => {
        const response = await apiFetch(`/api/pad/${padId}/rename`, {
            method: 'PUT',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ display_name: newName }),
        });
        if (!response.ok) {
            throw await padApiError(response, 'Failed to rename pad');
        }
    };

    const renamePadMutation = useMutation<void, Error, { padId: string, newName: string }, { previousTabsResponse?: PadResponse, padId?: string, oldName?: string }>({
        mutationFn: renamePadAPI,
        onMutate: async ({ padId, newName }) => {
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);
            let oldName: string | undefined;

            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return undefined;
                const newTabs = old.tabs.map(tab => {
                    if (tab.id === padId) {
                        oldName = tab.title;
                        return { ...tab, title: newName, updatedAt: new Date().toISOString() };
                    }
                    return tab;
                });
                return { ...old, tabs: newTabs };
            });
            return { ...(previousTabsResponse ? { previousTabsResponse } : {}), padId, ...(oldName !== undefined ? { oldName } : {}) };
        },
        onError: (err, variables, context) => {
            toastPadError('sidebar.padRenameFailed', err);
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
        },
        onSettled: (data, error, variables, context) => {
            queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged();
        },
    });

    const deletePadAPI = async (padId: string): Promise<void> => {
        const response = await apiFetch(`/api/pad/${padId}`, {
            method: 'DELETE',
        });
        if (!response.ok) {
            throw await padApiError(response, 'Failed to delete pad');
        }
    };

    const deletePadMutation = useMutation<void, Error, string, { previousTabsResponse?: PadResponse, previousSelectedTabId?: string, deletedTab?: Tab }>({
        mutationFn: deletePadAPI, // padId is the variable passed to mutate
        onMutate: async (padIdToDelete) => {
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);
            const previousSelectedTabId = selectedTabId;
            let deletedTab: Tab | undefined;

            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return { tabs: [], activeTabId: '' };
                deletedTab = old.tabs.find(tab => tab.id === padIdToDelete);
                const newTabs = old.tabs.filter(tab => tab.id !== padIdToDelete);

                let newSelectedTabId = selectedTabId;
                if (selectedTabId === padIdToDelete) {
                    if (newTabs.length > 0) {
                        const currentIndex = old.tabs.findIndex(tab => tab.id === padIdToDelete);
                        newSelectedTabId = newTabs[Math.max(0, currentIndex - 1)]?.id || newTabs[0]?.id || '';
                    } else {
                        newSelectedTabId = '';
                    }
                    updateSelectedTabId(newSelectedTabId);
                }

                return {
                    ...old,
                    tabs: newTabs,
                    activeTabId: newSelectedTabId,
                };
            });
            return { ...(previousTabsResponse ? { previousTabsResponse } : {}), previousSelectedTabId, ...(deletedTab ? { deletedTab } : {}) };
        },
        onError: (err, padId, context) => {
            if (suppressDeleteToastRef.current === 0) toastPadError('sidebar.padDeleteFailed', err);
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
            if (context?.previousSelectedTabId) {
                updateSelectedTabId(context.previousSelectedTabId);
            }
        },
        onSettled: () => {
            queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged();
        },
    });

    // Bulk delete, honestly: deletions are awaited one by one (parallel
    // optimistic snapshots would resurrect each other's pads on rollback),
    // per-pad error toasts are suppressed, and the caller gets the real
    // outcome to announce — never a success toast up front.
    const deletePadsBulk = async (padIds: string[]): Promise<BulkDeleteResult> => {
        const deletedIds: string[] = [];
        const failures: BulkDeleteFailure[] = [];
        suppressDeleteToastRef.current += 1;
        try {
            for (const padId of padIds) {
                try {
                    await deletePadMutation.mutateAsync(padId);
                    deletedIds.push(padId);
                } catch (err) {
                    failures.push({ padId, reason: errorReason(err) });
                }
            }
        } finally {
            suppressDeleteToastRef.current -= 1;
        }
        return { deletedIds, failures };
    };

    const updateSharingPolicyAPI = async ({ padId, policy }: { padId: string, policy: string }): Promise<void> => {
        const response = await apiFetch(`/api/pad/${padId}/sharing`, {
            method: 'PUT',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ policy }),
        });
        if (!response.ok) {
            throw await padApiError(response, 'Failed to update sharing policy');
        }
    };

    const updateSharingPolicyMutation = useMutation<void, Error, { padId: string, policy: string }, { previousTabsResponse?: PadResponse }>({
        mutationFn: updateSharingPolicyAPI,
        onMutate: async ({ padId, policy }) => {
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);

            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return undefined;
                const newTabs = old.tabs.map(tab => {
                    if (tab.id === padId) {
                        return { ...tab, updatedAt: new Date().toISOString() };
                    }
                    return tab;
                });
                return { ...old, tabs: newTabs };
            });
            return { ...(previousTabsResponse ? { previousTabsResponse } : {}) };
        },
        onError: (err, variables, context) => {
            toastPadError('sidebar.padSharingFailed', err);
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
        },
        onSettled: () => {
            queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged();
        },
    });

    const leaveSharedPadAPI = async (padId: string): Promise<void> => {
        const response = await apiFetch(`/api/users/close/${padId}`, {
            method: 'DELETE',
            // Add headers if necessary, e.g., Authorization
        });
        if (!response.ok) {
            throw await padApiError(response, 'Failed to leave shared pad');
        }
    };

    const leaveSharedPadMutation = useMutation<void, Error, string, { previousTabsResponse?: PadResponse, previousSelectedTabId?: string, leftPadId?: string }>({
        mutationFn: leaveSharedPadAPI,
        onMutate: async (padIdToLeave) => {
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);
            const previousSelectedTabId = selectedTabId;

            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return { tabs: [], activeTabId: '' };
                const newTabs = old.tabs.filter(tab => tab.id !== padIdToLeave);

                let newSelectedTabId = selectedTabId;
                if (selectedTabId === padIdToLeave) {
                    if (newTabs.length > 0) {
                        const currentIndex = old.tabs.findIndex(tab => tab.id === padIdToLeave);
                        newSelectedTabId = newTabs[Math.max(0, currentIndex - 1)]?.id || newTabs[0]?.id || '';
                    } else {
                        newSelectedTabId = '';
                    }
                    updateSelectedTabId(newSelectedTabId);
                }

                return {
                    ...old,
                    tabs: newTabs,
                    activeTabId: newSelectedTabId,
                };
            });
            return { ...(previousTabsResponse ? { previousTabsResponse } : {}), previousSelectedTabId, leftPadId: padIdToLeave };
        },
        onSuccess: (data, padId, context) => {
            const tabLeft = context?.previousTabsResponse?.tabs.find(t => t.id === context.leftPadId);
            if (typeof capture !== 'undefined') {
                capture("pad_left", { padId: context.leftPadId, padName: tabLeft?.title || "" });
            }
        },
        onError: (err, padId, context) => {
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
            if (context?.previousSelectedTabId) {
                updateSelectedTabId(context.previousSelectedTabId);
            }
            toastPadError('sidebar.padLeaveFailed', err);
        },
        onSettled: () => {
            queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged();
        },
    });

    const selectTab = async (tabId: string, knownTab?: Tab) => {
        // A pad picked from a dashboard/sidebar/Cmd+K page may not
        // be in the shell's known-tabs page yet: merge its summary
        // first so the editor knows its type/title/theme at once.
        // Callers that only have an id (search hits, digest) get
        // the same merge from one bounded ids page.
        const current = queryClient.getQueryData<PadResponse>(['padTabs']);
        if (tabId && !current?.tabs.some(tab => tab.id === tabId)) {
            const tab = knownTab ?? await fetchPadPage({ ids: [tabId], limit: 1 })
                .then(page => page.items[0])
                .catch(() => undefined);
            if (tab) {
                queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                    if (!old) return { tabs: [tab], activeTabId: tab.id, folders: [] };
                    if (old.tabs.some(t => t.id === tab.id)) return old;
                    return { ...old, tabs: [...old.tabs, tab] };
                });
            }
        }
        updateSelectedTabId(tabId);
    };

    const updateThemeAPI = async ({ padId, theme }: { padId: string; theme: 'light' | 'dark' | null }): Promise<void> => {
        const res = await apiFetch(`/api/pad/${padId}/theme`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ theme }),
        });
        if (!res.ok) throw await padApiError(res, 'Failed to update theme');
    };

    const updateThemeMutation = useMutation<void, Error, { padId: string; theme: 'light' | 'dark' | null }, { previousTabsResponse?: PadResponse }>({
        mutationFn: updateThemeAPI,
        onMutate: async ({ padId, theme }) => {
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);
            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return undefined;
                return { ...old, tabs: old.tabs.map(t => {
                    if (t.id !== padId) return t;
                    const { theme: _previousTheme, ...rest } = t;
                    return theme ? { ...rest, theme } : rest;
                }) };
            });
            return { ...(previousTabsResponse ? { previousTabsResponse } : {}) };
        },
        onError: (err, _vars, context) => {
            toastPadError('sidebar.padThemeFailed', err);
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
        },
        onSettled: () => {
            queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged();
        },
    });

    const updateTagsAPI = async ({ padId, tags }: { padId: string; tags: string[] }): Promise<void> => {
        const res = await apiFetch(`/api/pad/${padId}/tags`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tags }),
        });
        if (!res.ok) throw await padApiError(res, 'Failed to update tags');
    };

    const updateTagsMutation = useMutation<void, Error, { padId: string; tags: string[] }, { previousTabsResponse?: PadResponse }>({
        mutationFn: updateTagsAPI,
        onMutate: async ({ padId, tags }) => {
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);
            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return undefined;
                return { ...old, tabs: old.tabs.map(t => t.id === padId ? { ...t, tags } : t) };
            });
            return { ...(previousTabsResponse ? { previousTabsResponse } : {}) };
        },
        onError: (err, _vars, context) => {
            toastPadError('sidebar.padTagsFailed', err);
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
        },
        onSettled: () => { queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged(); },
    });

    const updateFolderAPI = async ({ padId, folder }: { padId: string; folder: string | null }): Promise<void> => {
        const res = await apiFetch(`/api/pad/${padId}/folder`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ folder }),
        });
        if (!res.ok) throw await padApiError(res, 'Failed to update folder');
    };

    const updateFolderMutation = useMutation<void, Error, { padId: string; folder: string | null }, { previousTabsResponse?: PadResponse }>({
        mutationFn: updateFolderAPI,
        onMutate: async ({ padId, folder }) => {
            await queryClient.cancelQueries({ queryKey: ['padTabs'] });
            const previousTabsResponse = queryClient.getQueryData<PadResponse>(['padTabs']);
            queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
                if (!old) return undefined;
                return { ...old, tabs: old.tabs.map(t => {
                    if (t.id !== padId) return t;
                    const { folder: _previousFolder, ...rest } = t;
                    return folder ? { ...rest, folder } : rest;
                }) };
            });
            return { ...(previousTabsResponse ? { previousTabsResponse } : {}) };
        },
        onError: (err, _vars, context) => {
            toastPadError('sidebar.padFolderFailed', err);
            if (context?.previousTabsResponse) {
                queryClient.setQueryData<PadResponse>(['padTabs'], context.previousTabsResponse);
            }
        },
        onSettled: () => { queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged(); },
    });

    const [foldersLoading, setFoldersLoading] = useState(false);
    const [foldersFailed, setFoldersFailed] = useState(false);
    const loadMoreFolders = async () => {
        const cursor = data?.foldersCursor;
        if (!cursor || foldersLoading) return;
        setFoldersLoading(true);
        setFoldersFailed(false);
        try {
            const response = await apiFetch(pageUrl('/api/users/folders', cursor));
            if (!response.ok) throw new Error(String(response.status));
            const page: ListPage & { folders: string[] } = await response.json();
            queryClient.setQueryData<PadResponse>(['padTabs'], old => {
                if (!old || old.foldersCursor !== cursor) return old;
                const folders = appendUnique(old.folders ?? [], page.folders,
                    // Fold per code point to avoid contextual final sigma. Dotless i
                    // stays distinct in Python casefold, and both sharp S forms expand.
                    name => Array.from(name, ch => ch === 'ı' ? ch :
                        ch.toLowerCase().toUpperCase().toLowerCase()).join(''));
                return { ...old, folders, foldersTotal: page.total ?? folders.length,
                    foldersCursor: page.has_more ? page.next_cursor : null };
            });
        } catch {
            setFoldersFailed(true);
        } finally {
            setFoldersLoading(false);
        }
    };

    const createFolderMutation = useMutation<{ folders: string[] }, Error, string>({
        mutationFn: async (name) => {
            const res = await apiFetch('/api/users/folders', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name }),
            });
            if (!res.ok) throw new Error(i18n.t('errors.folderCreate'));
            return res.json();
        },
        onSuccess: ({ folders }) => {
            queryClient.setQueryData<PadResponse>(['padTabs'], old => old ? { ...old, folders, foldersTotal: folders.length, foldersCursor: null } : old);
            notifyLibraryChanged();
        },
    });

    // Folder rename/delete: the server moves pads (trashed included),
    // folder grants and share links together; deleting a folder moves
    // its pads to the root, it never deletes them. Server detail (e.g.
    // the 409 on a name collision) is surfaced, not swallowed.
    const folderRequest = async (
        method: 'PUT' | 'DELETE', body: { folder: string; name?: string },
    ): Promise<{ folders: string[]; pads_moved_to_root?: number }> => {
        const res = await apiFetch('/api/users/folders', {
            method, headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        if (!res.ok) {
            const detail = await res.json().catch(() => null);
            throw new Error(
                typeof detail?.detail === 'string'
                    ? detail.detail
                    : 'Folder update failed',
            );
        }
        return res.json();
    };
    const onFolderSuccess = ({ folders }: { folders: string[] }) => {
        queryClient.setQueryData<PadResponse>(['padTabs'],
            old => old ? { ...old, folders, foldersTotal: folders.length, foldersCursor: null } : old);
        queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged();
    };
    const renameFolderMutation = useMutation({
        mutationFn: (body: { folder: string; name: string }) =>
            folderRequest('PUT', body),
        onSuccess: onFolderSuccess,
    });
    const deleteFolderMutation = useMutation({
        mutationFn: (body: { folder: string }) => folderRequest('DELETE', body),
        onSuccess: onFolderSuccess,
    });

    const createDailyNote = async () => {
        let res: Response;
        try {
            res = await apiFetch('/api/pad/daily');
        } catch (err) {
            toastPadError('sidebar.dailyNoteFailed', err);
            return;
        }
        if (!res.ok) {
            toastPadError('sidebar.dailyNoteFailed', await padApiError(res, 'Failed to open daily note'));
            return;
        }
        const data = await res.json();
        const dailyTab: Tab = {
            id: data.id,
            title: data.display_name,
            ownerId: data.owner_id,
            sharingPolicy: data.sharing_policy as SharingPolicy,
            createdAt: data.created_at,
            updatedAt: data.updated_at,
            ...(data.theme ? { theme: data.theme as 'light' | 'dark' } : {}),
            isScratch: !!data.is_scratch,
            padType: 'document',
            ...(data.folder ? { folder: data.folder } : {}),
        };
        queryClient.setQueryData<PadResponse>(['padTabs'], (old) => {
            if (!old) return { tabs: [dailyTab], activeTabId: dailyTab.id, folders: [] };
            const existing = old.tabs.find(t => t.id === dailyTab.id);
            return {
                ...old,
                tabs: existing ? old.tabs : [...old.tabs, dailyTab],
                activeTabId: old.activeTabId,
                folders: old.folders ?? [],
            };
        });
        updateSelectedTabId(dailyTab.id);
        queryClient.invalidateQueries({ queryKey: ['padTabs'] });
            notifyLibraryChanged();
    };

    return {
        tabs: data?.tabs ?? [],
        folders: data?.folders ?? [],
        foldersTotal: data?.foldersTotal ?? data?.folders?.length ?? 0,
        foldersCursor: data?.foldersCursor ?? null,
        foldersLoading, foldersFailed, loadMoreFolders,
        selectedTabId: selectedTabId || data?.activeTabId || '',
        isLoading,
        error,
        isError,
        createNewPad: () => createPadMutation.mutate('canvas'),
        createNewPadAsync: () => createPadMutation.mutateAsync('canvas'),
        createNewDocument: () => createPadMutation.mutate('document'),
        createNewDocumentAsync: () => createPadMutation.mutateAsync('document'),
        // Cmd+K create-from-search: same creation flow (current
        // workspace scope, optimistic tab, selection), titled upfront
        // so no rename round-trip can clobber it.
        createDocumentWithTitleAsync: (title: string) =>
            createPadMutation.mutateAsync({ padType: 'document', displayName: title }),
        // Cmd+K blank-canvas twin of the above: same flow, canvas type.
        createCanvasWithTitleAsync: (title: string) =>
            createPadMutation.mutateAsync({ padType: 'canvas', displayName: title }),
        // Canvas template: the scene is sent with the creation request
        // (atomic server-side), never applied after a delay.
        createCanvasFromTemplateAsync: (displayName: string, data: Record<string, unknown>) =>
            createPadMutation.mutateAsync({ padType: 'canvas', displayName, data }),
        // #346: create directly inside a folder ("ici"), filed at
        // birth in the folder's home workspace -- never create at
        // the root then move, so no window shows it unfiled or in
        // the wrong space.
        createCanvasInFolderAsync: (folder: string, workspaceId?: string | null) =>
            createPadMutation.mutateAsync({ padType: 'canvas', folder, workspaceId }),
        createDocumentInFolderAsync: (folder: string, workspaceId?: string | null) =>
            createPadMutation.mutateAsync({ padType: 'document', folder, workspaceId }),
        createNewKanban: () => createPadMutation.mutateAsync('kanban'),
        createNewDatabase: () => createPadMutation.mutateAsync('database'),
        createNewGantt: () => createPadMutation.mutateAsync('gantt'),
        createNewLatex: () => createPadMutation.mutateAsync('latex'),
        createDailyNote,
        duplicatePad: async (padId: string, displayName: string) => {
            try {
                const response = await apiFetch(`/api/pad/${padId}/duplicate`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ display_name: displayName }),
                });
                if (!response.ok) throw await padApiError(response, 'Failed to duplicate pad');
                const copy: NewPadApiResponse = await response.json();
                const tab: Tab = {
                    id: copy.id,
                    title: copy.display_name,
                    ownerId: copy.owner_id,
                    sharingPolicy: copy.sharing_policy as SharingPolicy,
                    createdAt: copy.created_at,
                    updatedAt: copy.updated_at,
                    padType: (copy.pad_type as Tab['padType']) || 'document',
                    ...(copy.folder ? { folder: copy.folder } : {}),
                    ...(copy.workspace_id ? { workspaceId: copy.workspace_id } : {}),
                };
                queryClient.setQueryData<PadResponse>(['padTabs'], (old) => old ? {
                    ...old,
                    tabs: old.tabs.some(t => t.id === tab.id) ? old.tabs : [...old.tabs, tab],
                } : old);
                updateSelectedTabId(tab.id);
                queryClient.invalidateQueries({ queryKey: ['padTabs'] });
                notifyLibraryChanged();
                return tab;
            } catch (err) {
                toastPadError('contextMenu.duplicateFailed', err);
                return null;
            }
        },
        isCreating: createPadMutation.isPending,
        renamePad: renamePadMutation.mutate,
        isRenaming: renamePadMutation.isPending,
        deletePad: deletePadMutation.mutate,
        deletePadsBulk,
        isDeleting: deletePadMutation.isPending,
        leaveSharedPad: leaveSharedPadMutation.mutate,
        isLeavingSharedPad: leaveSharedPadMutation.isPending,
        updateSharingPolicy: updateSharingPolicyMutation.mutate,
        isUpdatingSharingPolicy: updateSharingPolicyMutation.isPending,
        updateTheme: updateThemeMutation.mutate,
        updateTags: updateTagsMutation.mutate,
        updateFolder: updateFolderMutation.mutate,
        createFolder: createFolderMutation.mutateAsync,
        renameFolder: (folder: string, name: string) =>
            renameFolderMutation.mutateAsync({ folder, name }),
        deleteFolder: (folder: string) =>
            deleteFolderMutation.mutateAsync({ folder }),
        selectTab,
        refetchTabs: () => queryClient.invalidateQueries({ queryKey: ['padTabs'] }),
    };
};
