# Governed reference/codebook validation

This layer checks exported Activity and Resource codes against an explicitly supplied reference snapshot. It is deterministic, exact-match, and fail-closed.

## What it can report

- `MATCH` — exact code exists. The supplied UOM is also compatible after conservative spelling normalization, unless the message says that the unit was not compared: the reference or the export row has no unit, both hold a placeholder, or an Activity check met a row with a Resource Code.
- `UNIT_MISMATCH` — exact code exists but supplied UOM differs; no conversion is attempted.
- `NO_MATCH` — supplied code is absent from the governed reference snapshot.
- `NOT_CHECKED` — no source code was supplied, or only a placeholder for one.

The unit in a row with a Resource Code belongs to that resource, for example `HR` for an excavator, not to its parent Activity, for example `BCY`. The validator does not compare it with the Activity reference unit. The message of the check states that. The results page counts all checks whose unit was not compared, for this reason or because one side has no unit, because the default view shows exceptions only. In a package of an earlier version that is opened again, a check of an export row without a unit is not counted, because the package does not show it.

A row without a Resource Code, as in an export that holds only Activities, has its unit compared with the Activity reference unit. A Resource Type alone (`Labor`, `Subcontract`) does not change that, because exports of Activities have such a column too. An export that lists resources without codes therefore gets unit mismatches for them; the message says that the audit has no Resource Code for the row. The same happens if the Resource Code column was not mapped.

An entry that stands for "no code" is treated like a blank, for the Activity as for the Resource, and the check shows the entry. These are `N/A` in its spellings (`N.A.`, `(N/A)`), `NULL`, spreadsheet errors such as `#N/A`, `#REF!` or `#NAME?`, and an entry without a letter or digit, such as `-`. `0` (also `0.00`) is one of them because Excel writes it for a link to an empty cell; it counts as a code only if the supplied reference lists it. Words such as `NA`, `NONE` or `TBD` and numbers such as `10` or `000` can be real codes, so they count as codes: replace them with a blank before the upload if they mean "none". `N/A`, `NULL` or a spreadsheet error as the unit on both sides counts as not compared; on one side only it stays a `UNIT_MISMATCH`.

## Governance rules

- The reference snapshot must be explicitly supplied/approved for the review context.
- Project-specific approved reference data overrides generic fallback data.
- An activity code may repeat, as in a list by item, if every row gives the same unit after spelling normalization. `MH` and `HR` are different units. A repeated activity code with another unit or without one, and any repeated resource code, makes the reference invalid and is rejected.
- Matching is exact after case/whitespace normalization; there is no fuzzy code guessing.
- The validator never invents a replacement code.
- The validator never updates estimate rows.
- The validator never treats historical cost values as current pricing authority.
- BCY, LCY, and CCY remain distinct.
- US ton and metric tonne remain distinct.
- Unit mismatches are review prompts only; no physical conversion is performed.

## Public repository boundary

The bundled CSV files under `samples/` are fictional test references only. They are not employer, HCSS, supplier, client, or project codebooks and must not be treated as production authorities.

A future private/company workflow may load an approved project-specific Activity/Material/Resource reference, but that governed source must remain separate from the public synthetic fixtures.

## HeavyBid boundary

A codebook match does not prove that a HeavyBid import is valid. Any future HeavyBid-readable output remains subject to project-specific baseline controls and independent test-import validation. Keep `HEAVYBID_IMPORT_VALIDATED=false` until that separate gate is passed.
