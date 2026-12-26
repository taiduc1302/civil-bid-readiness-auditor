"""Static fictional onboarding content for the local review workflow.

Runtime feature installation is intentionally owned by ``runtime_composition``;
importing this content module has no server side effects.
"""
from __future__ import annotations


def guide_body() -> str:
    return """
<div class='notice'><strong>Fictional training data only.</strong> This walkthrough teaches the review workflow. It does not prove estimate correctness, reference authority, bid readiness, or HeavyBid import validity.</div>
<section class='card'>
<h2>1. Start with the synthetic estimate</h2>
<p>Use the bundled synthetic sample to see an intentionally imperfect estimate create a deterministic review queue.</p>
<form action='/sample' method='post'><button type='submit'>Run synthetic sample</button></form>
</section>
<section class='card'>
<h2>2. Confirm mapping, then audit</h2>
<p>Review Description, Quantity, Unit, and Rate before running the audit. Optional hierarchy/resource mappings stay editable even when preselected. If the page offers wrong column names, choose the right row under &#x27;Row with the column names&#x27;.</p>
<p>After audit, focus on affected rows, priority rows, rule evidence, and source row linkage. The legacy score is secondary and is not a certification.</p>
</section>
<section class='card'>
<h2>3. Work the review queue</h2>
<p>Use the attention summary, Priority/Open quick views, free-text search, and filters. Sort by priority, source, rule, sheet, or review status; optionally group by sheet, rule, or review status.</p>
<p>Use the page skip links to move between attention, filters, findings, and references with the keyboard.</p>
<p>When you save visible review states or use the two-step bulk review flow, the current review-view filters, sorting, grouping, searches, and reference-view settings are preserved, also after several saves in a row.</p>
</section>
<section class='card'>
<h2>4. Record human dispositions</h2>
<p>Try Reviewed, Needs correction, Accepted, or Suppressed on fictional findings. Suppressed requires a reason. Review state never edits the estimate or deterministic finding.</p>
<p>For bulk practice, check only the individual fictional findings you intend to change, choose a target review state, acknowledge human ownership, and preview the exact rows before confirming. Filters never select hidden rows automatically.</p>
</section>
<section class='card'>
<h2>5. Explore governed reference evidence</h2>
<p>Start a separate fictional structured estimate. It uses the bundled HeavyBid-style resource-export fixture and opens the same editable mapping page used by normal uploads.</p>
<form action='/sample-structured' method='post'><button type='submit'>Run structured fictional sample</button></form>
<p>After auditing that sample, download one or both fictional references and upload them manually in the Governed reference validation section:</p>
<p><a class='button' href='/demo/reference/activity'>Download fictional Activity reference CSV</a> <a class='button' href='/demo/reference/resource'>Download fictional Resource reference CSV</a></p>
<p><strong>References are never auto-applied.</strong> An optional revision/label is recorded exactly as entered. Reference metadata records role, filename, revision/label, byte size, and SHA-256 with <code>authority_status=NOT_ESTABLISHED_BY_APP</code>. MATCH or a recorded hash does not establish authority.</p>
</section>
<section class='card'>
<h2>6. Review reference results</h2>
<p>The reference view starts with Exceptions and supports status/type filters, metadata-aware search, sorting, and grouping. These controls change only the presentation view.</p>
</section>
<section class='card'>
<h2>7. Export and verify a review snapshot</h2>
<p>Download the review package ZIP after reviewing findings and optional references. It contains review/report files plus <code>integrity.json</code>; original estimate/reference bytes are intentionally excluded.</p>
<p>Return to the home page and use <strong>Verify review package ZIP</strong> to check recorded member structure, hashes, and the bounded read-only semantic snapshot without restoring a review session.</p>
</section>
<section class='card'>
<h2>8. Continue archived human review without pretending to re-audit</h2>
<p>After a package verifies, the separate <strong>Archived review continuation</strong> flow can recreate only the archived findings, human dispositions, and recorded reference evidence in a temporary review session. You must select the ZIP again and acknowledge that the original estimate/reference bytes are absent.</p>
<p>Archived continuation can use review filters, single-row/bulk dispositions, and review exports. It cannot remap source columns, rerun deterministic audit rules, or replace/rerun governed references. A re-exported package records snapshot-derived provenance.</p>
<p><a class='button' href='/continue-review-package'>Open archived review continuation</a></p>
</section>
<section class='card'>
<h2>9. Compare two review cycles with Review Delta</h2>
<p>Use two exported review-package ZIPs as Earlier and Later snapshots. Review Delta re-verifies both packages, then distinguishes deterministic finding-evidence drift from human review-state changes and separately compares governed reference checks and reference metadata.</p>
<p>The comparison is descriptive only. Added/removed findings or changed statuses do not mean an estimate improved or worsened, and no audit rules are rerun. Ordinary packages are matched by row number, so lines inserted between the versions make unchanged findings appear as removed and added. Two packages saved with <strong>Download package with estimate lines</strong> are matched by content and also show new, deleted and changed lines.</p>
<p><a class='button' href='/compare-review-packages'>Open Review Delta</a></p>
</section>
<section class='card'>
<h2>Safety state</h2>
<p><code>NOT_PRODUCTION_READY=true</code><br><code>NOT_ESTIMATOR_VALIDATED=true</code><br><code>HEAVYBID_IMPORT_VALIDATED=false</code></p>
<p><a href='/'>Back to home</a></p>
</section>
"""