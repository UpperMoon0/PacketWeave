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
