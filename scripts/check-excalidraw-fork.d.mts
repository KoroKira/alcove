// Types for scripts/check-excalidraw-fork.mjs (consumed by the vitest guard).
export interface ExcalidrawForkInventory {
  package: string;
  declaredRange: string | null;
  upstreamDirectDep: string | null;
  lockVersion: string | null;
  lockResolved: string | null;
  lockIntegrity: string | null;
  transitiveDeps: Record<string, string>;
  resolutions: Record<string, string>;
  patchMechanism: { patchDirs: string[]; patchPackage: boolean; patchedDependencies: boolean };
  filesReferencing: string[];
  importStatements: number;
  imports: Record<string, { runtime: string[]; type: string[]; files: string[] }>;
  excalidrawProps: Record<string, string[]>;
  padTouchpoints: string[];
  buildTimeForkPatch: { assetsFallbackTransform: boolean; fontsDirFromPackage: boolean };
  cssOverrides: { file: string; lines: number; importantCount: number };
}
export declare function collectInventory(root: string): ExcalidrawForkInventory;
export declare function checkAgainstManifest(
  inventory: ExcalidrawForkInventory,
  manifest: unknown,
): string[];
export declare function extractJsxProps(source: string, tag: string): string[];
