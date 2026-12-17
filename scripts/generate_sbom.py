#!/usr/bin/env python3
"""Generate reproducible CycloneDX 1.5 SBOMs for Alcove (stdlib only).

Sources of truth are the lockfiles and pinned image references already in
the repository -- nothing is downloaded and no third-party tool is needed:

  - backend : src/backend/requirements.lock (pip-compile, hashed)
  - frontend: src/frontend/yarn.lock (yarn v1) + package.json (direct deps)
  - images  : Dockerfile / deploy/latex/Dockerfile FROM lines and the
              digest-pinned `image:` references in docker-compose*.yml

Output is deterministic: components and dependency edges are sorted, no
wall-clock timestamp is embedded, and the serial number is a UUIDv5 of the
canonical component list. Running the script twice on the same tree
produces byte-identical files (CI asserts this).

Honest limits (see docs/SUPPLY_CHAIN.md):
  - Licences are not recorded in the lockfiles, so none are claimed here.
  - The frontend SBOM is the full locked set (production + build/dev):
    yarn.lock does not record which transitive packages are dev-only.
  - The images SBOM inventories the pinned image references. It does NOT
    enumerate OS packages inside those images (apt upgrades at build time,
    TeX Live, ...). The CI image-scan job generates full image SBOMs with
    the pinned Trivy binary; that is the layer-level inventory.
  - The CLI (no runtime dependencies), the Tauri desktop shell and the
    Obsidian plugin are separate artefacts and are not in these SBOMs.

Usage:
  python3 scripts/generate_sbom.py [--output-dir dist/sbom]
                                   [--version X.Y.Z] [--commit <sha>]
                                   [--check]
"""

import argparse
import base64
import hashlib
import json
import re
import sys
import uuid
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
SPEC_VERSION = "1.5"
TOOL = {"vendor": "Alcove", "name": "generate_sbom.py", "version": "1.0.0"}


# --------------------------------------------------------------------------
# Parsers
# --------------------------------------------------------------------------

REQ_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[^\]]*\])?==([^\s\\]+)")
HASH_RE = re.compile(r"--hash=sha256:([0-9a-f]{64})")


def normalize_pypi(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_requirements_lock(text):
    """Return [{name, version, hashes, via}] from a pip-compile lockfile.

    `via` lists the parents pip-compile recorded (`-r requirements.txt`
    marks a direct dependency); it is the only dependency graph the
    lockfile carries, so edges are inverted from it.
    """
    entries = []
    current = None
    in_via = False
    for raw in text.splitlines():
        line = raw.rstrip()
        match = REQ_RE.match(line)
        if match:
            current = {"name": match.group(1), "version": match.group(2),
                       "hashes": [], "via": []}
            entries.append(current)
            in_via = False
            continue
        if current is None:
            continue
        current["hashes"].extend(HASH_RE.findall(line))
        stripped = line.strip()
        if stripped.startswith("# via"):
            in_via = True
            rest = stripped[len("# via"):].strip()
            if rest:
                current["via"].append(rest)
            continue
        if in_via and stripped.startswith("#"):
            parent = stripped.lstrip("#").strip()
            if parent:
                current["via"].append(parent)
            continue
        if stripped and not stripped.startswith("#"):
            in_via = False
    return entries


def parse_yarn_lock(text):
    """Return [{keys, version, resolved, integrity, dependencies}] (yarn v1)."""
    entries = []
    current = None
    section = None
    for raw in text.splitlines():
        if not raw.strip() or raw.startswith("#"):
            continue
        if not raw.startswith(" "):
            keys = [k.strip().strip('"') for k in raw.rstrip(":").split(", ")]
            current = {"keys": keys, "version": None, "resolved": None,
                       "integrity": None, "dependencies": {}}
            entries.append(current)
            section = None
            continue
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip())
        if indent == 2:
            section = None
            if stripped.startswith('version "'):
                current["version"] = stripped.split('"')[1]
            elif stripped.startswith('resolved "'):
                current["resolved"] = stripped.split('"')[1]
            elif stripped.startswith("integrity "):
                current["integrity"] = stripped.split(None, 1)[1]
            elif stripped in ("dependencies:", "optionalDependencies:"):
                section = "dependencies"
        elif indent >= 4 and section == "dependencies":
            match = re.match(r'^"?([^"\s]+)"?\s+"([^"]+)"$', stripped)
            if match:
                current["dependencies"][match.group(1)] = match.group(2)
    return [e for e in entries if e["version"]]


def yarn_entry_name(key):
    """'@scope/name@^1.0.0' -> '@scope/name'; 'name@^1.0.0' -> 'name'."""
    if key.startswith("@"):
        return "@" + key[1:].split("@")[0]
    return key.split("@")[0]


