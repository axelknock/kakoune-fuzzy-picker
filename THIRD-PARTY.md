# Third-party notices

| Component | Upstream license | Included notice |
| --- | --- | --- |
| nucleo-matcher 0.3.1 | MPL-2.0 | [MPL-2.0][nucleo-mpl] |
| Other crates listed below | MIT or Apache-2.0 | MIT notices in `licenses/` |
| aho-corasick | Unlicense or MIT | [MIT](licenses/aho-corasick.txt) |
| regex, regex-automata | MIT or Apache-2.0 | MIT notices in `licenses/` |
| regex-syntax 0.8.12 | MIT or Apache-2.0; Unicode | [MIT][rs], [Data][rd] |
| unicode-ident | MIT or Apache-2.0, plus Unicode-3.0 | [MIT][ui], [Data][ud] |
| memchr | Unlicense or MIT | [MIT](licenses/memchr.txt) |
| zmij | MIT | [MIT](licenses/zmij.txt) |

Other MIT-or-Apache-2.0 crates: `itoa`, `proc-macro2`, `quote`, `serde`,
`serde_core`, `serde_derive`, `serde_json`, `syn`, and `unicode-segmentation`.

The helper links the unmodified `nucleo-matcher` crate by Pascal Kuthe
and contributors. The [0.3.1 source archive][nucleo-source] is available
under the MPL-2.0. [Upstream project](https://github.com/helix-editor/nucleo).

Kakoune, Python, ripgrep, Git, and the Python wcwidth package are external
runtime tools. The `wcwidth` implementation by Jeff Quast includes a notice
for Markus Kuhn's original implementation. [Upstream wcwidth
license](https://github.com/jquast/wcwidth/blob/master/LICENSE).

[nucleo-mpl]: licenses/nucleo-matcher.txt
[nucleo-source]: https://static.crates.io/crates/nucleo-matcher/nucleo-matcher-0.3.1.crate
[rs]: licenses/regex-syntax.txt
[rd]: licenses/regex-syntax-unicode.txt
[ui]: licenses/unicode-ident.txt
[ud]: licenses/Unicode-3.0.txt
