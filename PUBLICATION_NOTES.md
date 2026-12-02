# Publication preservation and provenance

The implementation tree and the complete design archive now have separate roles.
`main` carries active code, current contracts and evidence references. `design`
maintains the full design and publication archive. The migration baseline is
`3f675ba3b66ee49dee3c00269505ad67c2400ca8`.

The [original publication notes](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/PUBLICATION_NOTES.md) remain the source
for the historical wording corrections and their scope. The
[source manifest](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Historical_Archive/Publication_Originals/source-manifest.json)
records 598 original files: 287 Markdown snapshots and 311 non-Markdown files,
all originally under `REEF_Design_Documents/`. It does not cover the later
`prototypes/` code or `tools/` files. The
[preserved originals](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/Historical_Archive/Publication_Originals/README.md)
and the H27 evidence remain byte-preserved at their original paths on `design`.
H27 preservation also covers referenced files outside its own directory; its
manifests must be checked as a complete dependency set.

Main does not duplicate that archive or modify its manifests to fit the active
layout. Required runtime helpers are derived working copies under
`experiments/support/`; their originals stay in the fixed design snapshot.
The [migration map](docs/provenance/migration-map.json) records old and new paths.
The [source register](docs/provenance/design-sources.json) records the original
Git blob, SHA-256, byte count, commit and path for migrated material and linked
historical sources. Derived code is expected to differ after imports and entry
points are repaired; a baseline hash never certifies the new implementation.

Migrated historical Markdown keeps its original command examples, verdicts,
source digests and measurements. Its banner and navigational links distinguish
that record from [current instructions](docs/development.md). In particular,
failed and partial results remain failed and partial. A link to an unavailable
external artifact does not make the artifact present or independently verified.

## Separate checks

On `design`, the original `tools/verify_publication.py` continues to verify the
original Markdown ZIP, source manifest, unchanged original non-Markdown files,
H27 manifests and local document links. It must not skip missing original files.

On the implementation tree, [verify_repository.py](tools/verify_repository.py)
checks current structure, dependency rules, document links and pinned Git source
identity. It fails if a required Git object is unavailable. It does not run
archived experiment scripts, repeat historical live runs or assert that external
evidence is available. Historical preservation and current implementation
verification remain distinct checks.
