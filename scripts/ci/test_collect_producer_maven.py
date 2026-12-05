import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from collect_producer_maven import PRODUCER, collect
from stage_verified_maven import stage


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def jar(seed):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        out.writestr("producer.txt", seed)
    return buf.getvalue()


class Collect(unittest.TestCase):
    version = "0.1.6"
    source = "a" * 40

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def producer(self, target, *, alias=False):
        artifact = f"packetweave-{target}"
        stem = f"{artifact}-{self.version}"
        rel = Path("com/nstut") / artifact / self.version
        archive = self.root / target
        coordinate = archive / rel
        coordinate.mkdir(parents=True)
        files = {}
        variants = []
        main = jar(f"{target}-runtime")
        for classifier in PRODUCER[target]:
            sub = f"-{classifier}" if classifier else ""
            name = stem + sub + ".jar"
            raw = (jar(f"{target}-{classifier}")
                   if classifier and not (classifier == "dev-shadow" and alias) else main)
            files[name] = raw
            variant_names = {"": [("apiElements", "java-api"), ("runtimeElements", "java-runtime")],
                             "sources": [("sourcesElements", "java-runtime")],
                             "dev-shadow": [("developmentApiElements", "java-api")]}
            for variant_name, usage in variant_names[classifier]:
                variant = {"name": variant_name,
                           "attributes": {"org.gradle.usage": usage},
                           "files": [{"name": name, "url": name, "size": len(raw), "sha256": digest(raw)}]}
                if classifier == "sources":
                    variant["attributes"].update({"org.gradle.category": "documentation",
                                                  "org.gradle.docstype": "sources"})
                else:
                    variant["attributes"].update({"org.gradle.category": "library",
                                                  "org.gradle.libraryelements": "jar",
                                                  "org.gradle.jvm.version": 17})
                if classifier == "dev-shadow":
                    variant["capabilities"] = [{"group": "com.nstut", "name": artifact + "-development",
                                                "version": self.version}]
                variants.append(variant)
        files[stem + ".pom"] = (
            '<project xmlns="http://maven.apache.org/POM/4.0.0">'
            f"<groupId>com.nstut</groupId><artifactId>{artifact}</artifactId>"
            f"<version>{self.version}</version></project>"
        ).encode()
        files[stem + ".module"] = json.dumps({
            "formatVersion": "1.1",
            "component": {"group": "com.nstut", "module": artifact, "version": self.version},
            "variants": variants,
        }).encode()
        for name, data in files.items():
            (coordinate / name).write_bytes(data)
        return archive, rel, files, digest(main)

    def test_producer_inventory_hands_exact_bytes_to_consumer_staging(self):
        for target in PRODUCER:
            with self.subTest(target=target):
                archive, rel, files, runtime = self.producer(target)
                manifest = collect(archive, target, self.source, self.version, runtime)
                self.assertEqual(manifest["source_sha"], self.source)
                self.assertEqual(manifest["targets"][target], {k: digest(v) for k, v in files.items()})
                raw = json.dumps(manifest).encode()
                output = self.root / f"staged-{target}"
                stage(archive, raw, digest(raw), self.source, {target: set(PRODUCER[target])}, output)
                for name, value in files.items():
                    self.assertEqual((output / rel / name).read_bytes(), value)

    def test_producer_runtime_must_match_independently_tested_jar(self):
        archive, _, _, _ = self.producer("core")
        with self.assertRaisesRegex(ValueError, "not the tested distribution"):
            collect(archive, "core", self.source, self.version, "b" * 64)

    def test_producer_does_not_invent_unsupported_outputs(self):
        with self.assertRaisesRegex(ValueError, "no qualified Maven producer"):
            collect(self.root, "forge-1.16.5", self.source, self.version, "b" * 64)

    def test_producer_rejects_dev_shadow_alias(self):
        target = "forge-1.20.1"
        archive, _, _, runtime = self.producer(target, alias=True)
        with self.assertRaisesRegex(ValueError, "runtime alias"):
            collect(archive, target, self.source, self.version, runtime)

    def test_producer_rejects_incomplete_metadata(self):
        target = "forge-1.20.1"
        archive, rel, files, runtime = self.producer(target)
        module = next(name for name in files if name.endswith(".module"))
        (archive / rel / module).unlink()
        with self.assertRaises(FileNotFoundError):
            collect(archive, target, self.source, self.version, runtime)

    def test_producer_rejects_missing_development_capability(self):
        target = "forge-1.20.1"
        archive, rel, files, runtime = self.producer(target)
        module = next(name for name in files if name.endswith(".module"))
        path = archive / rel / module
        doc = json.loads(path.read_text())
        del next(v for v in doc["variants"] if v["name"] == "developmentApiElements")["capabilities"]
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "capability differs"):
            collect(archive, target, self.source, self.version, runtime)
