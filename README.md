# Kakoune Native Picker

Find and filter project files and open buffers with Nucleo fuzzy matching
and regular expressions.

## Install

### Nix

Add the package to Home Manager's `programs.kakoune.plugins` list. The
package includes the matcher and its runtime dependencies; Home Manager's
Kakoune wrapper loads the plugin automatically.

```nix
programs.kakoune = {
  enable = true;
  plugins = [ (pkgs.callPackage ./kakoune-native-picker { }) ];
};
```

### Manually

On Linux, install Kakoune, ripgrep, Python 3.9 or newer with the `wcwidth`
package, GNU Make, and Rust with Cargo. The locked matcher dependencies
require Rust 1.85 or newer. Git enables worktree-root detection. The
integration tests run against Kakoune 2026.05.21.

From the source directory, run:

```sh
make install PREFIX="$HOME/.local"
```

Add this line to your `kakrc` and start a new session:

```kak
source %sh{
  plugin="$HOME/.local/share/kak/autoload/plugins/native-picker"
  printf '%s/native-picker.kak\n' "$plugin"
}
```

Alternatively, symlink the **installed plugin directory** into an existing
Kakoune autoload directory. The script locates its private helpers alongside
it. See the [Kakoune installation guide][kak-install] for how a
personal autoload directory affects the standard library.

## Pick files

Run `:native-picker-files` and type part of a filename. By default, the
picker searches from the root of the Git worktree containing Kakoune's
current directory. Outside a worktree, it uses the current directory. Pass a
directory explicitly to narrow the search, for example `:native-picker-files
src`. Hidden files are included, ripgrep ignore rules apply, and Git metadata
is excluded.

| Action | In the filter prompt | In the results buffer |
| --- | --- | --- |
| Move | Ctrl-n / Ctrl-p or arrow keys | Kakoune motions and selections |
| Open | Enter | Enter opens selected files, main selection last |
| Switch mode | Escape freezes results | `i` resumes filtering |
| Preview | | `p` toggles preview; `P` moves it |
| Cancel | Escape twice | Escape restores the original buffer and selections |

Resuming with `i` keeps your selection. The preview follows the main selection.

While the filter prompt is open, the active filename is highlighted
separately from matching letters and selections. The prompt opens with `#`
and the cursor after it, so you can type as usual for fuzzy matching. A bare
query with no separator is also fuzzy.

To narrow the search, put a [Rust regex][rust-regex]
before the first unescaped `#`. For example, `^src/.*\.rs$#parser` filters to
Rust files under `src/`, then fuzzy-ranks them for `parser`. An empty fuzzy
suffix keeps all regex matches. Use `\#` for a literal pound inside the
regex; any further pound signs after the separator are fuzzy text. Slashes
need no escaping and have no delimiter meaning, so both `#src/parser` and
a bare `/home/path` are fuzzy searches. An invalid regex shows an error
and no results until fixed.

For example, filter to two matching files, press Escape, use `%` to select
both rows, press `p` to read the preview, then press Enter to open both files.

Both pickers start with previews off. To show them on startup, add this to
your `kakrc` after loading the plugin:

```kak
set-option global native_picker_preview_on_start true
```

The picker uses the option from the buffer or window you open it from.
Pressing `p` only toggles the current picker; it does not change the default.
Because `make try` skips your normal `kakrc`, dismiss the initial picker with
Escape twice, run the command above in that session, then reopen a picker
to try the setting.

Set `native_picker_limit` to change how many matches appear (default 1000).
Set `native_picker_preview_side` to `left` or `right`, and set
`native_picker_preview_width` to a percentage between 10 and 70. The scratch
buffer renders the preview in a separate column with a themed divider. Its
text stays outside your selections. In frozen results mode, press Shift-p
(`P`) with a preview open to move it to the bottom half of the window.
Press it again to return to the configured side. The placement is only for
this picker. The bottom
preview has a horizontal divider; neither it nor the preview text counts as
results.

Filenames must be valid UTF-8. If an included path contains invalid bytes,
the picker rejects the entire listing and displays the offending path with
escaped bytes. Press Escape twice to return, correct the filename or adjust
the project's ignore rules, and reopen the picker.

## Pick buffers

Run `:native-picker-buffers` to search the buffers already open in this
Kakoune session, including scratch buffers. The current buffer starts
first, and the picker's own result buffers are omitted. Use the same fuzzy
or regex filters, navigation, and selections as in the file picker. After
Escape freezes the list, `p` previews live buffer contents, including
unsaved edits. Enter switches to the main selected buffer; it never opens a
file from disk or closes any buffers.

