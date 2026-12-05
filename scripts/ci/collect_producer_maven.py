#!/usr/bin/env python3
"""Inventory actual Maven outputs made alongside a protected PacketWeave build.

The caller supplies the independently verified source and the runtime JAR hash
already accepted by the protected native lane. This command only writes local
evidence. A caller must independently authenticate it before promotion.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
import io

from stage_verified_maven import (GROUP, GROUP_PATH, JAR_MAX, META_MAX, SHA1,
                                 SHA256, VERSION, child_regular, parse, require,
                                 verify_metadata)

# Reviewed producer variants. Adding a target needs an actual Maven task and a
# consumer compatibility test; existing deployment JARs are not enough.
PRODUCER = {
    "core": ("", "sources"),
    "forge-1.20.1": ("", "sources", "dev-shadow"),
}


def verify_consumer_variants(raw, target, name, stem, version):
    # File hashes alone cannot prove that Gradle actually resolves the right
    # consumer variant. Keep default API/runtime distinct from the explicit
    # Forge named capability, and verify their actual advertised attributes.
    variants = {v["name"]: v for v in parse(raw)["variants"]}
    expected = {
        "apiElements": ("java-api", "library", stem + ".jar"),
        "runtimeElements": ("java-runtime", "library", stem + ".jar"),
        "sourcesElements": ("java-runtime", "documentation", stem + "-sources.jar"),
    }
    if target == "forge-1.20.1":
        expected["developmentApiElements"] = ("java-api", "library", stem + "-dev-shadow.jar")
    require(variants.keys() == expected.keys(), "consumer Gradle variants differ")
    for variant, (usage, category, filename) in expected.items():
        record = variants[variant]
        attrs = record.get("attributes")
        capability = ([{"group": GROUP, "name": name + "-development", "version": version}]
                      if variant == "developmentApiElements" else [])
        require(type(attrs) is dict and attrs.get("org.gradle.usage") == usage
                and attrs.get("org.gradle.category") == category
                and [value["name"] for value in record.get("files", [])] == [filename]
                and record.get("capabilities", []) == capability,
                "consumer Gradle artifact, usage or capability differs")
        if category == "library":
            require(attrs.get("org.gradle.libraryelements") == "jar"
                    and (target != "forge-1.20.1" or attrs.get("org.gradle.jvm.version") == 17),
                    "consumer Gradle library attributes differ")
        else:
            require(attrs.get("org.gradle.docstype") == "sources",
                    "consumer Gradle sources variant differs")


def collect(archive, target, source, version, verified_runtime):
    require(target in PRODUCER, "no qualified Maven producer for target")
    require(SHA1.fullmatch(source) and len(version) <= 64 and VERSION.fullmatch(version)
            and SHA256.fullmatch(verified_runtime), "invalid source, version or runtime pin")
    artifact = "packetweave-" + target
    stem = f"{artifact}-{version}"
    rel = GROUP_PATH / artifact / version
    # All filenames are formed solely from the reviewed target catalog and
    # normalized exact version, not dynamically selected from archive content.
    jars, files = {}, {}
    for classifier in PRODUCER[target]:
        filename = stem + ("-" + classifier if classifier else "") + ".jar"
        raw = child_regular(archive, rel / filename, JAR_MAX)
        require(zipfile.is_zipfile(io.BytesIO(raw)), "invalid Maven JAR")
        digest = hashlib.sha256(raw).hexdigest()
        if not classifier:
            require(digest == verified_runtime, "Maven runtime is not the tested distribution JAR")
        jars[filename] = len(raw), digest
        files[filename] = digest
    if "dev-shadow" in PRODUCER[target]:
        require(files[stem + ".jar"] != files[stem + "-dev-shadow.jar"],
                "development variant is merely a runtime alias")
    for suffix in (".pom", ".module"):
        filename = stem + suffix
        raw = child_regular(archive, rel / filename, META_MAX)
        verify_metadata(raw, suffix == ".module", (GROUP, artifact, version), jars)
        if suffix == ".module":
            verify_consumer_variants(raw, target, artifact, stem, version)
        files[filename] = hashlib.sha256(raw).hexdigest()
    return {"schema": 1, "source_sha": source, "version": version,
            "targets": {target: files}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", required=True, type=Path)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--target", required=True, choices=sorted(PRODUCER))
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--verified-runtime-sha256", required=True)
    parser.add_argument("--manifest", required=True, type=Path)
    opts = parser.parse_args()
    try:
        git = ["/usr/bin/git", "-C", str(opts.checkout)]
        source = subprocess.check_output(git + ["rev-parse", "--verify", "HEAD^{commit}"],
                                         text=True, timeout=10).strip()
        require(source == opts.source_sha and not subprocess.check_output(
            git + ["status", "--porcelain", "--untracked-files=no"], timeout=10),
            "Maven producer checkout does not match authenticated source")
        attestation = collect(opts.archive, opts.target, source, opts.version,
                              opts.verified_runtime_sha256)
        raw = (json.dumps(attestation, sort_keys=True, separators=(",", ":")) + "\n").encode()
        fd = os.open(opts.manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        print(hashlib.sha256(raw).hexdigest())
    except (ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as exc:
        print(f"PacketWeave Maven inventory refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
