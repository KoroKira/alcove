import React, { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiRequest } from "../api/client";
import { Button } from "./primitives";
import "./WorkspaceAccessSection.scss";

/**
 * "Qui a accès à quoi" — workspace access overview, read-only
 * (collaboration lot 1, tranche 0). The backend scopes everything to
 * the caller: pads they may read, full grantee detail only on pads
 * they may share, active guest links, workspace-bound agents (all for
 * a workspace admin/owner, their own otherwise). This section only
 * renders that answer in plain language; it changes no right.
 */

interface AccessUser {
  user_id: string | null;
  username: string | null;
  name: string | null;
  email: string | null;
}

interface AccessEntry extends AccessUser {
  role: string;
  source: "owner" | "pad" | "folder" | "legacy_whitelist" | "public";
  folder: string | null;
  expires_at: string | null;
  granted_by: AccessUser | null;
  active: boolean;
  capped_by_public?: boolean;
}

interface AccessLink {
  role: string;
  target:
    | { kind: "pad"; pad_id: string; title: string | null }
    | { kind: "folder"; folder: string; owner: AccessUser };
  expires_at: string | null;
  created_by: AccessUser | null;
  created_at: string | null;
}

interface AccessPad {
  pad_id: string;
  title: string;
  pad_type: string;
  folder: string | null;
  sharing_policy: string;
  owner: AccessUser;
  can_share: boolean;
  my_access: AccessEntry | null;
  access: AccessEntry[] | null;
  inactive_grants: AccessEntry[] | null;
  links: AccessLink[] | null;
}

interface AccessAgent {
  kind: "mcp" | "api";
  name: string | null;
  owner: AccessUser;
  scopes: string[];
  expires_at: string | null;
  require_approval: boolean;
  delegation_depth: number;
  delegated: boolean;
  daily_call_limit: number | null;
  daily_write_limit: number | null;
  daily_pad_limit: number | null;
}

interface AccessOverview {
  workspace: { id: string; name: string; my_role: string; can_govern: boolean };
  current_user_id: string;
  pads: AccessPad[];
  pads_offset: number;
  pads_has_more: boolean;
  folder_links: AccessLink[];
  agents: AccessAgent[];
}

const PAGE_SIZE = 100;

const userLabel = (user: AccessUser | null): string =>
  user?.name || user?.username || user?.email || "—";

