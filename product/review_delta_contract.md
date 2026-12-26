# Review Delta / Change Intelligence contract

## Purpose

Review Delta compares two already-exported, verified review-package ZIP snapshots and explains what changed between them. It is a comparison of archived review evidence, not a new estimate audit and not a judgement about which snapshot is correct.

## Safety boundary

Before comparison, both packages must pass the existing ZIP/integrity and semantic package validation. Comparison runs entirely in memory and creates no review session. Original estimate/reference bytes are not reconstructed or required.

The comparator must never claim that a changed finding, human disposition, or reference result is an improvement, regression, approval, or bid-readiness signal. It reports evidence drift only.

Each package may hold at most **1000 findings and 1000 reference checks**, the same limit as archived continuation. A larger package can still be verified, but it cannot be compared and the page says so.

## Finding comparison

Findings are aligned by the deterministic anchor `(sheet, row, rule_id, field)`. Duplicate anchors fail closed because an ambiguous comparison would be misleading.

For aligned findings, deterministic evidence consists of severity, message, evidence text, and recommended action. Human review state consists of review status and reason.

Each aligned finding is classified as:

- `UNCHANGED`
- `REVIEW_CHANGED` — only human review status/reason changed
- `EVIDENCE_CHANGED` — deterministic evidence changed while review state did not
- `EVIDENCE_AND_REVIEW_CHANGED` — both changed

Anchors present only in the later snapshot are `ADDED`; anchors present only in the earlier snapshot are `REMOVED`.

The row number is part of the anchor, because a review package holds no estimate line and most findings do not name theirs. A line inserted or deleted between two versions therefore turns the unchanged findings below it into `REMOVED` plus `ADDED`, separates them from their earlier review state, and can align findings of two different lines. The result page says so and shows the rows reviewed on both sides. Two packages of version 2 hold their estimate lines and are matched by content instead; see `product/estimate_lines_package_contract.md`. Everything below describes the comparison of version 1 packages.

## Reference comparison

Reference checks are aligned by `(reference_type, sheet, source_row, code)`. Duplicate anchors fail closed.

Aligned reference checks compare status, reference code, reference unit, and message. They are classified as `UNCHANGED` or `CHANGED`; unmatched checks are `ADDED` or `REMOVED`.

Reference snapshot metadata is compared separately by role (`activity` / `resource`) so a changed filename, revision/label, byte size, SHA-256, or authority-status evidence is visible even when row-level checks happen to match.

## Package lineage

The report records each package filename, SHA-256, package version, source estimate filename, and archived/live session provenance when available. Package identity differences are descriptive only.

## UI

A dedicated local `/compare-review-packages` screen accepts exactly two review-package ZIPs under the existing multipart size limits. Uploaded package bytes are not added to `SESSIONS` and are not written to disk.

The result page shows summary counts and bounded tables of changed findings, changed reference checks, and reference metadata drift. Unchanged rows are counted but omitted from the default detail tables.

## Portable evidence export

The same two-package form can submit to `/export-review-delta`. Both review packages are independently re-verified and compared again before any export bytes are returned. The route creates no review session and retains no uploaded package bytes.

The resulting ZIP is a separate `civil-estimate-review-delta-export` format, version 1. It is **not** a review package and must not be treated as an archived-review restoration input.

The bundle contains:

- `manifest.json` — package lineage, delta counts, content declarations, and explicit safety flags;
- `review_delta.json` — the full machine-readable comparison result;
- `finding_changes.csv` — flattened finding delta rows;
- `reference_changes.csv` — flattened standard Activity/Resource reference-check delta rows;
- `reference_metadata_changes.csv` — flattened standard reference metadata drift;
- `README.txt` — human-readable safety boundary; and
- `integrity.json` — SHA-256 and byte size for every other export member.

Member names, JSON serialization, CSV ordering, ZIP member ordering, and ZIP timestamps are deterministic so the same comparison result produces byte-identical export bytes. CSV cells beginning with spreadsheet-formula prefixes are escaped.

The export does not embed the original review-package ZIPs, original estimate/reference bytes, or session-only Operational Crew/Production evidence. Operational evidence is not part of review-package v1 and therefore is not reconstructed or invented during Review Delta export.

A comparison whose bundle would exceed the verifier's own limits (25 MB per member, 75 MB uncompressed, 50 MB ZIP) is refused at export.

Export creation fails closed unless the comparison continues to assert `session_created=false`, `re_audit_performed=false`, `correctness_inferred=false`, `readiness_inferred=false`, and `heavybid_import_validated=false`.

