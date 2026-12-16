// Guard for the @atyrode/excalidraw fork (issue #28).
//
// The fork divergence is unauditable from this repo (no patches/, no fork
// source): every modification lives in the published tarball. This guard
// freezes what Alcove depends on — exact version/provenance/integrity in
// package.json + yarn.lock, and the full API surface Alcove imports or
// passes as props — in scripts/excalidraw-fork-manifest.json. Any drift
// (version bump, registry/integrity change, new imported symbol, new
// <Excalidraw> prop, new patch mechanism, new appState.pad touchpoint)
// fails until a human records it in the manifest AND in
// docs/EXCALIDRAW_FORK_AUDIT.md. That recording is the audit trail.
//
// Usage:
//   node scripts/check-excalidraw-fork.mjs            # check (exit 1 on drift)
//   node scripts/check-excalidraw-fork.mjs --report   # print inventory JSON
//   node scripts/check-excalidraw-fork.mjs --manifest <path> --root <path>
//
// Wired into CI through the existing vitest suite
// (src/frontend/src/lib/excalidrawForkGuard.test.ts runs this check plus
// negative controls), so no dedicated CI job is needed.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PKG = '@atyrode/excalidraw';

function walk(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.name === 'node_modules' || e.name === 'dist') continue;
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, out);
    else if (/\.(ts|tsx)$/.test(e.name)) out.push(p);
  }
  return out;
}

function parseSymbols(list) {
  return list
    .split(',')
    .map((s) => s.trim().replace(/^type\s+/, '').split(/\s+as\s+/)[0].trim())
    .filter(Boolean);
}

// Brace/string-aware scan of a JSX opening tag: prop names are the
// identifiers at brace-depth 0. Nested objects (UIOptions={{...}}) and
// arrow-function bodies sit at depth >= 1 and are skipped.
export function extractJsxProps(source, tag) {
  // Every real JSX opening tag: `<Tag` followed by whitespace, '/' or '>'
  // (excludes generics like <ExcalidrawImperativeAPI | null>).
  const props = [];
  for (const m of source.matchAll(new RegExp(`<${tag}(?=[\\s/>])`, 'g'))) {
    props.push(...extractOneTagProps(source, tag, m.index));
  }
  return [...new Set(props)];
}

function extractOneTagProps(source, tag, start) {
  const props = [];
  let i = start + tag.length + 1;
  let depth = 0;
  while (i < source.length) {
    const c = source[i];
    if (c === '"' || c === "'" || c === '`') {
      const q = c;
      i += 1;
      while (i < source.length && source[i] !== q) {
        if (source[i] === '\\') i += 1;
        i += 1;
      }
      i += 1;
      continue;
    }
    if (c === '{') depth += 1;
    else if (c === '}') depth -= 1;
    else if (depth === 0 && c === '>') break;
    else if (depth === 0 && /[A-Za-z]/.test(c)) {
      let j = i;
      while (j < source.length && /[A-Za-z0-9]/.test(source[j])) j += 1;
      const name = source.slice(i, j);
      // A prop is followed by '=', whitespace-then-identifier/'>', or '/>'.
      const rest = source.slice(j, j + 40);
      if (/^\s*(=|\/?>)/.test(rest) || /^\s+[A-Za-z]/.test(rest)) props.push(name);
      i = j;
      continue;
    }
    i += 1;
  }
  return props;
}

