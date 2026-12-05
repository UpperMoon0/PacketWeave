# PacketWeave Maven handoff (offline staging only)

A protected CI producer must archive the real Maven POM, Gradle module and all
required JAR variants together, under their exact `com/nstut/packetweave-*/VERSION`
paths. An independently authenticated manifest must bind each basename and
SHA-256 to the exact original source SHA. The staging script requires the
verified hash of those manifest bytes and the independently expected source;
it does not establish who signed the manifest or approve publication.

The manifest is a schema-1 JSON object with `source_sha`, `version` and
`targets`; each target maps exact file basenames to SHA-256. Supply one
`--target TARGET[,CLASSIFIER...]` for every expected coordinate. A runtime
JAR is always required for each. The declared classifier inventory must
match exactly, and all Gradle variants must reference the corresponding
authenticated file metadata. Use a new output path on a trusted staging
filesystem. Existing paths are never overwritten.

A release ZIP or a Jenkins archive of only the 12 distribution JARs is
insufficient: it does not contain the authentic Maven metadata or a verified
named/development variant when a consumer needs one. Do not relabel a runtime
JAR as a development JAR. Maven origin publication, registration, and cold
downstream resolution must be proven separately.

## Protected producer: core and Forge 1.20.1

Add the following task to the **same** protected Gradle invocation that
builds and verifies that lane (not a second Gradle campaign):

- Core: `-PpacketweaveMavenProducer :core:publishMavenJavaPublicationToPacketweaveStagingRepository`.
- Forge 1.20.1: `-PpacketweaveMavenProducer publishMavenJavaPublicationToPacketweaveStagingRepository`
  using the Forge target's wrapper and project directory.

The local Maven repositories are in `core/build/packetweave-maven` and
`targets/forge-1.20.1/build/packetweave-maven`, respectively. Neither task
publishes over the network. Forge's optional `-development` capability
exposes the pre-reobfuscation JAR as `dev-shadow`. The ordinary runtime and
API variants still point at the actual reobfuscated release JAR. Generated
POM and module metadata must reference the actual output bytes.

After the lane verifies its ordinary runtime JAR, run
`collect_producer_maven.py` with the exact protected checkout/source, release
version, and that verified JAR SHA-256. It inventories the generated POM,
module and the approved JAR variants without rebuilding; the protected owner
must attest the returned manifest digest. Archive only the attested files
and manifest; the repository directory's mutable metadata is not evidence of
an immutable coordinate. With such a manifest, `stage_verified_maven.py` can
then re-check and stage the same bytes without a build or publish.

The app exposes these commands via `python3 tools/jenkins_plan.py
--maven-producer`. The default plan is unchanged. The protected controller
must choose this mode, set `PACKETWEAVE_MAVEN_SOURCE_SHA` and
`PACKETWEAVE_MAVEN_VERSION` from its authenticated source/release record,
and archive only the exact declared Maven files plus
`build/packetweave-maven-evidence/<target>.json`. The plan first runs the
unchanged release-JAR contract and then uses the resulting runtime digest.
Producer manifests are worker evidence, not publication authorization; the
protected main promotion verifier must independently verify the source,
control pin, required checks, canonical release intent and inventory before
authorizing any reuse.
