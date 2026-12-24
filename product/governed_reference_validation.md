# Governed reference/codebook validation

This layer checks exported Activity and Resource codes against an explicitly supplied reference snapshot. It is deterministic, exact-match, and fail-closed.

## What it can report

- `MATCH` — exact code exists. For a Resource check, the supplied UOM is also compatible after conservative spelling normalization; if the reference or the export row has no unit, the message says that the unit was not compared. For an Activity check, only the code was compared.
- `UNIT_MISMATCH` — Resource checks only: exact code exists but supplied UOM differs; no conversion is attempted.
- `NO_MATCH` — supplied code is absent from the governed reference snapshot.
- `NOT_CHECKED` — no source code was supplied.

The unit in an export row belongs to the resource (for example `HR` for an excavator), not to its parent Activity (for example `BCY`). The validator therefore never compares it with the Activity reference unit, and every matching Activity check states that the unit was not compared.

## Governance rules

- The reference snapshot must be explicitly supplied/approved for the review context.
- Project-specific approved reference data overrides generic fallback data.
- Duplicate normalized codes make the reference invalid and are rejected.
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