FROM_RE = re.compile(r"^FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+\S+)?\s*$",
                     re.IGNORECASE)
IMAGE_RE = re.compile(r"^\s*image:\s*(\S+)\s*$")


def parse_image_ref(ref):
    """Split 'registry/name:tag@sha256:digest' into (name, tag, digest)."""
    digest = None
    if "@" in ref:
        ref, digest = ref.rsplit("@", 1)
    tag = None
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        ref, tag = ref.rsplit(":", 1)
    return ref, tag, digest


def collect_image_refs(root):
    """Pinned image references from Dockerfiles and compose files.

    Returns [{ref, sources}] sorted by ref. References without a digest
    (locally built tags, ${VAR} placeholders) are reported separately by
    the caller: they are what we build, not third-party inputs.
    """
    found = {}

    def add(ref, source):
        found.setdefault(ref, set()).add(source)

    for dockerfile in ("Dockerfile", "deploy/latex/Dockerfile"):
        path = root / dockerfile
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            match = FROM_RE.match(line.strip())
            if match and "$" not in match.group(1):
                add(match.group(1), dockerfile)
    for compose in sorted(root.glob("docker-compose*.yml")):
        for line in compose.read_text(encoding="utf-8").splitlines():
            match = IMAGE_RE.match(line)
            if match and "$" not in match.group(1):
                add(match.group(1), compose.name)
    return [{"ref": ref, "sources": sorted(found[ref])}
            for ref in sorted(found)]


# --------------------------------------------------------------------------
# CycloneDX assembly
# --------------------------------------------------------------------------

def pypi_purl(name, version):
    return "pkg:pypi/%s@%s" % (normalize_pypi(name), quote(version, safe=""))


def npm_purl(name, version):
    if name.startswith("@"):
        scope, rest = name.split("/", 1)
        encoded = "%40" + quote(scope[1:], safe="") + "/" + quote(rest, safe="")
    else:
        encoded = quote(name, safe="")
    return "pkg:npm/%s@%s" % (encoded, quote(version, safe=""))


def oci_purl(ref):
    name, tag, digest = parse_image_ref(ref)
    purl = "pkg:oci/" + quote(name.rsplit("/", 1)[-1], safe="")
    if tag:
        purl += "@" + quote(tag, safe="")
    qualifiers = []
    if "/" in name:
        qualifiers.append("repository_url=" + quote(name, safe="/"))
    if digest:
        qualifiers.append("digest=" + quote(digest, safe=":"))
    if qualifiers:
        purl += "?" + "&".join(qualifiers)
    return purl


def make_bom(root_name, root_version, components, dependencies, properties):
    """Assemble a deterministic CycloneDX document.

    `components` must already be sorted; `dependencies` is a list of
    {ref, dependsOn} sorted by ref. The serial number derives from the
    canonical JSON of components+dependencies, so identical inputs give
    an identical document, byte for byte.
    """
    canonical = json.dumps({"components": components,
                            "dependencies": dependencies},
                           sort_keys=True, separators=(",", ":"))
    serial = uuid.uuid5(uuid.NAMESPACE_URL,
                        "alcove-sbom:" + root_name + ":" +
                        hashlib.sha256(canonical.encode()).hexdigest())
    metadata = {
        "tools": [{"vendor": TOOL["vendor"], "name": TOOL["name"],
                   "version": TOOL["version"]}],
        "component": {
            "type": "application",
            "bom-ref": "root:" + root_name,
            "name": root_name,
            "version": root_version,
        },
    }
    if properties:
        metadata["properties"] = properties
    return {
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "serialNumber": "urn:uuid:" + str(serial),
        "version": 1,
        "metadata": metadata,
        "components": components,
        "dependencies": dependencies,
    }


def source_property(root, relative):
    path = root / relative
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"name": "alcove:source", "value": "%s sha256:%s" % (relative, digest)}


