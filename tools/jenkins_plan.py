"""Generate the Jenkins matrix from the existing release contract."""
import argparse
import json
import re
from release_contract import TARGETS


MAVEN_TASK = "publishMavenJavaPublicationToPacketweaveStagingRepository"
PRODUCER_OPT_IN = "-PpacketweaveMavenProducer"


def verify_producer(target, build_directory):
    # Capture only the release-contract-selected JAR. The legacy textual
    # result is already an exact filename from the protected build contract.
    # The central caller owns these environment pins and attests the result.
    manifests = "build/packetweave-maven-evidence"
    cmd = f"python3 tools/release_contract.py jar --target {target} --directory {build_directory}/libs"
    return "\n".join([
        f"jar_result=$(env -u GITHUB_OUTPUT {cmd})",
        'case "$jar_result" in jar_path=*) ;; *) exit 65 ;; esac',
        'jar_path=${jar_result#jar_path=}',
        'runtime_sum=$(sha256sum -- "$jar_path")',
        f"mkdir -p {manifests}",
        "python3 scripts/ci/collect_producer_maven.py --checkout . "
        f"--archive {build_directory}/packetweave-maven --target {target} "
        '--source-sha "$PACKETWEAVE_MAVEN_SOURCE_SHA" '
        '--version "$PACKETWEAVE_MAVEN_VERSION" '
        '--verified-runtime-sha256 "${runtime_sum%% *}" '
        f"--manifest {manifests}/{target}.json",
    ])


def plan(targets=TARGETS, *, maven_producer=False):
    result = [{'name': 'Loader-neutral core and Java 8/25 runtime tests', 'java': 17,
               'command': './gradlew :core:build :core:testJava8 :core:testJava25 --no-daemon --max-workers=1\n'
                          'python3 tools/release_contract.py jar --target core --directory core/build/libs'}]
    if maven_producer:
        result[0]['command'] = (
            f'./gradlew :core:build :core:testJava8 :core:testJava25 :core:{MAVEN_TASK}'
            f' {PRODUCER_OPT_IN} --no-daemon --max-workers=1\n'
            + verify_producer('core', 'core/build'))
    for target in targets:
        name = target['target']
        java = int(target['java'])
        if not re.fullmatch(r'[a-z]+-[0-9]+(?:\.[0-9]+)*', name) or java not in (8, 17, 21, 25):
            raise ValueError('Unsupported target or pinned build runtime')
        # Cold Loom/ForgeGradle setup on bounded Linux workers has exceeded
        # the shared one-hour stage default. Keep the longer bound narrow.
        minutes = 120 if name in {'fabric-1.16.5', 'forge-1.16.5', 'forge-1.20.1'} else 60
        result.append({'name': name, 'java': java, 'minutes': minutes,
                       'command': f'(cd targets/{name} && ./gradlew build --no-daemon --max-workers=1 --stacktrace)\n'
                                  f'python3 tools/release_contract.py jar --target {name} --directory targets/{name}/build/libs'})
        if maven_producer and name == 'forge-1.20.1':
            result[-1]['command'] = (
                f'(cd targets/{name} && ./gradlew build {MAVEN_TASK}'
                f' {PRODUCER_OPT_IN} --no-daemon --max-workers=1 --stacktrace)\n'
                + verify_producer(name, f'targets/{name}/build'))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument("--maven-producer", action="store_true",
                        help="stage real core and Forge 1.20.1 Maven outputs on their protected build lanes")
    args = parser.parse_args()
    print(json.dumps(plan(maven_producer=args.maven_producer)))