## Independent portable-export verification

A separate local `/verify-review-delta` flow accepts one `civil-estimate-review-delta-export` v1 ZIP. Verification runs entirely in memory, writes nothing to disk, and creates no review session.

The verifier requires the exact supported root-file member set and rejects directory entries, duplicate names, unsafe paths, missing/unexpected members, unreadable ZIP content, unsupported identities, oversized members, and excessive total uncompressed size.

JSON members with a repeated key, extreme nesting, or a boolean where a version number is required are rejected.

After ZIP structure checks, `integrity.json` must exactly describe every non-integrity member by byte size and SHA-256. Integrity success alone is not sufficient. The verifier then treats `review_delta.json` as the canonical archived comparison evidence and enforces:

- supported comparison identity/version;
- required no-session/no-re-audit/no-correctness/no-readiness/no-HeavyBid-validation flags;
- boolean lineage comparison fields;
- unique finding anchors `(sheet, row, rule_id, field)`;
- unique reference anchors `(reference_type, sheet, source_row, code)`;
- at most one metadata row per supported `activity` / `resource` role;
- supported change-type vocabularies only;
- string-only changed-field lists;
- the exact v1 field set and value types of the comparison, both package lineages, and every row, anchor, evidence and review object; unknown or missing fields are rejected;
- known values only: rule ID and the one severity of that rule, reference status and type, review state, source session mode, and the authority status `NOT_ESTABLISHED_BY_APP`;
- the finding IDs of each package run from 1 without a gap or a repeat, and its `rows_reviewed` is at least 1 and not lower than the number of rows that its findings, or its checks of one reference type, name;
- no negative row or file size, reference source rows from 1, and a well-formed SHA-256 for every reference file;
- one content per hash: if both sides carry the same package SHA-256, their lineages (apart from the package filename) and every row must be equal; one reference file SHA-256 has one size, in both roles and on both sides, and gives one answer for a code: not listed, or listed with one reference code and one unit. A unit that is blank on one side only passes, because earlier versions read a unit column with spaces around its name as blank. Those versions also lost an apostrophe before a formula sign (`'-5` became `-5`), so a code that starts with such a sign is not compared, and apostrophes in front of a unit are ignored;
- `MATCH` and `UNIT_MISMATCH` name the checked code as the reference code; `NO_MATCH` and `NOT_CHECKED` carry no reference code or unit;
- lineage identity: a valid package SHA-256, the supported package format/version/integrity version, and `same_*` flags that agree with the two lineages;
- before/after evidence that belongs to its own anchor;
- change types and changed-field lists derived again from the before/after evidence with the same rules as the comparator;
- finding/reference/reference-metadata summary counts recomputed from the actual change rows.

From that canonical JSON evidence, the verifier deterministically regenerates the expected manifest and all three CSVs and requires exact agreement with the archived bytes. It also requires the supported README safety text. Therefore a bundle that has merely been internally re-hashed after altering counts, change types, anchors, manifest fields, or CSV evidence fails closed.

Successful verification returns only bounded escaped preview evidence plus lineage/count metadata; each previewed text is cut at 500 characters while the ZIP keeps it in full. It proves **bundle structure, hashes, and internal semantic consistency only**. Someone who edits a bundle and renews its hashes can still change whatever nothing else in the bundle contradicts. Verification does not prove:

- that this app wrote the bundle, or that the packages and reference files behind the recorded SHA-256 values exist; compare the values with the original files;
- that the findings and checks follow from the estimate, because its rows are not in the bundle: a finding left out with the others renumbered, a `MATCH` in place of a `UNIT_MISMATCH`, or a higher `rows_reviewed` is not noticed;
- what a reference file really lists: only checks that name the same file and contradict each other are noticed;
- that the free text (messages, evidence, reasons, codes, sheet names, filenames, revision labels) is what the app wrote, or that a message fits its status;
- which snapshot is older: `earlier` and `later` are the order in which the two packages were chosen;
- that either estimate is correct, that a review package still matches the current project files, that a reference was authoritative, that a change is an improvement or a regression, or that HeavyBid import is valid.

Session-only Operational Crew/Production evidence remains outside review-package v1 and delta-export v1 and is never reconstructed or inferred during verification.

## Explicit non-goals

- no deterministic re-audit;
- no estimate/source restoration;
- no list of changed quantities, prices or estimate lines from version 1 packages, because they hold none; the page says so;
- no automatic disposition changes;
- no reference reruns;
- no HeavyBid writer/import action;
- no claim that fewer findings or different review states mean a better estimate.
