# Third-party notices

| Component | Upstream license | Included notice |
| --- | --- | --- |
| nucleo-matcher 0.3.1 | Mozilla Public License 2.0 | [MPL-2.0](licenses/nucleo-matcher.txt) |
| itoa, proc-macro2, quote, serde, serde_core, serde_derive, serde_json, syn, unicode-segmentation | MIT or Apache-2.0 | MIT notice for each crate in `licenses/` |
| aho-corasick | Unlicense or MIT | [MIT](licenses/aho-corasick.txt) |
| regex, regex-automata | MIT or Apache-2.0 | MIT notices in `licenses/` |
| regex-syntax 0.8.12 | MIT or Apache-2.0; Unicode terms for data | [MIT][regex-syntax-mit], [Unicode data][regex-syntax-unicode] |
| unicode-ident | (MIT or Apache-2.0) and Unicode-3.0 | [MIT](licenses/unicode-ident.txt) and [Unicode](licenses/Unicode-3.0.txt) |
| memchr | Unlicense or MIT | [MIT](licenses/memchr.txt) |
| zmij | MIT | [MIT](licenses/zmij.txt) |

The helper links the unmodified `nucleo-matcher` crate by Pascal Kuthe
and contributors. Its exact source is available as the [0.3.1 source
archive](https://static.crates.io/crates/nucleo-matcher/nucleo-matcher-0.3.1.crate),
under the MPL-2.0. [Upstream project](https://github.com/helix-editor/nucleo).

Kakoune, Python, ripgrep, Git, and the Python wcwidth package are external
runtime tools. The `wcwidth` implementation by Jeff Quast includes a notice
for Markus Kuhn's original implementation. [Upstream wcwidth
license](https://github.com/jquast/wcwidth/blob/master/LICENSE).

[regex-syntax-mit]: licenses/regex-syntax.txt
[regex-syntax-unicode]: licenses/regex-syntax-unicode.txt
