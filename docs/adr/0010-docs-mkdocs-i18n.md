# ADR-010: Documentation with MkDocs Material and static i18n

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-11 |
| Tasks | 1.8 (docs build in CI), 1.9 (phase 1 documentation) |

## Context

The project owner and the users read in two languages, English and Brazilian Portuguese, and the documentation has to stay in sync (principle P1). The site is static, built from Markdown in the repository, and the toolchain must follow the same pinning rules as the rest of the stack (ADR-006).

## Decision

1. **Material for MkDocs with `mkdocs-static-i18n`**, in the *suffix* structure: `docs/<path>/name.md` is English and `docs/<path>/name.pt.md` is Portuguese. The README pair is `README.md` and `README_PT.md`. Every page exists in both languages, with the same headings, tables and code blocks.
2. **`mkdocs` stays below 2.** `tools/ci/pyproject.toml` declares `mkdocs<2` with a comment: MkDocs 2.x is a rewrite without the plugin API that Material and the i18n plugin use, so the project stays on 1.x until both support it.
3. **The toolchain is pinned like everything else.** `mkdocs`, `mkdocs-material` and `mkdocs-static-i18n` are locked with hashes in `tools/ci/uv.lock`, and CI runs them in the pinned CI tool image. `mkdocs.yml` uses the `mkdocs-static-i18n` 1.x syntax.
4. **The build is strict.** `mkdocs build --strict` fails on a broken link, a missing nav entry or a missing anchor (`validation.nav.omitted_files: warn` and `validation.links.anchors: warn`, which `--strict` turns into errors).
5. **Parity is checked by a script.** `scripts/check-bilingual.py` fails when a page has no twin or when a pair differs in structure: heading levels, table rows and columns, code block languages and sizes, and links. Text, heading wording and comments in code blocks may differ, which is what a translation is.
6. **Stable anchors.** The Portuguese heading would give a different slug. A heading that another page or a script links to gets an explicit id with `attr_list`, identical in both languages (`## Next steps {#next-steps}`). The bootstrap script prints a link to such an anchor.
7. **New pages go in the nav**, and titles that differ in Portuguese go in `nav_translations`. ADRs are `docs/adr/NNNN-short-title.md` and `.pt.md` with the sections Context, Decision, Alternatives considered and Consequences.
8. **Versions in prose come from `versions.env`.** The compatibility page quotes them, and `scripts/ci/check-docs-versions.py` fails CI when a value there differs from `versions.env`. Other pages link to that page instead of repeating numbers.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Zensical, the successor of Material | It has no native i18n yet. Migrate once it does |
| MkDocs 2.x | A rewrite without the plugin API that Material and the i18n plugin need |
| The folder structure of `mkdocs-static-i18n` (`docs/en/`, `docs/pt/`) | The suffix structure keeps the two files of a page side by side, which makes parity easy to see in a diff |
| English only | The project is bilingual by rule (P1) |

## Consequences

Positive:

- A reader switches language on the same page, and a reviewer sees both files in one diff.
- Broken links, missing anchors and missing translations fail CI instead of reaching the site.
- The documentation tools cannot drift: the same lock builds the site on a laptop and in CI.

Negative:

- Every change costs two edits. This is intentional, but it slows documentation work.
- The structure check cannot tell whether the translation is faithful. A reviewer still reads both.
- Explicit anchor ids are manual. Forgetting one on a heading that is linked to breaks the strict build (this is the intended failure).
- The documentation is tied to MkDocs 1.x until Material and the i18n plugin support 2.x, or until the move to Zensical.

## Implementation

- `mkdocs.yml`: theme, `i18n` plugin (suffix), `nav_translations`, `validation`, Markdown extensions (`attr_list`, `admonition`, `toc`, Mermaid through `pymdownx.superfences`).
- `docs/assets/styles/brand.css` and `docs/assets/images/`: the visual identity. The style sheet is the reference for the palette. The horizontal logo is for the header and the READMEs (one file for dark and one for light backgrounds), the vertical one for the home page; the symbol is never narrower than 48 px, and below that the simplified favicon is used.
- `tools/ci/pyproject.toml` and `tools/ci/uv.lock`: the pinned toolchain; `scripts/ci/py.sh` and `scripts/ci/lint.sh mkdocs bilingual` run it.
- `scripts/check-bilingual.py` and `scripts/ci/check-docs-versions.py`.
- The `docs` job of `.github/workflows/ci.yml`.

## References

- Material for MkDocs: <https://squidfunk.github.io/mkdocs-material/>
- `mkdocs-static-i18n`: <https://github.com/ultrabug/mkdocs-static-i18n>
- [Plan, principle P1 and section 3](../roadmap/v2-plan.md)
- [ADR-006: Reproducibility](0006-reproducibility.md)