export function collectInventory(root) {
  const rel = (p) => path.relative(root, p).split(path.sep).join('/');
  const frontend = path.join(root, 'src/frontend');
  const pkgJson = JSON.parse(fs.readFileSync(path.join(frontend, 'package.json'), 'utf8'));
  const lock = fs.readFileSync(path.join(frontend, 'yarn.lock'), 'utf8');

  // yarn.lock block for the fork (yarn classic format).
  const lockBlock = lock.match(
    new RegExp(`^"${PKG}@[^"]*":\\n((?:  .*\\n|    .*\\n)+)`, 'm'),
  );
  const block = lockBlock ? lockBlock[1] : '';
  const lockVersion = (block.match(/^  version "([^"]+)"/m) || [])[1] || null;
  const lockResolved = (block.match(/^  resolved "([^"]+)"/m) || [])[1] || null;
  const lockIntegrity = (block.match(/^  integrity (\S+)/m) || [])[1] || null;
  const transitive = {};
  const depSection = block.split(/^  dependencies:\n/m)[1] || '';
  for (const m of depSection.matchAll(/^    (?:"([^"]+)"|(\S+)) "([^"]+)"/gm)) {
    transitive[m[1] || m[2]] = m[3];
  }

  const resolutions = {};
  for (const [k, v] of Object.entries(pkgJson.resolutions || {})) {
    if (k.includes('excalidraw')) resolutions[k] = v;
  }

  const files = [
    ...walk(path.join(frontend, 'src')),
    path.join(frontend, 'index.tsx'),
  ].filter(
    (f) =>
      fs.existsSync(f) &&
      // The guard's own test mentions the package in assertions and JSX
      // fixtures; it is meta, not Alcove usage of the fork.
      !f.endsWith('excalidrawForkGuard.test.ts'),
  );

  const imports = {}; // subpath -> { runtime:Set, type:Set, files:Set }
  let importStatements = 0;
  const filesReferencing = new Set();
  const padTouchpoints = [];
  const excalidrawProps = {};
  for (const file of files) {
    const src = fs.readFileSync(file, 'utf8');
    if (src.includes(PKG)) filesReferencing.add(rel(file));
    const add = (subpath, symbols, kind) => {
      imports[subpath] ??= { runtime: new Set(), type: new Set(), files: new Set() };
      for (const s of symbols) imports[subpath][kind].add(s);
      imports[subpath].files.add(rel(file));
    };
    for (const m of src.matchAll(
      /import\s+(type\s+)?(?:\{([^}]*)\}\s*from\s*)?['"](@atyrode\/excalidraw[^'"]*)['"]/g,
    )) {
      importStatements += 1;
      add(m[3], m[2] ? parseSymbols(m[2]) : ['(side-effect)'], m[1] ? 'type' : 'runtime');
    }
    for (const m of src.matchAll(
      /(?:const|let)\s*\{([^}]*)\}\s*=\s*await\s+import\(['"](@atyrode\/excalidraw[^'"]*)['"]\)/g,
    )) {
      importStatements += 1;
      add(m[2], parseSymbols(m[1]), 'runtime');
    }
    if (/appState\.pad|AppState\[['"]pad['"]\]/.test(src)) padTouchpoints.push(rel(file));
    const props = extractJsxProps(src, 'Excalidraw');
    if (props.length) excalidrawProps[rel(file)] = [...new Set(props)].sort();
  }

  const viteConfig = fs.readFileSync(path.join(frontend, 'vite.config.mts'), 'utf8');
  const cssPath = path.join(frontend, 'src/css/_excalidraw-overrides.scss');
  const css = fs.existsSync(cssPath) ? fs.readFileSync(cssPath, 'utf8') : '';

  const patchDirs = ['patches', 'src/frontend/patches']
    .filter((d) => fs.existsSync(path.join(root, d)));

  return {
    package: PKG,
    declaredRange: (pkgJson.dependencies || {})[PKG] || null,
    upstreamDirectDep: (pkgJson.dependencies || {})['@excalidraw/excalidraw'] || null,
    lockVersion,
    lockResolved,
    lockIntegrity,
    transitiveDeps: transitive,
    resolutions,
    patchMechanism: {
      patchDirs,
      patchPackage: JSON.stringify(pkgJson).includes('patch-package'),
      patchedDependencies: Boolean(pkgJson.patchedDependencies),
    },
    filesReferencing: [...filesReferencing].sort(),
    importStatements,
    imports: Object.fromEntries(
      Object.entries(imports).map(([k, v]) => [
        k,
        {
          runtime: [...v.runtime].sort(),
          type: [...v.type].sort(),
          files: [...v.files].sort(),
        },
      ]),
    ),
    excalidrawProps,
    padTouchpoints: padTouchpoints.sort(),
    buildTimeForkPatch: {
      assetsFallbackTransform: viteConfig.includes('ASSETS_FALLBACK_URL'),
      fontsDirFromPackage: viteConfig.includes('node_modules/@atyrode/excalidraw/dist/prod/fonts'),
    },
    cssOverrides: {
      file: 'src/frontend/src/css/_excalidraw-overrides.scss',
      lines: css ? css.split('\n').length : 0,
      importantCount: (css.match(/!important/g) || []).length,
    },
  };
}

export function checkAgainstManifest(inventory, manifest) {
  const errors = [];
  const eq = (label, actual, expected) => {
    if (actual !== expected) {
      errors.push(`${label}: expected ${JSON.stringify(expected)}, found ${JSON.stringify(actual)}`);
    }
  };
  eq('declared range', inventory.declaredRange, manifest.declaredRange);
  eq('lockfile version', inventory.lockVersion, manifest.lockVersion);
  eq('lockfile resolved URL', inventory.lockResolved, manifest.lockResolved);
  eq('lockfile integrity', inventory.lockIntegrity, manifest.lockIntegrity);
  if (inventory.upstreamDirectDep) {
    errors.push(
      `direct @excalidraw/excalidraw dependency appeared (${inventory.upstreamDirectDep}): ` +
        'that is the upstream migration, record it in the manifest + audit doc deliberately',
    );
  }
  for (const [name, version] of Object.entries(inventory.transitiveDeps)) {
    if (manifest.transitiveDeps[name] !== version) {
      errors.push(
        `transitive dep ${name}: expected ${manifest.transitiveDeps[name] ?? '(absent)'}, found ${version}`,
      );
    }
  }
  for (const name of Object.keys(manifest.transitiveDeps)) {
    if (!(name in inventory.transitiveDeps)) errors.push(`transitive dep ${name} disappeared`);
  }
  for (const [k, v] of Object.entries(inventory.resolutions)) {
    if (manifest.resolutions[k] !== v) {
      errors.push(`resolution ${k}: expected ${manifest.resolutions[k] ?? '(absent)'}, found ${v}`);
    }
  }
  for (const k of Object.keys(manifest.resolutions)) {
    if (!(k in inventory.resolutions)) errors.push(`resolution ${k} disappeared`);
  }
  const pm = inventory.patchMechanism;
  if (pm.patchDirs.length || pm.patchPackage || pm.patchedDependencies) {
    errors.push(
      `patch mechanism appeared (${JSON.stringify(pm)}): record the patches in the manifest + audit doc`,
    );
  }
  for (const [subpath, usage] of Object.entries(inventory.imports)) {
    const allowed = manifest.allowedImports[subpath];
    if (!allowed) {
      errors.push(`new import subpath ${subpath} used in ${usage.files.join(', ')}: record it in the manifest + audit doc`);
      continue;
    }
    for (const kind of ['runtime', 'type']) {
      for (const symbol of usage[kind]) {
        if (!allowed[kind].includes(symbol)) {
          errors.push(
            `new ${kind} import ${symbol} from ${subpath} (${usage.files.join(', ')}): ` +
              'classify it (upstream / fork-internal / unknown) in the manifest + audit doc before using it',
          );
        }
      }
    }
  }
  for (const [file, props] of Object.entries(inventory.excalidrawProps)) {
    for (const prop of props) {
      if (!manifest.allowedExcalidrawProps.includes(prop)) {
        errors.push(
          `new <Excalidraw> prop ${prop} in ${file}: record it in the manifest + audit doc ` +
            '(fork-specific props are migration blockers)',
        );
      }
    }
  }
  for (const file of inventory.padTouchpoints) {
    if (!manifest.padTouchpoints.includes(file)) {
      errors.push(`new appState.pad touchpoint in ${file}: fork-specific scene state, record it in the manifest + audit doc`);
    }
  }
  eq('vite ASSETS_FALLBACK_URL transform', inventory.buildTimeForkPatch.assetsFallbackTransform, manifest.buildTimeForkPatch.assetsFallbackTransform);
  eq('vite fonts dir from package', inventory.buildTimeForkPatch.fontsDirFromPackage, manifest.buildTimeForkPatch.fontsDirFromPackage);
  if (inventory.cssOverrides.importantCount > manifest.cssOverrides.maxImportantCount) {
    errors.push(
      `CSS overrides grew: ${inventory.cssOverrides.importantCount} !important > recorded max ` +
        `${manifest.cssOverrides.maxImportantCount}; new internal-selector coupling must be recorded`,
    );
  }
  return errors;
}

function main() {
  const args = process.argv.slice(2);
  const rootArg = args.indexOf('--root');
  const manifestArg = args.indexOf('--manifest');
  const root = rootArg >= 0
    ? path.resolve(args[rootArg + 1])
    : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
  const inventory = collectInventory(root);
  if (args.includes('--report')) {
    console.log(JSON.stringify(inventory, null, 2));
    return;
  }
  const manifestPath = manifestArg >= 0
    ? path.resolve(args[manifestArg + 1])
    : path.join(root, 'scripts/excalidraw-fork-manifest.json');
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const errors = checkAgainstManifest(inventory, manifest);
  if (errors.length) {
    console.error(`Excalidraw fork guard FAILED (${errors.length} drift(s)):`);
    for (const e of errors) console.error(`  - ${e}`);
    console.error('See docs/EXCALIDRAW_FORK_AUDIT.md and scripts/excalidraw-fork-manifest.json.');
    process.exit(1);
  }
  const symbolCount = Object.values(inventory.imports)
    .reduce((n, u) => n + u.runtime.length + u.type.length, 0);
  console.log(
    `Excalidraw fork guard OK: ${PKG}@${inventory.lockVersion}, ` +
      `${inventory.filesReferencing.length} files, ${inventory.importStatements} import statements, ` +
      `${symbolCount} recorded symbols, integrity pinned.`,
  );
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
