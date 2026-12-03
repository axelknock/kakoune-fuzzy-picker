# Kakoune Fuzzy Picker

Use [fuzzy matching][nucleo] to pick and act on files, buffers, and custom sources.

## Install

### Nix

Home Manager loads the plugin from `programs.kakoune.plugins`:

```nix
programs.kakoune = {
  enable = true;
  plugins = [ (pkgs.callPackage ./kakoune-native-picker { }) ];
};
```

### Manually

- Linux; Kakoune (tested with 2026.05.21).
- ripgrep, GNU Make, Python 3.9+ with `wcwidth`, and Rust 1.85+ with Cargo.
- Git is optional; it finds the project root.

```sh
make install PREFIX="$HOME/.local"
```

Load the installed plugin from your `kakrc`:

```kak
source %sh{
  printf '%s/.local/share/kak/autoload/plugins/native-picker/native-picker.kak\n' "$HOME"
}
```

Or symlink the installed plugin **directory** into an existing
[autoload directory][kak-install] so its helpers stay beside it.

## Usage

### Default keys

| Action | Filter prompt | Results buffer |
| --- | --- | --- |
| Move | Ctrl-n / Ctrl-p or arrows | Kakoune motions and selections |
| Open | Enter | Enter acts on selected rows using the default action, main selection last |
| Switch mode | Escape freezes results | `i` resumes without losing selection |
| Preview | | `p` toggles; `P` moves between the side and bottom |
| Cancel | Escape twice | Escape restores the original buffer and selections |

### Pick files

- `:native-picker-files` lists files from the Git root, or the current directory
  outside a worktree. Pass a directory to narrow it: `:native-picker-files src`.
- Includes hidden files, respects ripgrep ignore rules, and skips Git metadata.
- Filenames must be UTF-8.

### Pick buffers

- `:native-picker-buffers` lists open buffers, current buffer first, picker
  buffers excepted.
- Previews show unsaved edits. Enter switches buffers; it doesn't read files
  from disk or close buffers.

### Filter

Everything before the first unescaped `#` is interpreted as a regular expression.
Everything after is filtered using the fuzzy filter algorithm.

| Query | Matches |
| --- | --- |
| `parser` or `#parser` | Fuzzy only |
| `^src/.*\.rs$#parser` | [Regex][rust-regex] first, then fuzzy |
| `\.txt$#` | Regex only |

The prompt starts with `#` and the cursor after it. The first unescaped
`#` separates the stages. Use `\#` inside the regex; slashes need no escaping.

### Configure

Set these after loading the plugin:

| Kakoune option | Default | Values |
| --- | --- | --- |
| `native_picker_limit` | `1000` | Maximum displayed results |
| `native_picker_preview_on_start` | `false` | Set to `true` to open with preview |
| `native_picker_preview_side` | `right` | `left` or `right` |
| `native_picker_preview_width` | `45` | Side width, 10–70 percent |

For example: `set-option global native_picker_preview_on_start true`.
Preview follows the main selection. The preview and dividers aren't results.
`p` and `P` change only the current picker.

## Define a picker and its actions

Copy the bundled [file](libexec/providers/files.json) or
[buffer](libexec/providers/buffers.json) definition, then run
`:native-picker /absolute/path/provider.json`.

Only load definitions you trust: they can run Kakoune commands. The picker
doesn't discover definitions in the project you're browsing.

### Provider fields

| Key | Purpose |
| --- | --- |
| `source` | `files`, `buffers`, or a [command source](#add-a-source) |
| `matching` | `path` for path-aware scoring; otherwise `text` |
| `display`, `match_on` | Optional field references, e.g. `"{name}"`, `"{relative_path}"` |
| `preview` | `file`, `buffer`, or `none` |
| `preview_on_start` | `true`, `false`, or `"inherit"` (default) |
| `label`, `item` | Prompt label and the item name used in errors |
| `actions`, `default` | Named commands and the action Enter runs |

- File fields: `path`, `parent`, `name`, `relative_path`.
- Buffer fields: `name`, `filetype`.
- When the display and search text differ, the picker omits inline match highlights.

### Actions

An action with `args` runs once per result your selections touch, main
selection last. Each field reference is a whole argument, not code.
`"{selection}"` refers to the source's default target.

Enter runs the default. Run others with `:native-picker-action NAME`.

### Example: Back up selected files

Add this to the file provider's `actions`:

```json
"backup": { "command": "source", "args": ["/absolute/path/backup.kak", "{path}"] }
```

Create `backup.kak`:

```kak
evaluate-commands %sh{
  file=$1
  cp -- "$file" "$file.bak" ||
    printf '%s\n' "fail 'Copy failed; see *debug*'"
}
```

Filter, press Escape, select the files, and run `:native-picker-action backup`.
This copies each selected file to a sibling ending in `.bak`, overwriting any
previous backup with that name.

### Add a source

A source supplies records; the provider chooses what to show, match, and run.
See the [Git commits example](examples/commits/provider.json).

1. Copy the example and point its command at
   [`commits.py`](examples/commits/commits.py) with an absolute path.
2. Run `:native-picker /absolute/path/provider.json [directory]`.
3. Filter by commit subject or short hash. Enter shows the selected message.

The command runs in the current or supplied directory, without an implicit shell.

- Output: one JSON object per line (default), or an array with `"format": "json"`.
- Each row needs a unique string `id` and a string for every declared field.
- `target` names the field used for `{selection}` and `native_picker_results`.
- Use `"preview": "none"` for command sources.

If your tool already emits matching JSON, use it directly. To reshape
it, use a script or an explicit `sh -c` pipeline with something like
[`jq`](https://jqlang.org/). Neither needs a new picker module.

## Use all displayed results

Each picker instance has its own `native_picker_results` list. It includes
all displayed targets in order, not just the selected rows.

- Escape freezes the list.
- Pass `%opt{native_picker_results}` unquoted to keep one argument per target.
- A Kakoune command can forward unquoted `%arg{@}`; its shell block receives
  those values as `"$@"`.

## Alternatives

- [fzf.kak](https://github.com/andreyorst/fzf.kak) runs fzf in tmux or a terminal.
- [Peneira](https://github.com/gustavo-hms/peneira) runs in Kakoune with Lua filters.

## Development

- `make try` opens a standalone Kakoune without your `kakrc`.
- `PROJECT_DIR=/path/to/project make try` tries it in another project.
- `make test` tests the matcher and the installed plugin in private sessions.

[MIT license](LICENSE) · [Dependency licenses](THIRD-PARTY.md)

[kak-install]: https://github.com/mawww/kakoune/wiki/Installing-Plugins
[rust-regex]: https://docs.rs/regex/latest/regex/#syntax
[nucleo]: https://github.com/helix-editor/nucleo