To try it in the isolated `make try` session, press Escape twice to dismiss
the initial file picker, open a few files or scratch buffers, then run
`:native-picker-buffers`.

## Define a picker and its actions

`:native-picker-files [directory]` and `:native-picker-buffers` load the
bundled [file](libexec/providers/files.json) and [buffer](libexec/providers/buffers.json)
JSON definitions. They use the same format as custom pickers and need no
user configuration. To customize one, copy a definition to a location you
trust outside the projects you browse and pass its absolute path explicitly.
No project configuration is discovered automatically.

```json
{
  "source": "files",
  "matching": "path",
  "preview": "file",
  "preview_on_start": "inherit",
  "label": "Workspace",
  "item": "File",
  "actions": {
    "visit": "open-file",
    "report": { "command": "native-picker-user-report" }
  },
  "default": "visit"
}
```

- `source` is `files` or `buffers`. Only the file source accepts an optional
  directory. `matching` is `path` for Nucleo's path-aware scoring or `text`
  for ordinary scoring.
- `preview` is `file` or `buffer` to match the source, or `none` to
  disable it. The optional `preview_on_start` is `true`, `false`, or
  `"inherit"` (the default, using the invoking buffer's Kakoune option).
- `label` names the prompt; `item` names the targets in errors.
- `actions` is a map of names to `"open-file"` for files,
  `"switch-buffer"` for buffers, or a user command as in the example.
  `default` is a key in that map. Enter runs only that action.

For this example, define a harmless Kakoune command that displays its arguments:

```kak
define-command -params 1.. native-picker-user-report %{
  echo -- %arg{@}
}
```

Run `:native-picker /absolute/path/workspace-picker.json [directory]`.
After freezing the results with Escape, run `:native-picker-action report`
on your selection, or use that command in a mapping. It does not install
any new default keys. Each selected target is passed as its own exact
argument, with the main selection last. The custom command runs in the
original buffer and closes the picker on success. Preview-only rows are
never targets. Custom commands must use the reserved `native-picker-user-`
prefix, take positional arguments, and treat them as data, not shell or
Kakoune code.

## Use the results in your own commands

The picker buffer exposes `native_picker_results` as a Kakoune string list.
It contains the exact targets in display order, up to the picker limit:
absolute paths in the file picker, exact Kakoune buffer names in the buffer
picker. It is independent of your selections.
It is empty before the first results arrive, for an invalid regex, and
when there are no matches. Escape freezes the displayed list so you can
use it from normal mode. Other picker buffers have separate lists.

Pass `%opt{native_picker_results}` **unquoted** to a command to keep each value
as its own argument, even if it contains whitespace or a newline. A Kakoune
command can forward `%arg{@}` unquoted; a shell expansion can read `"$@"`.
Do not join the values into a shell command.

For example, define this read-only command, filter the **file** list, press
Escape once, and run the command below. It shows the proposed old and new
names without renaming anything.

```kak
:preview-uppercase-extensions %opt{native_picker_results}
```

```kak
define-command -params 0.. preview-uppercase-extensions %{
  evaluate-commands %sh{
    python3 - "$@" <<'PYTHON'
import os
import sys

changes = []
for path in sys.argv[1:]:
    stem, extension = os.path.splitext(path)
    target = stem + extension.upper()
    if target != path:
        changes.append(repr(path) + " -> " + repr(target))

report = "\n".join(changes) or "No extensions would change."
print("info -title 'Dry run' -- '" + report.replace("'", "''") + "'")
PYTHON
  }
}
```

## Alternatives

- [fzf.kak](https://github.com/andreyorst/fzf.kak): integrates fzf with Kakoune,
  including file, buffer, and grep commands. It runs the chooser in a tmux pane
  or a terminal window.
- [Peneira](https://github.com/gustavo-hms/peneira): runs in the focused
  Kakoune client and offers built-in and custom filters through Lua/Luar.

## Development

For a standalone visual check, run `make try` with the manual-install
dependencies on your PATH. It opens a fresh Kakoune with only this plugin,
uses a temporary install and session directory, and cleans them up when
you quit. Use `PROJECT_DIR=/path/to/project make try` to test another project.

Run `make test` with the dependencies above. It tests the Rust matcher,
installs the plugin in a temporary prefix, then opens fresh Kakoune sessions
for the file, buffer, and preview suites. It uses synthetic projects and a
private runtime directory.

The plugin and matcher wrapper are [MIT licensed](LICENSE).
Dependency licenses and the source for the linked Nucleo matcher are listed
in [THIRD-PARTY.md](THIRD-PARTY.md).

[kak-install]: https://github.com/mawww/kakoune/wiki/Installing-Plugins
[rust-regex]: https://docs.rs/regex/latest/regex/#syntax
