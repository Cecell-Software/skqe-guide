# skqe-guide

An encyclopedia of Skyrim SE record types and field signatures, and the error guide: one page per check code of
[SkQE](https://github.com/cecell/skyrim-query-engine) and one per record type and subrecord of its field catalog,
published at
<https://cecell-software.github.io/skqe-guide/>.

## Build

Python 3, no packages.

    python tools/build.py            # writes site/ (not committed)
    python tools/check_public.py     # public-text rules; fails on any problem
    python tools/check_truth.py     # no effect claim without an evidence row; fails on any problem
    python tools/check_pages.py      # nothing said twice, record types as the catalogue and the CK survey have them
    python tools/check_links.py --http
    python tools/serve.py            # http://127.0.0.1:8123/skqe-guide/

The output is deterministic. GitHub Actions (`.github/workflows/pages.yml`) builds, checks and deploys.

## Layout

| Path | What it holds |
|---|---|
| `data/catalog.json` | facts taken from SkQE: rules, tiers, fields, checks |
| `data/evidence_public.csv` | what the Creation Kit and the game were found to do, as plain sentences |
| `data/field_notes.csv` | the value a rule judges, where SkQE's rule does not name it, and when it applies |
| `data/sql_candidates.csv` | queries measured to differ from the check; their pages say they list candidates |
| `data/fields.json` | the field catalog: layout rows, value and flag lists, condition functions |
| `data/field_evidence_public.csv` | what the Creation Kit was found to do with single values, as plain sentences |
| `data/export_empty.csv` | export columns that stayed empty on the base masters (from `test_commands.py`) |
| `data/patterns.json`, `data/pattern_examples.json` | the catalog's patterns, and one real record per construct |
| `data/record_names.csv`, `data/record_counts.csv`, `data/entry_notes.csv` | record type names, their counts in the base masters, and the hand-written descriptions |
| `data/place_text.csv` | a check's sentence for one of its fields, where the common one names other fields |
| `data/check_targets.csv` | checks written as code that name the record type a value must have |
| `data/limit_notes.csv` | the one statement of a value's limits, where it needs its own words |
| `data/base_masters.json` | what the five base masters hold: records lacking a subrecord, values outside a stated range, flag bits set, findings of SkQE's check |
| `data/extra_bit_names.csv` | a flag bit SkQE reads that its list does not name |
| `data/check_codes.csv` | the code registry: append-only, a number is never reused |
| `content/` | hand-written pages and the style and scripts |
| `tools/` | generator and checks |

Each range of a value is written once, under Valid Data, with everyone that applies it (`tools/limits.py`);
`tools/check_truth.py` fails on a range written twice.

Field signature entries are `/fields/<record type>/<subrecord>/`, data types `/datatypes/<type>/`; the lists they link are `/enums/`, `/flags/` and `/functions/`.

## Updating from a new SkQE

    python tools/extract.py --skqe <skqe checkout> --tiers <check_tiers.csv> --skqe-w <skqe-w> --released-db <db>

    python tools/extract_fields.py --skqe <skqe checkout> --skqe-w <skqe-w> --released-db <db>
    python tools/extract_examples.py --skqe <skqe checkout> --released-skqe <skqe> --skqe-w <skqe-w> --data <Data>
    python tools/check_fields.py --skqe <skqe checkout> --released-db <db>   # after the build

Then what the base masters hold (the ranges are read from a built site, so build, extract, build again):

    python tools/extract_base.py --released-db <db> --released-skqe <skqe> --skqe-w <skqe-w> --data <Data>
    python tools/check_pages.py --released-db <db> --released-skqe <skqe> --skqe-w <skqe-w> --data <Data>

The second counts the base masters again (about ten minutes) and fails when a page states, without saying so, what
they contradict. Both need a database built from the five base masters alone:

    skqe build-db --out five.db --data <Data> --plugins Skyrim.esm,Update.esm,Dawnguard.esm,HearthFires.esm,Dragonborn.esm

`<db>` is a small database built with the released SkQE 0.98.1 `skqe build-db`, so the SQL on the pages names only columns a
reader has. Then run `tools/test_commands.py` (it needs a game installation and runs every command and query shape
shown on the pages) and build. Release and address constants are at the top of `tools/build.py`.

A new check gets the next free number of its family. Never edit or remove a line of `data/check_codes.csv`.

## Rules for text

True before complete: a consequence is stated only where there is evidence for it, and every code page says whether
its effect is confirmed. "Confirmed" comes only from a row of `data/evidence_public.csv`;
`tools/check_truth.py` enforces that, and `tools/check_public.py` enforces what must not appear.

## Licence

The text of the guide is licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Names taken
from SkQE's catalog keep their own terms, including the Mozilla Public License 2.0 (`LICENSES/MPL-2.0.txt`); see the
guide's "About and licences" page.