const WorkspaceAccessSection: React.FC<{ workspaceId: string }> = ({
  workspaceId,
}) => {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<AccessOverview | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);

  const load = useCallback(
    async (offset: number): Promise<AccessOverview> =>
      apiRequest<AccessOverview>(
        `/api/workspaces/${workspaceId}/access?pads_limit=${PAGE_SIZE}&pads_offset=${offset}`,
      ),
    [workspaceId],
  );

  useEffect(() => {
    if (!open || data !== null) return;
    let cancelled = false;
    load(0)
      .then((overview) => {
        if (!cancelled) {
          setData(overview);
          setLoadError(false);
        }
      })
      .catch(() => {
        if (!cancelled) setLoadError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [open, data, load]);

  const loadMore = async () => {
    if (!data || loadingMore) return;
    setLoadingMore(true);
    try {
      const next = await load(data.pads_offset + data.pads.length);
      setData({
        ...next,
        pads: [...data.pads, ...next.pads],
      });
    } catch {
      setLoadError(true);
    } finally {
      setLoadingMore(false);
    }
  };

  const formatDate = (value: string): string =>
    new Date(value).toLocaleDateString(i18n.language, {
      day: "numeric",
      month: "short",
      year: "numeric",
    });

  const roleLabel = (role: string): string =>
    t(`share.role.${role}`, { defaultValue: role });

  const sourceLabel = (entry: AccessEntry): string => {
    switch (entry.source) {
      case "owner":
        return t("workspaces.access.sourceOwner");
      case "pad":
        return t("workspaces.access.sourcePad");
      case "folder":
        return t("workspaces.access.sourceFolder", {
          folder: entry.folder ?? "",
        });
      case "legacy_whitelist":
        return t("workspaces.access.sourceLegacy");
      case "public":
        return t("workspaces.access.sourcePublic");
    }
  };

  const entryMeta = (entry: AccessEntry): string => {
    const parts = [sourceLabel(entry)];
    if (entry.capped_by_public) parts.push(t("workspaces.access.cappedPublic"));
    if (entry.expires_at) {
      parts.push(
        entry.active
          ? t("workspaces.access.until", { date: formatDate(entry.expires_at) })
          : t("workspaces.access.expiredOn", {
              date: formatDate(entry.expires_at),
            }),
      );
    } else if (entry.active && entry.source !== "owner" && entry.source !== "public") {
      parts.push(t("workspaces.access.noExpiry"));
    }
    if (entry.granted_by) {
      parts.push(
        t("workspaces.access.grantedBy", { name: userLabel(entry.granted_by) }),
      );
    }
    return parts.join(" · ");
  };

  const renderEntry = (entry: AccessEntry, key: string) => (
    <li key={key} className="ws-access__row">
      <span className="ws-access__who">
        {entry.source === "public" && !entry.user_id
          ? t("workspaces.access.everyone")
          : userLabel(entry)}
      </span>
      <span className="ws-access__role">{roleLabel(entry.role)}</span>
      <span className="ws-access__meta">{entryMeta(entry)}</span>
    </li>
  );

  const renderLink = (link: AccessLink, key: string) => (
    <li key={key} className="ws-access__row">
      <span className="ws-access__who">
        {link.target.kind === "pad"
          ? t("workspaces.access.linkPad", { title: link.target.title ?? "" })
          : t("workspaces.access.linkFolder", { folder: link.target.folder })}
      </span>
      <span className="ws-access__role">{roleLabel(link.role)}</span>
      <span className="ws-access__meta">
        {[
          link.expires_at
            ? t("workspaces.access.until", { date: formatDate(link.expires_at) })
            : t("workspaces.access.noExpiry"),
          link.created_by
            ? t("workspaces.access.grantedBy", {
                name: userLabel(link.created_by),
              })
            : null,
        ]
          .filter(Boolean)
          .join(" · ")}
      </span>
    </li>
  );


  // Access review: what expires soon or already expired, derived from
  // the overview already loaded. Read-only, like the rest of the page.
  const reviewItems = (overview: AccessOverview): string[] => {
    const horizon = Date.now() + 30 * 24 * 60 * 60 * 1000;
    const items: string[] = [];
    const consider = (label: string, expiresAt: string | null, active: boolean) => {
      if (!expiresAt) return;
      const at = new Date(expiresAt).getTime();
      if (!active || at <= Date.now()) {
        items.push(t("workspaces.access.reviewExpired", {
          label, date: formatDate(expiresAt),
        }));
      } else if (at <= horizon) {
        items.push(t("workspaces.access.reviewExpires", {
          label, date: formatDate(expiresAt),
        }));
      }
    };
    for (const pad of overview.pads) {
      const entries = pad.can_share && pad.access
        ? [...pad.access, ...(pad.inactive_grants ?? [])]
        : pad.my_access ? [pad.my_access] : [];
      for (const entry of entries) {
        if (entry.source === "owner" || entry.source === "public") continue;
        consider(`${userLabel(entry)} · ${pad.title}`, entry.expires_at, entry.active);
      }
      for (const link of pad.links ?? []) {
        consider(
          t("workspaces.access.linkPad", { title: pad.title }),
          link.expires_at, true);
      }
    }
    for (const link of overview.folder_links) {
      if (link.target.kind === "folder") {
        consider(
          t("workspaces.access.linkFolder", { folder: link.target.folder }),
          link.expires_at, true);
      }
    }
    for (const agent of overview.agents) {
      consider(agent.name || t("workspaces.access.unnamedAgent"),
        agent.expires_at, true);
    }
    return items;
  };

  return (
    <section className="ws-settings__section ws-access">
      <div className="ws-access__head">
        <h3 className="ws-settings__heading">{t("workspaces.access.title")}</h3>
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? t("workspaces.access.hide") : t("workspaces.access.show")}
        </Button>
      </div>
      {open ? (
        <>
          <p className="ws-settings__hint">{t("workspaces.access.intro")}</p>
          {loadError ? (
            <div className="ws-settings__error" role="alert">
              <span>{t("workspaces.access.loadError")}</span>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setLoadError(false);
                  setData(null);
                }}
              >
                {t("common.retry")}
              </Button>
            </div>
          ) : data === null ? (
            <p className="ws-settings__hint">{t("common.loading")}</p>
          ) : (
            <>

              <h4 className="ws-access__subhead">
                {t("workspaces.access.reviewTitle")}
              </h4>
              {reviewItems(data).length === 0 ? (
                <p className="ws-settings__hint">
                  {t("workspaces.access.reviewEmpty")}
                </p>
              ) : (
                <ul className="ws-access__rows">
                  {reviewItems(data).map((item, index) => (
                    <li key={`review-${index}`} className="ws-access__row">
                      <span className="ws-access__meta">{item}</span>
                    </li>
                  ))}
                </ul>
              )}

              <h4 className="ws-access__subhead">
                {t("workspaces.access.padsTitle")}
              </h4>
              {data.pads.length === 0 ? (
                <p className="ws-settings__hint">
                  {t("workspaces.access.padsEmpty")}
                </p>
              ) : (
                <ul className="ws-access__pads">
                  {data.pads.map((pad) => (
                    <li key={pad.pad_id} className="ws-access__pad">
                      <div className="ws-access__pad-head">
                        <span className="ws-access__pad-title">{pad.title}</span>
                        {pad.folder ? (
                          <span className="ws-access__meta">
                            {t("workspaces.access.inFolder", {
                              folder: pad.folder,
                            })}
                          </span>
                        ) : null}
                      </div>
                      {pad.can_share && pad.access ? (
                        <>
                          <ul className="ws-access__rows">
                            {pad.access.map((entry, index) =>
                              renderEntry(entry, `${pad.pad_id}-a-${index}`),
                            )}
                            {(pad.inactive_grants ?? []).map((entry, index) =>
                              renderEntry(entry, `${pad.pad_id}-i-${index}`),
                            )}
                          </ul>
                          {pad.links && pad.links.length > 0 ? (
                            <ul className="ws-access__rows">
                              {pad.links.map((link, index) =>
                                renderLink(link, `${pad.pad_id}-l-${index}`),
                              )}
                            </ul>
                          ) : null}
                        </>
                      ) : pad.my_access ? (
                        <>
                          <ul className="ws-access__rows">
                            {renderEntry(pad.my_access, `${pad.pad_id}-me`)}
                          </ul>
                          <p className="ws-settings__hint">
                            {t("workspaces.access.onlyMine")}
                          </p>
                        </>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
              {data.pads_has_more ? (
                <Button
                  size="sm"
                  variant="ghost"
                  loading={loadingMore}
                  onClick={() => void loadMore()}
                >
                  {t("workspaces.access.loadMore")}
                </Button>
              ) : null}

              {data.folder_links.length > 0 ? (
                <>
                  <h4 className="ws-access__subhead">
                    {t("workspaces.access.folderLinksTitle")}
                  </h4>
                  <ul className="ws-access__rows">
                    {data.folder_links.map((link, index) =>
                      renderLink(link, `folder-link-${index}`),
                    )}
                  </ul>
                </>
              ) : null}

              <h4 className="ws-access__subhead">
                {t("workspaces.access.agentsTitle")}
              </h4>
              <p className="ws-settings__hint">
                {data.workspace.can_govern
                  ? t("workspaces.access.agentsGovernHint")
                  : t("workspaces.access.agentsOwnHint")}
              </p>
              {data.agents.length === 0 ? (
                <p className="ws-settings__hint">
                  {t("workspaces.access.agentsEmpty")}
                </p>
              ) : (
                <ul className="ws-access__rows">
                  {data.agents.map((agent, index) => (
                    <li key={`agent-${index}`} className="ws-access__row">
                      <span className="ws-access__who">
                        {agent.name || t("workspaces.access.unnamedAgent")}
                      </span>
                      <span className="ws-access__role">
                        {agent.kind === "mcp"
                          ? t("workspaces.access.agentMcp")
                          : t("workspaces.access.agentApi")}
                      </span>
                      <span className="ws-access__meta">
                        {[
                          t("workspaces.access.agentOwner", {
                            name: userLabel(agent.owner),
                          }),
                          agent.scopes.join(", "),
                          agent.require_approval
                            ? t("workspaces.access.agentApproval")
                            : null,
                          agent.delegated
                            ? t("workspaces.access.agentDelegated", {
                                depth: agent.delegation_depth,
                              })
                            : null,
                          agent.expires_at
                            ? t("workspaces.access.until", {
                                date: formatDate(agent.expires_at),
                              })
                            : t("workspaces.access.noExpiry"),
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </>
      ) : null}
    </section>
  );
};

export default WorkspaceAccessSection;
