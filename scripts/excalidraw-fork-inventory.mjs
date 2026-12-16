// Reproducible inventory of the @atyrode/excalidraw fork (issue #28, step 1).
//
// Read-only and dependency-free: it fetches public metadata only (npm
// registry JSON, GitHub REST API, the upstream index.d.ts as plain text)
// and never downloads, extracts or executes the fork tarball.
//
//   node scripts/excalidraw-fork-inventory.mjs           # human summary
//   node scripts/excalidraw-fork-inventory.mjs --json    # machine-readable
//
// Recorded findings live in docs/EXCALIDRAW_FORK_AUDIT.md §8; re-running
// this script is how a future run re-verifies them (new fork publish,
// branch moved, upstream export surface changed).

const FORK_PKG = '@atyrode/excalidraw';
const UPSTREAM_PKG = '@excalidraw/excalidraw';
const FORK_VERSION = '0.18.0-15';
const FORK_REPO = 'atyrode/excalidraw';
const FORK_BRANCH = 'pad.ws';

// Runtime symbols Alcove imports from the package root (manifest §7 of the
// audit). The script reports which of them upstream exports too.
const ALCOVE_ROOT_SYMBOLS = [
  'Button',
  'Dialog',
  'Excalidraw',
  'MainMenu',
  'Section',
  'Stack',
  'Tooltip',
  'exportToBlob',
  'getSceneVersion',
  'getTooltipDiv',
  'reconcileElements',
  'restoreElements',
  'updateTooltipPosition',
  'viewportCoordsToSceneCoords',
];

async function getJson(url) {
  const res = await fetch(url, { headers: { accept: 'application/json' } });
  if (!res.ok) throw new Error(`GET ${url} -> HTTP ${res.status}`);
  return res.json();
}

async function getText(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`GET ${url} -> HTTP ${res.status}`);
  return res.text();
}

const npmMeta = (pkg) =>
  getJson(`https://registry.npmjs.org/${encodeURIComponent(pkg)}`);

function versionSummary(meta, version) {
  const v = meta.versions[version];
  return {
    version,
    publishedAt: meta.time[version],
    gitHead: v.gitHead ?? null,
    license: v.license ?? null,
    repository: v.repository ?? null,
    homepage: v.homepage ?? null,
    maintainers: (v.maintainers ?? []).map((m) => m.name),
    exports: Object.keys(v.exports ?? {}),
    dependencies: Object.keys(v.dependencies ?? {}).length,
    dist: {
      tarball: v.dist.tarball,
      integrity: v.dist.integrity,
      fileCount: v.dist.fileCount,
      unpackedSize: v.dist.unpackedSize,
    },
  };
}

