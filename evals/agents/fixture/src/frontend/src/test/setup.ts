// Setup partagé par TOUTES les suites Vitest.
// Mock par défaut du client API : aucune suite ne doit faire de vrai fetch.
import { vi } from 'vitest';

vi.mock('@/api/client', () => ({
  api: {
    get: vi.fn(async () => ({ items: [] })),
  },
}));
