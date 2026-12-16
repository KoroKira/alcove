// Types for scripts/verify-excalidraw-mirror.mjs (consumed by the vitest guard).
export interface ExcalidrawMirrorManifest {
  package: string;
  version: string;
  mirroredAt: string;
  mirror: {
    path: string;
    storage: string;
    sizeBytes: number;
    sha256: string;
    sha512Integrity: string;
    sha1: string;
    fileCount: number;
    unpackedSizeBytes: number;
  };
  source: {
    tarballUrl: string;
    lockResolved: string;
    npmPackage: string;
    publishedAt: string;
    publisher: string;
    forkRepository: string;
    forkBranch: string;
    gitHead: string;
    upstreamBase: string;
    upstreamRepository: string;
  };
  license: { spdx: string; copyright: string; noticePath: string; note: string };
}
export interface ExcalidrawMirrorState {
  manifest: ExcalidrawMirrorManifest;
  lockVersion: string | null;
  lockResolved: string | null;
  lockIntegrity: string | null;
  forkManifestVersion: string;
  forkManifestIntegrity: string;
  pointerText: string | null;
  tarball: { size: number; sha256: string; sha512Integrity: string; sha1: string } | null;
  licenseText: string | null;
  gitattributesText: string;
}
export declare function parseLfsPointer(text: string): { oid: string; size: number } | null;
export declare function checkMirror(state: ExcalidrawMirrorState): string[];
export declare function collectMirrorState(root: string): ExcalidrawMirrorState;