def backend_bom(root, version):
    entries = parse_requirements_lock(
        (root / "src/backend/requirements.lock").read_text(encoding="utf-8"))
    components = []
    refs = {}
    for entry in sorted(entries, key=lambda e: normalize_pypi(e["name"])):
        ref = pypi_purl(entry["name"], entry["version"])
        refs[normalize_pypi(entry["name"])] = ref
        component = {
            "type": "library",
            "bom-ref": ref,
            "name": entry["name"],
            "version": entry["version"],
            "purl": ref,
            "properties": [{
                "name": "alcove:direct-dependency",
                "value": "true" if "-r requirements.txt" in entry["via"]
                         else "false",
            }],
        }
        if entry["hashes"]:
            component["hashes"] = [{"alg": "SHA-256", "content": h}
                                   for h in sorted(set(entry["hashes"]))]
        components.append(component)
    # Invert the `via` parents into dependency edges.
    edges = {ref: set() for ref in refs.values()}
    direct = []
    for entry in entries:
        child = refs[normalize_pypi(entry["name"])]
        for parent in entry["via"]:
            if parent == "-r requirements.txt":
                direct.append(child)
            elif normalize_pypi(parent) in refs:
                edges[refs[normalize_pypi(parent)]].add(child)
    dependencies = [{"ref": "root:alcove-backend",
                     "dependsOn": sorted(set(direct))}]
    dependencies += [{"ref": ref, "dependsOn": sorted(edges[ref])}
                     for ref in sorted(edges)]
    return make_bom("alcove-backend", version, components, dependencies,
                    [source_property(root, "src/backend/requirements.lock")])


def _version_tuple(version):
    base = version.split("-")[0].split("+")[0]
    parts = [int(x) if x.isdigit() else 0 for x in base.split(".")]
    return tuple((parts + [0, 0, 0])[:3])


def satisfies(range_spec, version):
    """Minimal semver check for the range shapes package.json uses
    (exact pins and caret ranges). Enough to tell the direct copy of a
    package from an older transitive copy of the same name."""
    range_spec = range_spec.strip()
    if range_spec.startswith("^"):
        floor = range_spec[1:]
        if "-" in floor or "-" in version:
            return version == floor
        have, want = _version_tuple(version), _version_tuple(floor)
        if have < want:
            return False
        if want[0] > 0:
            return have[0] == want[0]
        if want[1] > 0:
            return have[0] == 0 and have[1] == want[1]
        return have == want
    return version == range_spec


def frontend_bom(root, version):
    package = json.loads(
        (root / "src/frontend/package.json").read_text(encoding="utf-8"))
    direct_prod = package.get("dependencies", {})
    direct_dev = package.get("devDependencies", {})
    entries = parse_yarn_lock(
        (root / "src/frontend/yarn.lock").read_text(encoding="utf-8"))
    # Dedupe by name@version: several ranges may resolve to one package.
    packages = {}
    for entry in entries:
        name = yarn_entry_name(entry["keys"][0])
        key = (name, entry["version"])
        merged = packages.setdefault(key, {"name": name,
                                           "version": entry["version"],
                                           "resolved": entry["resolved"],
                                           "integrity": entry["integrity"],
                                           "dependencies": {}})
        merged["dependencies"].update(entry["dependencies"])
    by_name = {}
    for (name, ver) in packages:
        by_name.setdefault(name, []).append(ver)
    components = []
    refs = {}
    for key in sorted(packages):
        pkg = packages[key]
        ref = npm_purl(pkg["name"], pkg["version"])
        refs[key] = ref
        properties = []
        if pkg["name"] in direct_prod and satisfies(
                direct_prod[pkg["name"]], pkg["version"]):
            properties.append({"name": "alcove:direct-dependency",
                               "value": "true"})
            properties.append({"name": "alcove:dependency-group",
                               "value": "dependencies"})
        elif pkg["name"] in direct_dev and satisfies(
                direct_dev[pkg["name"]], pkg["version"]):
            properties.append({"name": "alcove:direct-dependency",
                               "value": "true"})
            properties.append({"name": "alcove:dependency-group",
                               "value": "devDependencies"})
        component = {"type": "library", "bom-ref": ref, "name": pkg["name"],
                     "version": pkg["version"], "purl": ref}
        if pkg["integrity"] and pkg["integrity"].startswith("sha512-"):
            raw = base64.b64decode(pkg["integrity"][len("sha512-"):])
            component["hashes"] = [{"alg": "SHA-512", "content": raw.hex()}]
        if pkg["resolved"]:
            component["externalReferences"] = [{
                "type": "distribution",
                "url": pkg["resolved"].split("#")[0],
            }]
        if properties:
            component["properties"] = properties
        components.append(component)
    # yarn.lock v1 does not record which of several locked versions of a
    # name a given parent resolved to (hoisting). Edges therefore point at
    # every locked version of the dependency name; that ambiguity is
    # declared in the document properties instead of guessed away.
    dependencies = []
    root_deps = sorted({
        refs[key] for key in packages
        if (key[0] in direct_prod
            and satisfies(direct_prod[key[0]], key[1]))
        or (key[0] in direct_dev
            and satisfies(direct_dev[key[0]], key[1]))})
    dependencies.append({"ref": "root:alcove-frontend",
                         "dependsOn": root_deps})
    for key in sorted(packages):
        targets = set()
        for dep_name in packages[key]["dependencies"]:
            for dep_version in by_name.get(dep_name, []):
                targets.add(refs[(dep_name, dep_version)])
        dependencies.append({"ref": refs[key],
                             "dependsOn": sorted(targets)})
    properties = [
        source_property(root, "src/frontend/yarn.lock"),
        source_property(root, "src/frontend/package.json"),
        {"name": "alcove:scope",
         "value": "full locked set: production + build/dev dependencies"},
        {"name": "alcove:dependency-resolution",
         "value": "by name to all locked versions (yarn.lock v1 hoisting "
                  "does not record the exact resolution per parent)"},
    ]
    return make_bom("alcove-frontend", version, components, dependencies,
                    properties)


