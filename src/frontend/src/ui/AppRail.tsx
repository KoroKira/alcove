import React from 'react';
import { Home, Search, MessageCircle, Network, GraduationCap, Bookmark, Plus, PanelLeft, Palette, Link as LinkIcon, Trash2 } from 'lucide-react';
import { IconButton } from './primitives';
import './AppRail.scss';

type Destination = 'home' | 'search' | 'chat' | 'graph' | 'review' | 'favorites' | 'trash' | null;

interface Props {
  active: Destination;
  sidebarCollapsed: boolean;
  reviewCount?: number | undefined;
  onHome: () => void; onSearch: () => void; onChat: () => void;
  onGraph: () => void; onReview: () => void; onFavorites: () => void;
  onTrash?: (() => void) | undefined;
  onAdd: () => void; onToggleSidebar: () => void; onTheme: () => void;
}

const AppRail: React.FC<Props> = ({ active, sidebarCollapsed, reviewCount = 0, onHome, onSearch, onChat, onGraph, onReview, onFavorites, onTrash, onAdd, onToggleSidebar, onTheme }) => {
  const item = (id: Exclude<Destination, null>, label: string, icon: React.ReactNode, onClick: () => void, badge?: number) => (
    <IconButton label={label} className={`app-rail__item${active === id ? ' app-rail__item--active' : ''}`} onClick={onClick} aria-current={active === id ? 'page' : undefined}>
      {icon}{badge ? <span className="app-rail__badge">{badge > 99 ? '99+' : badge}</span> : null}<span className="app-rail__tip">{label}</span>
    </IconButton>
  );
  return (
    <nav className="app-rail" aria-label="Navigation principale">
      <div className="app-rail__brand" title="Alcove"><LinkIcon size={20} /></div>
      <button className="app-rail__add" onClick={onAdd} title="Ajouter à Alcove" aria-label="Ajouter à Alcove" data-focus-return="add"><Plus size={21} /></button>
      <div className="app-rail__group">
        {item('home', 'Accueil', <Home size={19} />, onHome)}
        {item('search', 'Rechercher ou lancer une commande (⌘K)', <Search size={19} />, onSearch)}
        {item('chat', 'Assistant', <MessageCircle size={19} />, onChat)}
        {item('graph', 'Graphe', <Network size={19} />, onGraph)}
        {item('review', 'Révisions', <GraduationCap size={19} />, onReview, reviewCount)}
        {item('favorites', 'À lire / favoris', <Bookmark size={19} />, onFavorites)}
        {onTrash && item('trash', 'Corbeille', <Trash2 size={19} />, onTrash)}
      </div>
      <div className="app-rail__spacer" />
      <IconButton label="Afficher les fichiers" className={`app-rail__item${sidebarCollapsed ? '' : ' app-rail__item--active'}`} onClick={onToggleSidebar}><PanelLeft size={19} /><span className="app-rail__tip">Fichiers</span></IconButton>
      <IconButton label="Apparence" className="app-rail__item" onClick={onTheme}><Palette size={19} /><span className="app-rail__tip">Apparence</span></IconButton>
    </nav>
  );
};
export default AppRail;
