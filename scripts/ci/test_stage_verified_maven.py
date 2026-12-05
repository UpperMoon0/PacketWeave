import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from stage_verified_maven import stage


class Stage(unittest.TestCase):
    source = "a" * 40
    name = "packetweave-forge-1.20.1"
    target = "forge-1.20.1"
    version = "0.1.6"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.root / "archive"
        self.version_path = Path("com/nstut") / self.name / self.version
        self.path = self.archive / self.version_path
        self.path.mkdir(parents=True)
        self.output = self.root / "new"
        self.stem = f"{self.name}-{self.version}"

    def fixture(self, *, external=False, pom_version=None):
        files = {}
        jar_names = [self.stem + ".jar", self.stem + "-dev-shadow.jar"]
        for i, name in enumerate(jar_names):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as jar:
                jar.writestr(f"fixture{i}.class", bytes([i]))
            files[name] = buf.getvalue()
        files[self.stem + ".pom"] = (
            '<project xmlns="http://maven.apache.org/POM/4.0.0">'
            f"<groupId>com.nstut</groupId><artifactId>{self.name}</artifactId>"
            f"<version>{pom_version or self.version}</version></project>"
        ).encode()
        files[self.stem + ".module"] = json.dumps({
            "formatVersion": "1.1",
            "component": {"group": "com.nstut", "module": self.name, "version": self.version},
            "variants": [{"name": f"v{i}", "files": [{
                "name": name, "url": "../foreign.jar" if external else name,
                "size": len(files[name]), "sha256": hashlib.sha256(files[name]).hexdigest(),
            }]} for i, name in enumerate(jar_names)],
        }).encode()
        for name, raw in files.items():
            (self.path / name).write_bytes(raw)
        return {
            "schema": 1, "source_sha": self.source, "version": self.version,
            "targets": {self.target: {name: hashlib.sha256(raw).hexdigest()
                                      for name, raw in files.items()}},
        }

    def run_stage(self, payload, digest=None, source=None):
        raw = json.dumps(payload).encode()
        stage(self.archive, raw, digest or hashlib.sha256(raw).hexdigest(),
              source or self.source, {self.target: {"", "dev-shadow"}}, self.output)

    def test_stages_exact_binary_variants(self):
        payload = self.fixture()
        self.run_stage(payload)
        dest = self.output / self.version_path
        for name, digest in payload["targets"][self.target].items():
            self.assertEqual((dest / name).read_bytes(), (self.path / name).read_bytes())
            self.assertEqual((dest / (name + ".sha256")).read_text().strip(), digest)
        receipt = json.loads((self.output / ".packetweave-maven-staged.json").read_text())
        self.assertEqual(receipt["source_sha"], self.source)
        self.assertIs(receipt["publication_authorized"], False)

    def test_no_overwrite(self):
        self.output.mkdir()
        marker = self.output / "already-published"
        marker.write_text("preserve")
        with self.assertRaises(FileExistsError):
            self.run_stage(self.fixture())
        self.assertEqual(marker.read_text(), "preserve")

    def test_does_not_synthesize_unarchived_variant(self):
        payload = self.fixture()
        del payload["targets"][self.target][self.stem + "-dev-shadow.jar"]
        with self.assertRaisesRegex(ValueError, "variant is absent"):
            self.run_stage(payload)
        self.assertFalse(self.output.exists())

    def test_digest_source_and_tampered_jar_are_rejected(self):
        payload = self.fixture()
        for kwargs, error in [({"digest": "b" * 64}, "manifest digest mismatch"),
                              ({"source": "b" * 40}, "mismatched protected manifest")]:
            with self.assertRaisesRegex(ValueError, error):
                self.run_stage(payload, **kwargs)
        (self.path / (self.stem + ".jar")).write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "artifact digest mismatch"):
            self.run_stage(payload)
        self.assertFalse(self.output.exists())

    def test_displaced_metadata_cannot_alias_other_binary(self):
        for kwargs, error in [({"external": True}, "unauthenticated JAR"),
                              ({"pom_version": "0.1.7"}, "coordinate differs")]:
            with self.assertRaisesRegex(ValueError, error):
                self.run_stage(self.fixture(**kwargs))
            self.assertFalse(self.output.exists())

    def test_reject_symlink_in_archive(self):
        payload = self.fixture()
        dest = self.path / (self.stem + ".jar")
        actual = self.root / "other"
        dest.rename(actual)
        dest.symlink_to(actual)
        with self.assertRaises(OSError):
            self.run_stage(payload)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
