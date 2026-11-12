# Local browser dependencies

Pinned upstream browser distributions, served by THELAB. No CDN or external network
request is needed to display messages, including mathematical fonts. Package versions, upstream
tarball URLs and verified SHA-512 archive integrity values are in `manifest.json`.
Additional asset provenance is recorded in each asset directory’s `SOURCE.json`.
Each package's license is included in its directory.

- Marked parses GFM Markdown, including tables: https://marked.js.org/
- DOMPurify sanitizes the parsed HTML: https://github.com/cure53/DOMPurify
- KaTeX renders TeX with `trust: false` and bounded expansion:
  https://katex.org/docs/options
- Ace 1.44.0 provides the local source editor, syntax modes and search:
  https://ace.c9.io/ . Its verified npm archive integrity and selected files are recorded
  in `ace/SOURCE.json`; its license is included. Modes load from this server. Workers
  are disabled: opening a workspace file does not execute it.

`../markdown.js` allows only document formatting elements from message HTML, strips raw
styles and executable content, then renders trusted KaTeX output. Code blocks and inline
code retain their literal contents. Tables scroll within their message on narrow screens.

To update, download an explicit package release from its upstream registry, verify its
archive integrity, replace the browser distribution and bundled fonts/license, update
the manifest, and run `tests/acceptance/check_forum_browser.py` and the collaboration UI check.
For Ace updates also run `tests/acceptance/check_file_editor_browser.py`.

- Courier Prime Regular/Bold supplies the Carbon interface typography. The unmodified
  TTF files are served locally, with no Google Fonts request. The pinned Google Fonts
  commit, download URLs and SHA-256 checksums are in `courier-prime/SOURCE.json`;
  its SIL Open Font License is in `courier-prime/OFL.txt`.

The `../logo.svg` and `../logo-inverse.svg` wordmarks use Courier Prime Regular
converted to vector paths, so they render consistently without loading a font.

The direction mark combines the original dark square and pale green arrow, drawn
as SVG geometry alongside the Courier Prime wordmark.
