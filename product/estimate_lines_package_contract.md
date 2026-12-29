# Review package version 2 and the comparison by content

## Purpose

A version 1 review package holds findings, but no estimate line. Two of them can only be matched by row number, so one inserted line turns every finding below it into news. Version 2 adds the audited lines, and two version 2 packages are compared by what the lines say.

Version 1 stays the ordinary package. Its bytes, its comparison, the Review Delta evidence bundle and the Review Timeline are unchanged.

## Version 2

`Download package with estimate lines` on the results page (`/export/package?lines=1`) gives `civil-estimate-review-package` with `package_version` 2. It holds every member of version 1 and:

- `lines.csv` with `sheet,row,bid_item,activity,resource_type,resource_code,description,unit,quantity,rate,amount`: every audited line in the order of the file, as text, with the spreadsheet guard of the other CSV files. A field without a mapped column is blank. Other columns of the estimate, such as category, markup or notes, are not included;
- `contents.estimate_lines_included = true` in the manifest.

The original estimate file is not included, but **the package shows quantities and prices**. The results page and the README in the package say so.

The verifier accepts versions 1 and 2 only. `lines.csv` is required in version 2 and refused in version 1. It also refuses, although the hashes fit: another number of lines than `rows_reviewed`, a row named twice, an invalid row number, a sheet that was not reviewed or has no complete column mapping, a value in a field without a mapped column, and a finding or reference check whose line is missing. It does not prove that the lines are those of the estimate file.

An archived review of a version 2 package keeps the lines for its next export. Nothing is audited from them.

## How lines are matched

1. **Sheets.** Sheets of one name belong together. A sheet without a partner goes to the one with the most lines in common; without a common line it stays alone and its lines are added or removed. (The sheet of a CSV file has the name of the file, so two versions seldom agree.)
2. **Identity.** Bid item, activity, resource type, resource code, description and unit. Case and spaces do not count, and units are compared like in the audit (`M` and `metre` are equal). A field that only one of the two audits had mapped is left out, and the page names it.
3. **Values.** Quantity, rate and amount, as numbers with 12 digits, so that `1,000.00` equals `1000` and the rounding noise of a spreadsheet is no change. Text that is not a number is compared as text.
4. **Another unit.** A line that is left over goes to a left-over line that differs in the unit only, if there is exactly one on each side. The unit is then shown as a change.
5. **Repeated lines.** If several lines of a sheet have one identity, they are paired in this order: the same values and the same neighbours; the same values; the same neighbours (a tax line follows the line above it); the order in the sheet. Pairs that rest on the order alone, or on neighbours that repeat as well, are marked `repeated line, paired by order` and counted on the page.

A pair is `CHANGED` if a value differs, otherwise `UNCHANGED`; lines without a partner are `ADDED` or `REMOVED`. A pair outside the longest run of lines that kept their order is also marked `order changed`. For two swapped lines that is one of the two.

## Findings and reference checks

They follow their line: a finding is the same if its line, rule and field are the same, wherever the row went. Its earlier review state then stands next to the later one. `Where` says whether the line itself is new or gone (`line added`, `line removed`), whether the line exists in both versions (`same line`), or whether the finding is about the whole file or a whole sheet; that of a sheet stays with its sheet, also under a new name. The evidence of R008, and of R003 and R015 where one finding stands for several rows, lists those rows; only their number is compared.

A finding that compares lines with each other, such as the rate outlier R015, can change on a line that did not change, because its evidence names the median of the others.

## Limits

- A line with a corrected description or code appears as removed and added; no similar line is suggested.
- The limits of the comparison stay: 1000 findings and 1000 reference checks per package.
- The result is shown on the page only. The evidence bundle and the Timeline take version 1 packages; the page refuses to build a bundle from version 2.
- If one of the two packages is version 1, the comparison is the one by row number.
- No total is compared, and no change is called better, worse, correct or approved.