def images_bom(root, version):
    refs = collect_image_refs(root)
    components = []
    for item in refs:
        name, tag, digest = parse_image_ref(item["ref"])
        ref = oci_purl(item["ref"])
        component = {
            "type": "container",
            "bom-ref": ref,
            "name": name,
            "purl": ref,
            "properties": [
                {"name": "alcove:pinned-by-digest",
                 "value": "true" if digest else "false"},
                {"name": "alcove:referenced-in",
                 "value": ", ".join(item["sources"])},
            ],
        }
        if tag:
            component["version"] = tag
        if digest and digest.startswith("sha256:"):
            component["hashes"] = [{"alg": "SHA-256",
                                    "content": digest[len("sha256:"):]}]
        components.append(component)
    components.sort(key=lambda c: c["bom-ref"])
    dependencies = [{"ref": "root:alcove-images",
                     "dependsOn": [c["bom-ref"] for c in components]}]
    dependencies += [{"ref": c["bom-ref"], "dependsOn": []}
                     for c in components]
    properties = [{
        "name": "alcove:scope",
        "value": "pinned image references only; OS packages inside the "
                 "images are inventoried by the CI Trivy image SBOMs, "
                 "not here",
    }]
    return make_bom("alcove-images", version, components, dependencies,
                    properties)


# --------------------------------------------------------------------------
# Validation / CLI
# --------------------------------------------------------------------------

def validate_bom(bom):
    """Structural checks a consumer would trip over. Returns [errors]."""
    errors = []
    if bom.get("bomFormat") != "CycloneDX":
        errors.append("bomFormat is not CycloneDX")
    if bom.get("specVersion") != SPEC_VERSION:
        errors.append("specVersion is not " + SPEC_VERSION)
    refs = [c["bom-ref"] for c in bom.get("components", [])]
    if len(refs) != len(set(refs)):
        errors.append("duplicate component bom-refs")
    known = set(refs) | {bom["metadata"]["component"]["bom-ref"]}
    for dep in bom.get("dependencies", []):
        if dep["ref"] not in known:
            errors.append("dependency ref unknown: " + dep["ref"])
        for target in dep.get("dependsOn", []):
            if target not in known:
                errors.append("dependsOn target unknown: " + target)
    return errors


def app_version(root):
    package = json.loads(
        (root / "src/frontend/package.json").read_text(encoding="utf-8"))
    return package["version"]


def build_all(root, version, commit):
    boms = {
        "alcove-backend.cdx.json": backend_bom(root, version),
        "alcove-frontend.cdx.json": frontend_bom(root, version),
        "alcove-images.cdx.json": images_bom(root, version),
    }
    if commit:
        for bom in boms.values():
            bom["metadata"].setdefault("properties", []).append(
                {"name": "alcove:commit", "value": commit})
    return boms


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", default="dist/sbom",
                        help="directory for the .cdx.json files "
                             "(default: dist/sbom)")
    parser.add_argument("--version", default=None,
                        help="release version (default: frontend "
                             "package.json version)")
    parser.add_argument("--commit", default=None,
                        help="git commit the SBOMs were generated from")
    parser.add_argument("--check", action="store_true",
                        help="validate structure and print counts, "
                             "write nothing")
    args = parser.parse_args(argv)

    version = args.version or app_version(ROOT)
    boms = build_all(ROOT, version, args.commit)
    failed = False
    for filename, bom in sorted(boms.items()):
        errors = validate_bom(bom)
        count = len(bom["components"])
        if errors:
            failed = True
            for error in errors:
                print("%s: ERROR %s" % (filename, error), file=sys.stderr)
        else:
            print("%s: %d components, valid CycloneDX %s"
                  % (filename, count, SPEC_VERSION))
        if not args.check:
            out_dir = Path(args.output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(bom, indent=2, sort_keys=False) + "\n"
            (out_dir / filename).write_text(payload, encoding="utf-8")
            print("  sha256:%s  %s" % (
                hashlib.sha256(payload.encode()).hexdigest(),
                out_dir / filename))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
