import React, { useState } from 'react';
import { Inbox, Moon, Plus, Search, Settings, Sun, Trash2 } from 'lucide-react';
import { applyTheme, getTheme } from '../../themes';
import { Badge, Button, Dialog, EmptyState, IconButton, Input, Kbd, Menu, Select, Skeleton, ToastProvider, useToast } from './index';
import './primitives.scss';

/**
 * Internal design-system playground (dev only, /dev/design).
 * Shows every primitive in the current theme; toggle light/dark above.
 */
function PlaygroundBody() {
  const { toast } = useToast();
  const [dialogOpen, setDialogOpen] = useState(false);
  const [padType, setPadType] = useState('document');
  const [dark, setDark] = useState(() => document.documentElement.getAttribute('data-dark') === '1');

  const toggleTheme = () => {
    const next = !dark;
    setDark(next);
    applyTheme(getTheme(next ? 'pad-dark' : 'pad-light'));
  };

  const section: React.CSSProperties = {
    background: 'var(--ap-bg0)',
    border: '1px solid var(--ap-bg2)',
    borderRadius: 'var(--ap-radius-xl)',
    padding: 'var(--ap-space-6)',
    display: 'flex',
    flexDirection: 'column',
    gap: 'var(--ap-space-4)',
  };
  const heading: React.CSSProperties = {
    margin: 0,
    fontSize: 'var(--ap-text-md)',
    fontWeight: 'var(--ap-weight-semibold)' as React.CSSProperties['fontWeight'],
    color: 'var(--ap-text0)',
  };
  const row: React.CSSProperties = { display: 'flex', gap: 'var(--ap-space-3)', flexWrap: 'wrap', alignItems: 'center' };

  return (
    <div
      style={{
        minHeight: '100dvh',
        overflow: 'auto',
        background: 'var(--ap-bg1)',
        color: 'var(--ap-text0)',
        fontFamily: 'var(--ap-font-ui)',
        padding: 'var(--ap-space-6)',
        boxSizing: 'border-box',
      }}
    >
      <div style={{ maxWidth: 880, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 'var(--ap-space-5)' }}>
        <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--ap-space-4)' }}>
          <div>
            <h1 style={{ margin: 0, fontSize: 'var(--ap-text-xl)', lineHeight: 'var(--ap-leading-tight)' }}>
              Alcove — primitives UI
            </h1>
            <p style={{ margin: 'var(--ap-space-1) 0 0', color: 'var(--ap-text1)', fontSize: 'var(--ap-text-sm)' }}>
              Tokens --ap-* uniquement, zéro hex. Thème {dark ? 'sombre' : 'clair'}.
            </p>
          </div>
          <Button variant="ghost" onClick={toggleTheme}>
            {dark ? <Sun size={16} aria-hidden="true" /> : <Moon size={16} aria-hidden="true" />}
            {dark ? 'Clair' : 'Sombre'}
          </Button>
        </header>

        <section style={section}>
          <h2 style={heading}>Button</h2>
          <div style={row}>
            <Button>Primaire</Button>
            <Button variant="ghost">Ghost</Button>
            <Button variant="danger">
              <Trash2 size={16} aria-hidden="true" /> Supprimer
            </Button>
            <Button loading>Chargement</Button>
            <Button disabled>Désactivé</Button>
          </div>
          <div style={row}>
            <Button size="sm">Petit</Button>
            <Button size="md">Moyen</Button>
            <Button size="lg">
              <Plus size={16} aria-hidden="true" /> Grand
            </Button>
            <IconButton label="Rechercher" bordered>
              <Search aria-hidden="true" />
            </IconButton>
            <IconButton label="Réglages">
              <Settings aria-hidden="true" />
            </IconButton>
          </div>
        </section>

        <section style={section}>
          <h2 style={heading}>Input</h2>
          <Input label="Titre du pad" placeholder="Ex. Notes de réunion" hint="Visible par les membres du workspace." />
          <Input label="Email" type="email" defaultValue="pas-un-email" error="Adresse email invalide." />
          <Input label="Désactivé" disabled defaultValue="Lecture seule" />
        </section>

        <section style={section}>
          <h2 style={heading}>Select &amp; Menu</h2>
          <div style={row}>
            <div style={{ minWidth: 240 }}>
              <Select
                label="Type de pad"
                value={padType}
                onChange={setPadType}
                options={[
                  { value: 'document', label: 'Document' },
                  { value: 'canvas', label: 'Canvas' },
                  { value: 'kanban', label: 'Kanban' },
                  { value: 'latex', label: 'LaTeX' },
                ]}
              />
            </div>
            <Menu
              label="Actions"
              ariaLabel="Actions du pad"
              items={[
                { id: 'rename', label: 'Renommer', shortcut: 'F2', onSelect: () => toast({ message: 'Renommer' }) },
                { id: 'duplicate', label: 'Dupliquer', shortcut: '⌘D', onSelect: () => toast({ message: 'Dupliquer' }) },
                { id: 'delete', label: 'Supprimer', danger: true, onSelect: () => toast({ message: 'Supprimer', tone: 'error' }) },
              ]}
            />
          </div>
        </section>

        <section style={section}>
          <h2 style={heading}>Dialog &amp; Toast</h2>
          <div style={row}>
            <Button onClick={() => setDialogOpen(true)}>Ouvrir le dialog</Button>
            <Button variant="ghost" onClick={() => toast({ title: 'Pad enregistré', message: 'Tout est synchronisé.', tone: 'success' })}>
              Toast succès
            </Button>
            <Button variant="ghost" onClick={() => toast({ message: 'La compilation LaTeX a échoué.', tone: 'error' })}>
              Toast erreur
            </Button>
          </div>
          <Dialog
            open={dialogOpen}
            onClose={() => setDialogOpen(false)}
            title="Supprimer ce pad ?"
            description="Le pad part en corbeille et peut être restauré pendant 30 jours."
            footer={
              <>
                <Button variant="ghost" onClick={() => setDialogOpen(false)}>
                  Annuler
                </Button>
                <Button
                  variant="danger"
                  onClick={() => {
                    setDialogOpen(false);
                    toast({ message: 'Pad déplacé en corbeille.', tone: 'success' });
                  }}
                >
                  Supprimer
                </Button>
              </>
            }
          >
            <Input label="Tape le nom du pad pour confirmer" placeholder="Nom du pad" />
          </Dialog>
        </section>

        <section style={section}>
          <h2 style={heading}>Badge, Kbd, Skeleton</h2>
          <div style={row}>
            <Badge>neutre</Badge>
            <Badge tone="accent">accent</Badge>
            <Badge tone="success">synchronisé</Badge>
            <Badge tone="warning">en attente</Badge>
            <Badge tone="danger">erreur</Badge>
            <span style={{ color: 'var(--ap-text1)', fontSize: 'var(--ap-text-sm)' }}>
              <Kbd>⌘</Kbd> <Kbd>K</Kbd> palette · <Kbd>Esc</Kbd> fermer
            </span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--ap-space-2)' }}>
            <Skeleton width="55%" height={20} />
            <Skeleton width="85%" />
            <Skeleton width="70%" />
          </div>
        </section>

        <section style={section}>
          <h2 style={heading}>EmptyState</h2>
          <EmptyState
            icon={<Inbox aria-hidden="true" />}
            title="Aucun pad ici"
            description="Crée ton premier pad pour commencer à organiser tes notes, kanbans et documents."
            action={
              <Button>
                <Plus size={16} aria-hidden="true" /> Nouveau pad
              </Button>
            }
          />
        </section>
      </div>
    </div>
  );
}

export default function DesignPlayground() {
  return (
    <ToastProvider>
      <PlaygroundBody />
    </ToastProvider>
  );
}