async function main() {
  const [forkMeta, upstreamMeta] = await Promise.all([
    npmMeta(FORK_PKG),
    npmMeta(UPSTREAM_PKG),
  ]);

  const fork = versionSummary(forkMeta, FORK_VERSION);
  const upstreamLatest = upstreamMeta['dist-tags'].latest;
  const upstream = versionSummary(upstreamMeta, upstreamLatest);
  const upstreamBase = versionSummary(upstreamMeta, '0.18.0');

  // The fork branch tip must match the published gitHead; the compare
  // against the fork's own master (an upstream mirror, see FORK.md) gives
  // the exact patch set: merge base = upstream commit, files = patches.
  const branches = await getJson(
    `https://api.github.com/repos/${FORK_REPO}/branches?per_page=100`,
  );
  const compare = await getJson(
    `https://api.github.com/repos/${FORK_REPO}/compare/master...${FORK_BRANCH}`,
  );
  const commits = compare.commits.map((c) => ({
    sha: c.sha,
    date: c.commit.author.date,
    author: c.commit.author.name,
    subject: c.commit.message.split('\n')[0],
    merge: c.parents.length > 1,
    versionBump: /bump version|update package version/.test(
      c.commit.message,
    ),
  }));
  const files = compare.files.map((f) => ({
    filename: f.filename,
    status: f.status,
    additions: f.additions,
    deletions: f.deletions,
  }));
  const codeFiles = files.filter(
    (f) => f.filename !== 'FORK.md' && f.filename !== 'yarn.lock',
  );

  // Which Alcove root symbols does current upstream export? Plain-text
  // scan of its published index.d.ts (never executed).
  const upstreamIndexDts = await getText(
    `https://cdn.jsdelivr.net/npm/${UPSTREAM_PKG}@${upstreamLatest}/dist/types/excalidraw/index.d.ts`,
  );
  const symbolUpstream = Object.fromEntries(
    ALCOVE_ROOT_SYMBOLS.map((s) => [
      s,
      new RegExp(`\\b${s}\\b`).test(upstreamIndexDts),
    ]),
  );

  const report = {
    generatedAt: new Date().toISOString(),
    fork: {
      ...fork,
      distTags: forkMeta['dist-tags'],
      allVersions: Object.keys(forkMeta.versions),
      repo: `https://github.com/${FORK_REPO}`,
      branches: Object.fromEntries(
        branches.map((b) => [b.name, b.commit.sha]),
      ),
      branchTipMatchesGitHead:
        branches.find((b) => b.name === FORK_BRANCH)?.commit.sha ===
        fork.gitHead,
    },
    upstream: { latest: upstream, base0180: upstreamBase },
    patchSet: {
      mergeBase: {
        sha: compare.merge_base_commit.sha,
        date: compare.merge_base_commit.commit.author.date,
        subject: compare.merge_base_commit.commit.message.split('\n')[0],
      },
      aheadBy: compare.ahead_by,
      behindBy: compare.behind_by,
      commits: {
        total: commits.length,
        merges: commits.filter((c) => c.merge).length,
        versionBumps: commits.filter((c) => c.versionBump).length,
        substantive: commits.filter((c) => !c.merge && !c.versionBump)
          .length,
        list: commits,
      },
      files: {
        total: files.length,
        additions: files.reduce((n, f) => n + f.additions, 0),
        deletions: files.reduce((n, f) => n + f.deletions, 0),
        codeOnly: {
          files: codeFiles.length,
          additions: codeFiles.reduce((n, f) => n + f.additions, 0),
          deletions: codeFiles.reduce((n, f) => n + f.deletions, 0),
        },
        list: files,
      },
    },
    alcoveRootSymbolsInUpstreamLatest: symbolUpstream,
  };

  if (process.argv.includes('--json')) {
    console.log(JSON.stringify(report, null, 2));
    return;
  }

  const p = report.patchSet;
  console.log(`Fork ${FORK_PKG}@${FORK_VERSION}`);
  console.log(`  published   ${fork.publishedAt}  gitHead ${fork.gitHead}`);
  console.log(`  licence     ${fork.license} (package.json; no LICENSE in tarball)`);
  console.log(`  source      https://github.com/${FORK_REPO} branch ${FORK_BRANCH}`);
  console.log(
    `  branch tip == gitHead: ${report.fork.branchTipMatchesGitHead}`,
  );
  console.log(
    `  dist-tags   ${JSON.stringify(forkMeta['dist-tags'])} (${report.fork.allVersions.length} versions)`,
  );
  console.log(`Patch set vs upstream merge base ${p.mergeBase.sha}`);
  console.log(`  base        ${p.mergeBase.date} ${p.mergeBase.subject}`);
  console.log(
    `  commits     ${p.commits.total} (${p.commits.merges} upstream merges, ` +
      `${p.commits.versionBumps} version bumps, ${p.commits.substantive} substantive)`,
  );
  console.log(
    `  files       ${p.files.total} (+${p.files.additions}/-${p.files.deletions}); ` +
      `code only ${p.files.codeOnly.files} files ` +
      `(+${p.files.codeOnly.additions}/-${p.files.codeOnly.deletions})`,
  );
  for (const f of p.files.list) {
    console.log(`    ${f.status.padEnd(8)} +${f.additions}/-${f.deletions} ${f.filename}`);
  }
  console.log(
    `Upstream ${UPSTREAM_PKG} latest ${upstreamLatest} (${upstream.publishedAt})`,
  );
  const missing = ALCOVE_ROOT_SYMBOLS.filter((s) => !symbolUpstream[s]);
  console.log(
    `  Alcove root symbols missing upstream: ${missing.join(', ') || '(none)'}`,
  );
}

main().catch((err) => {
  console.error(err.message);
  process.exit(1);
});
