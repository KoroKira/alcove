// Node 24. Time only the folder action decisions, including cold index construction.
// Keep the library paginated like App and PadSidebar, even on large accounts.
import assert from 'node:assert/strict';
import { buildOwnFolders } from '../../src/frontend/src/lib/ownFolders.ts';

function before(folders, tabs, items, user, headers) {
  const owns = folder => folders.includes(folder)
    || (!!user && [...tabs, ...(items ?? [])].some(
      tab => tab.folder === folder && tab.ownerId === user));
  let actions = 0;
  for (const folder of headers) actions += Number(owns(folder)) + Number(owns(folder)) + Number(owns(folder));
  return actions;
}

function after(folders, tabs, items, user, headers) {
  const own = buildOwnFolders(folders, tabs, items, user);
  let actions = 0;
  for (const folder of headers) if (own.has(folder)) actions += 3;
  return actions;
}

for (const [size, count, offline] of [
  [10000, 1000], [100000, 200], [100000, 10000], [100000, 10000, true],
]) {
  const folders = Array.from({ length: count }, (_, i) => 'Projet-' + String(i).padStart(5, '0'));
  const library = Array.from({ length: size }, (_, id) => ({
    id, folder: folders[id % count], ownerId: 'me',
  }));
  const tabs = library.slice(0, 200);
  const items = offline ? undefined : library.slice(0, 200);
  const args = [folders, tabs, items, 'me', [...folders]];
  const samples = { before: [], after: [] };
  for (let i = 0; i < 6; i++) {
    for (const run of i % 2 ? [after, before] : [before, after]) {
      const start = performance.now();
      const actions = run(...args);
      const ms = performance.now() - start;
      assert.equal(actions, count * 3);
      if (i) samples[run.name].push(ms);
    }
  }
  const median = times => times.sort((a, b) => a - b)[2];
  const oldMs = median(samples.before);
  const newMs = median(samples.after);
  console.log({ size, count, offline: !!offline, oldMs, newMs, speedup: oldMs / newMs });
}
