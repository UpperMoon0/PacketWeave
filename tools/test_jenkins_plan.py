import subprocess
import unittest
from jenkins_plan import plan


class JenkinsPlanTests(unittest.TestCase):
    def test_new_release_target_is_automatically_built_and_verified(self):
        target = {'target': 'forge-1.99.1', 'java': '17'}
        result = plan([target])
        self.assertEqual(result[-1]['name'], target['target'])
        self.assertIn('targets/forge-1.99.1 && ./gradlew build', result[-1]['command'])
        self.assertIn('jar --target forge-1.99.1', result[-1]['command'])

    def test_only_cold_loader_targets_receive_extended_budget(self):
        by_name = {item['name']: item for item in plan()}
        for name in ('fabric-1.16.5', 'forge-1.16.5', 'forge-1.20.1'):
            self.assertEqual(by_name[name]['minutes'], 120)
        for name, item in by_name.items():
            if name not in ('fabric-1.16.5', 'forge-1.16.5', 'forge-1.20.1') and 'minutes' in item:
                self.assertEqual(item['minutes'], 60)

    def test_unrecognized_runtime_or_unsafe_target_fails_before_commands(self):
        for target in ({'target': '../escape', 'java': '17'}, {'target': 'forge-1.20.1', 'java': '99'}):
            with self.assertRaises(ValueError):
                plan([target])

    def test_maven_producer_is_opt_in_and_uses_same_qualified_gradle_invocation(self):
        normal = plan()
        protected = plan(maven_producer=True)
        affected = {"Loader-neutral core and Java 8/25 runtime tests", "forge-1.20.1"}
        for before, after in zip(normal, protected, strict=True):
            if before["name"] in affected:
                cmd = after["command"]
                self.assertNotIn("packetweaveMavenProducer", before["command"])
                self.assertEqual(cmd.count("./gradlew"), 1)
                self.assertGreater(len(cmd.splitlines()), 5)
                subprocess.run(["bash", "-n"], input=cmd, text=True, check=True)
                self.assertIn("publishMavenJavaPublicationToPacketweaveStagingRepository", cmd.splitlines()[0])
                self.assertIn("release_contract.py jar --target", cmd)
                self.assertIn("collect_producer_maven.py", cmd)
                self.assertIn('"${runtime_sum%% *}"', cmd)
                self.assertIn("$PACKETWEAVE_MAVEN_SOURCE_SHA", cmd)
                self.assertIn("$PACKETWEAVE_MAVEN_VERSION", cmd)
            else:
                self.assertEqual(before, after)
