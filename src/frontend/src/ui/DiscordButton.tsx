import React from "react";
import { useTranslation } from "react-i18next";
import DiscordIcon from "../icons/DiscordIcon";
import "./DiscordButton.scss";
const DISCORD_URL = "https://discord.gg/NnXSESxWpA";

const DiscordButton: React.FC = () => {
  const { t } = useTranslation();
  const handleClick = () => {
    window.open(DISCORD_URL, "_blank", "noopener,noreferrer");
  };

  return (
    <button
      className="discord-button"
      onClick={handleClick}
      aria-label={t('common.joinDiscord')}
      type="button"
      style={{ padding: 0, width: "2.5rem" }}
    >
      <DiscordIcon 
        width={24} 
        height={24} 
        fill="#fff" 
        className="discord-icon"
      />
    </button>
  );
};

export default DiscordButton;
