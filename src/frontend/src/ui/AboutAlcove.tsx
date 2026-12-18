import React from "react";
import { useTranslation } from "react-i18next";
import { APP_VERSION, shortBuildId } from "../lib/appVersion";

/**
 * Settings > About (issue #271): the client can see exactly which
 * version and build this instance runs, and where security fixes are
 * announced. Read-only, no phone-home: the support window itself lives
 * in support.json / docs/VERSIONS_SUPPORT.md in the repository.
 */
const AboutAlcove: React.FC = () => {
  const { t } = useTranslation();
  return (
    <div className="settings-dialog__section" data-testid="about-alcove">
      <h3 className="settings-dialog__section-title">{t("settings.about")}</h3>
      <p className="settings-dialog__about-version">
        {t("settings.version", { version: APP_VERSION })}
        <span className="settings-dialog__about-build">
          {t("settings.build", { build: shortBuildId() })}
        </span>
      </p>
      <p className="settings-dialog__hint">{t("settings.supportHint")}</p>
    </div>
  );
};

export default AboutAlcove;
