import { beforeEach, describe, expect, it } from 'vitest';
import { findUserTemplate, loadUserTemplates, saveUserTemplate } from './userTemplates';

// Saving a personal template under an existing name replaces its
// content. DocumentPad asks for confirmation first (findUserTemplate
// is the check it relies on); these tests pin the semantics it guards.

beforeEach(() => localStorage.clear());

describe('userTemplates', () => {
  it('finds an existing template by exact title only', () => {
    saveUserTemplate({ icon: '', title: 'Compte rendu', content: 'v1' });
    expect(findUserTemplate('Compte rendu')?.content).toBe('v1');
    expect(findUserTemplate('compte rendu')).toBeUndefined();
    expect(findUserTemplate('Autre')).toBeUndefined();
  });

  it('re-saving the same title replaces the content instead of duplicating', () => {
    saveUserTemplate({ icon: '', title: 'Compte rendu', content: 'v1' });
    saveUserTemplate({ icon: '', title: 'Compte rendu', content: 'v2' });
    const all = loadUserTemplates();
    expect(all).toHaveLength(1);
    expect(all[0]?.content).toBe('v2');
  });

  it('keeps differently named templates side by side', () => {
    saveUserTemplate({ icon: '', title: 'A', content: 'a' });
    saveUserTemplate({ icon: '', title: 'B', content: 'b' });
    expect(loadUserTemplates().map(t => t.title)).toEqual(['A', 'B']);
  });
});
