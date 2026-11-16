# Publication corrections and preservation

This repository is a publication reading copy of the supplied REEF design documents and experimental archive. The corrections below clarify existing meaning and document availability; they establish no new design decisions, implementation results or operational permissions. Existing H identifiers remain the identifiers of the source revisions.

## Original sources

Before editing, all 287 source Markdown files were preserved byte for byte in [original-markdown.zip](REEF_Design_Documents/Historical_Archive/Publication_Originals/original-markdown.zip). The [source manifest](REEF_Design_Documents/Historical_Archive/Publication_Originals/source-manifest.json) records the paths, sizes and SHA-256 values of all 598 original files and the snapshot archive.

The original non-Markdown files remain unchanged. The existing H27 archive and run manifests, and every file they cover, remain unchanged and are verified directly against the current files. Corrections to prose and navigation are made only outside that protected set. Original wording, local paths, historical authorization records and source timestamps remain recoverable from the preserved Markdown ZIP.

## Wording corrections

| Source | Corrected meaning |
| --- | --- |
| [Integrated design](REEF_Design_Documents/03_Integrated_Design.md) | Startup verification alone does not establish protection against covert rollback or same-generation clones. B19, B20 and B21 describe access isolation, governance authority and bounded incident response, rather than an established certification procedure. Unconfirmed elements remain candidates, and the lifecycle implementation and verification remain outstanding. |
| [Decision register](REEF_Design_Documents/02_Decision_Register.md) | Final identity termination supplies no new consent. Later data handling still requires independently valid authority. P49 proposes automation within valid delegation; its implementation is unverified. P47-P49 are restored as table rows. |
| [D06/H9](REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H9.md) | Independent recovery requires authorized copies and indispensable materials outside the original host. |
| [D08/H3](REEF_Design_Documents/Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H3.md) | Credential rotation binds the new credentials to the same entity and invalidates the old credentials. |
| [D09/H2](REEF_Design_Documents/Topic_Conclusions/D09_Core_Service_Boundaries_Management_Interfaces_and_Human_Participation_H2.md) | The source-role table distinguishes what each source can establish and what it cannot establish on its own. |
| [D10/H3](REEF_Design_Documents/Topic_Conclusions/D10_Validation_Feasibility_and_Initial_Scope_H3.md) | Initialization depends on the authority and prerequisites defined by the relevant topic decisions; the source's reference to establishing a committee was a mistranslation. |
| [D01/H1](REEF_Design_Documents/Topic_Conclusions/D01_Individual_Identity_Birth_and_Lifecycle_H1.md) | The opening archive note concerns save receipts and read-back verification, not the location of authentication credentials. |
| [D06/H5](REEF_Design_Documents/Topic_Conclusions/D06_Resources_Storage_Costs_and_Recovery_H5.md) | Design sources do not demonstrate implemented or verified capabilities. |
| [D08/H4](REEF_Design_Documents/Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H4.md) and [D08/H6](REEF_Design_Documents/Topic_Conclusions/D08_Security_Permissions_Privacy_and_Governance_H6.md) | Unconfirmed runtime actions are described as unconfirmed. Historical save instructions and receipts concern the original editing operation. |
| [Current design guide](REEF_Design_Documents/00_Design_Guide.md) | Current revision labels and the D10/H27 entry are synchronized with the supplied files. References to the original ChatGPT library and earlier sharing restrictions are historical context. |

Historical snapshots may retain superseded or erroneous wording. Their links are repaired for repository browsing, and this correction register governs the interpretation of the identified errors. The original historical bytes remain in the source archive.

## Markdown emphasis corrections

The reading copies remove one unintended space immediately after the opening `**` delimiter on 154 lines across 53 documents, including 19 historical snapshots. One affected line also moves a separator space before its second opening delimiter. These changes restore strong emphasis without changing the wording, line breaks or other source bytes. The preserved original Markdown ZIP, source manifest and experimental data remain unchanged.

## Links and external evidence

Repository-local links resolve from the document that contains them. Historical snapshots were moved into an archive directory without rebasing some links; the reading copies repair those targets while preserving the originals in the ZIP.

Machine-local evidence hyperlinks are replaced with relative links to [external evidence availability](REEF_Design_Documents/Evidence_Access.md). Those entries explicitly state that the referenced artifacts are not included in this repository. A link to an availability entry is not a substitute for the experiment data and does not independently verify the historical result. No files from outside the supplied project were imported.

Historical machine identities, private-network addresses, deployment bindings and exact command transcripts can remain in original evidence. They are retained as evidence of the recorded environment, not reusable configuration. Navigation copies that contain sanitized environment placeholders are labeled as such. Preservation is not anonymization: the original-source ZIP and experimental records still contain their original environment information.

## Verification scope

[The publication verifier](tools/verify_publication.py) checks the original Markdown ZIP and its manifest, original non-Markdown byte preservation, existing H27 manifest hashes and local document links. It runs offline and writes no experimental files. Original experiment and VM-control scripts were not rerun for these editorial changes. External website availability and the truth of claims supported only by unavailable external evidence are outside this check.
