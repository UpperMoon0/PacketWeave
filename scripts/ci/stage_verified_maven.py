#!/usr/bin/env python3
"""Stage existing PacketWeave Maven outputs; never compile or publish.

A protected caller must authenticate the source/manifest binding and supply
the digest of those exact manifest bytes. This tool does not mint provenance
or turn a distribution JAR into a Gradle development variant.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import xml.etree.ElementTree as ET
import zipfile

GROUP = "com.nstut"
GROUP_PATH = Path("com/nstut")
SHA1 = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?")
TARGETS = frozenset({
    "core", "forge-1.12.2", "forge-1.16.5", "forge-1.20.1",
    "fabric-1.16.5", "fabric-1.20.1", "fabric-1.21.1",
    "fabric-26.1.2", "fabric-26.2", "neoforge-1.21.1",
    "neoforge-26.1.2", "neoforge-26.2",
})
META_MAX = 1024 * 1024
JAR_MAX = 128 * META_MAX


def require(ok, problem):
    if not ok:
        raise ValueError(problem)


def unique_object(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, "duplicate JSON field")
        out[k] = v
    return out


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique_object)


def child_regular(directory, path, maximum):
    """Open using directory descriptors, disallowing every nested symlink."""
    dflags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC
    fd = os.open(directory, dflags)
    try:
        for part in path.parts[:-1]:
            nxt = os.open(part, dflags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        child = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW |
                        os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(child, "rb") as stream:
            st = os.fstat(stream.fileno())
            require(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= maximum,
                    "artifact is not a bounded regular file")
            raw = stream.read(maximum + 1)
            require(len(raw) == st.st_size, "artifact changed while reading")
            return raw
    finally:
        os.close(fd)


def verify_metadata(raw, module, coordinate, jars):
    group, name, version = coordinate
    if not module:
        require(not re.search(rb"<!\s*(?:doctype|entity)\b", raw, re.I), "unsafe POM")
        root = ET.fromstring(raw)
        ns = "{http://maven.apache.org/POM/4.0.0}"
        require(root.tag == ns + "project" and
                all(len(root.findall(ns + k)) == 1 and root.findtext(ns + k) == v
                    for k, v in zip(("groupId", "artifactId", "version"), coordinate)),
                "POM coordinate differs")
        return
    meta = parse(raw)
    require(type(meta) is dict and meta.get("formatVersion") == "1.1", "invalid Gradle metadata")
    component = meta.get("component")
    require(type(component) is dict and set(component) <= {"group", "module", "version", "attributes"} and
            (component.get("group"), component.get("module"), component.get("version")) == (group, name, version),
            "Gradle component differs")
    variants = meta.get("variants")
    require(type(variants) is list and 0 < len(variants) <= 32, "invalid Gradle variants")
    seen = set()
    for variant in variants:
        require(type(variant) is dict and "available-at" not in variant and
                type(variant.get("name")) is str and variant["name"] not in seen,
                "invalid or external Gradle variant")
        seen.add(variant["name"])
        files = variant.get("files", [])
        require(type(files) is list and len(files) <= 32, "invalid variant files")
        for file in files:
            require(type(file) is dict and type(file.get("name")) is str and
                    file["name"] == file.get("url") and file["name"] in jars and
                    type(file.get("size")) is int and
                    (file["size"], file.get("sha256")) == jars[file["name"]],
                    "Gradle variant refers to an unauthenticated JAR")
    referenced = {item["name"] for v in variants for item in v.get("files", [])}
    require(referenced == set(jars), "Gradle variants omit a staged JAR")


def stage(archive, manifest, manifest_digest, expected_source, required_variants, output):
    require(SHA256.fullmatch(manifest_digest) and SHA1.fullmatch(expected_source),
            "expected manifest digest and source SHA are required")
    require(0 < len(manifest) <= META_MAX and
            hashlib.sha256(manifest).hexdigest() == manifest_digest,
            "manifest digest mismatch")
    data = parse(manifest)
    require(type(data) is dict and set(data) == {"schema", "source_sha", "version", "targets"} and
            type(data["schema"]) is int and data["schema"] == 1 and
            data["source_sha"] == expected_source and type(data["version"]) is str and
            len(data["version"]) <= 64 and VERSION.fullmatch(data["version"]),
            "invalid or mismatched protected manifest")
    require(type(data["targets"]) is dict and type(required_variants) is dict and
            required_variants and required_variants.keys() == data["targets"].keys() and
            required_variants.keys() <= TARGETS,
            "Maven target inventory differs from the approved request")
    version = data["version"]
    # The output is an offline staging area, never an origin. Reserve a new
    # directory exclusively to avoid replacing any existing version/output.
    output.mkdir(mode=0o700)
    try:
        for target, classifiers in sorted(required_variants.items()):
            validate_target(archive, output, target, version, classifiers, data["targets"][target])
        (output / ".packetweave-maven-staged.json").write_text(json.dumps({
            "source_sha": expected_source, "version": version,
            "manifest_sha256": manifest_digest, "targets": sorted(required_variants),
            "publication_authorized": False,
        }, sort_keys=True) + "\n")
    except BaseException:
        shutil.rmtree(output)
        raise


def validate_target(archive, output, target, version, classifiers, entries):
    require(type(classifiers) is set and classifiers and "" in classifiers and
            classifiers <= {"", "sources", "dev", "dev-shadow", "named"},
            "unreviewed required classifiers")
    name = "packetweave-" + target
    stem = f"{name}-{version}"
    rel = GROUP_PATH / name / version
    require(type(entries) is dict, "invalid target inventory")
    base = stem + ".jar"
    expected_jars = {stem + ("-" + c if c else "") + ".jar" for c in classifiers}
    expected_meta = {stem + ".pom", stem + ".module"}
    require(entries.keys() == expected_jars | expected_meta and base in expected_jars,
            "required authentic Maven POM, Gradle module or JAR variant is absent")
    group = output / rel
    group.mkdir(parents=True)
    jars, metadata = {}, {}
    for filename, digest in sorted(entries.items()):
        require(type(digest) is str and SHA256.fullmatch(digest), "invalid artifact digest")
        is_jar = filename in expected_jars
        raw = child_regular(archive, rel / filename, JAR_MAX if is_jar else META_MAX)
        require(hashlib.sha256(raw).hexdigest() == digest, "artifact digest mismatch")
        if is_jar:
            require(zipfile.is_zipfile(io.BytesIO(raw)), "invalid JAR container")
            jars[filename] = len(raw), digest
        else:
            metadata[filename] = raw
        (group / filename).write_bytes(raw)
        (group / (filename + ".sha256")).write_text(digest + "\n")
    for filename, raw in metadata.items():
        verify_metadata(raw, filename.endswith(".module"), (GROUP, name, version), jars)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True,
                        help="protected archive containing authentic Maven layout")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--target", action="append", required=True,
                        help="target[,classifier,...], with runtime JAR always required")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        selections = {}
        for spec in args.target:
            target, *classifiers = spec.split(",")
            require(target not in selections and all(classifiers) and len(set(classifiers)) == len(classifiers),
                    "duplicate target or classifier")
            selections[target] = {"", *classifiers}
        manifest = child_regular(args.manifest.parent, Path(args.manifest.name), META_MAX)
        stage(args.archive, manifest, args.manifest_sha256, args.source_sha, selections, args.output)
    except (ValueError, OSError, ET.ParseError) as exc:
        print(f"PacketWeave Maven staging refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
