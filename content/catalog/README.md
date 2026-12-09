# Publishing the shared lesson catalog

The source lessons stay in their original collections. This index controls discovery in both household languages. A family plan saved with an older lesson keeps its own version.

| File | Edit when |
| --- | --- |
| `works.tsv` | The subjects, activities the child can actually try, or the short shelf descriptions change. Tags use the keys in `src/session_catalog.py`. |
| `editions.tsv` | Both editions of a work have been checked together. Each row names the existing selectors and their content revisions. For an R09 work, the source revision pins its whole authored row, including the listening variant where present. |

To prepare a release:

1. Read the English and Korean opening, unresolved question, possible replies, activity, ending and parent reading. Confirm that choices and materials promised by the lesson are present. A book entry must retain its reading boundary.
2. Check attribution and the permitted use of any adapted lesson or essential third-party asset. Ordinary background links are references. Where an R09 lesson reuses a previously attributed scenario, `adaptation_source` names the existing published record for that exact source URL. A recorded permission reflects the project's existing decision and does not establish rights to reproduce linked images, worksheets or whole books. External-only originals carry no playable ID.
3. Enter existing edition IDs explicitly. Equal titles or similar numbers are insufficient to pair older lessons. For R09, obtain each content revision from `prepare_library(selector)['content_revision']`, and the source revision from `_digest(session_library._editions()[0][number][1])`. For EA, obtain the local revisions from `prepare_everyday(selector)` and pin the digest of the ordered English and Korean revision strings. Update the two files in the same release.
4. Update any reviewed preparation bundle with matching citations for the new edition. Run `python -m unittest tests.test_session_catalog tests.test_bilingual_session_library tests.test_catalog_preparation tests.test_catalog_planning_handoff` against the complete release snapshot. Inspect `catalog_audit()` for held editions. A changed source pair stays out of discovery until both editions are repinned. For rollback, restore the matching source, index, and preparation files together.

The initial index carries forward the published R09 and bilingual legacy collections. It introduces no additional lesson text or third-party assets. English-only draft scenarios stay available through their historical selectors. The Korean brownie starter remains on hold for paired publication until its adaptation credit is present. Counts of held legacy selectors can include two unmatched editions of a similar activity.

## Reusable preparation

`preparation.json` contains optional coaching resources for exact localized starter IDs and their content revisions. Each reviewed lesson has the same investigations in both languages. Keep the comparison or small trial useful across plausible answers and within the lesson's materials and reading boundary. Write a concrete contrast, topic and focus cues, and the completed move that should retire it. Link factual questions to a background reading ID already owned by that edition. Do not copy external passages or include household records.

Optional `answer_units` give two or three ordered groups of short aliases for an observable answer. Match the action and its result or sequence. A shared object, an untested suggestion, and a reversed order should each leave the question available. The reviewed aliases are used locally after a reliable child final.

Update both localized bundles when the lesson changes. A missing bundle, outdated pin, or invalid reading falls back to ordinary preparation. The saved plan retains the exact material the parent opened. Run `python -m unittest tests.test_catalog_preparation tests.test_catalog_planning_handoff` before adding a bundle.
