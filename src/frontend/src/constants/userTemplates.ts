export interface UserDocTemplate {
  id: string;
  icon: string;
  title: string;
  content: string;
  createdAt: string;
}

const KEY = 'alcove-user-doc-templates';

export function loadUserTemplates(): UserDocTemplate[] {
  try { return JSON.parse(localStorage.getItem(KEY) ?? '[]'); } catch { return []; }
}

/** Existing personal template with this exact title, if any. Saving over
 *  it replaces its content (see saveUserTemplate), so callers must ask
 *  for confirmation first when this returns a template. */
export function findUserTemplate(title: string): UserDocTemplate | undefined {
  return loadUserTemplates().find(t => t.title === title);
}

export function saveUserTemplate(tpl: Omit<UserDocTemplate, 'id' | 'createdAt'>): UserDocTemplate {
  const full: UserDocTemplate = { ...tpl, id: `user-${Date.now()}`, createdAt: new Date().toISOString() };
  const existing = loadUserTemplates().filter(t => t.title !== tpl.title);
  localStorage.setItem(KEY, JSON.stringify([...existing, full]));
  return full;
}

export function deleteUserTemplate(id: string) {
  localStorage.setItem(KEY, JSON.stringify(loadUserTemplates().filter(t => t.id !== id)));
}
