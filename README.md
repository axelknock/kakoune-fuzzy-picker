# Kakoune Fuzzy Picker

Use [fuzzy matching][nucleo] to pick and act on files, buffers, and custom sources.

## Install

### Nix

Home Manager loads the plugin from `programs.kakoune.plugins`:

```nix
programs.kakoune = {
  enable = true;
  plugins = [ (pkgs.callPackage ./kakoune-fuzzy-picker { }) ];
};
```

Manage each provider separately to leave room for hand-written files alongside it:

```nix
xdg = {
  enable = true;
  configFile."kfp/providers/commits.json".source = ./commits.json;
};
```

For a provider that runs a helper, put its executable on `PATH` or put an
absolute Nix store path in the provider's command array. Home Manager doesn't
need to manage the entire `kfp` directory.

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
  printf '%s/.local/share/kak/autoload/plugins/kakoune-fuzzy-picker/native-picker.kak\n' "$HOME"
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
[buffer](libexec/providers/buffers.json) definition to
`$XDG_CONFIG_HOME/kfp/providers/NAME.json` (usually
`~/.config/kfp/providers/NAME.json`). Run `:native-picker NAME [directory]`.

For a name, the picker checks your config first, then `$XDG_CONFIG_DIRS` in
order, then the bundled `files` and `buffers` definitions. This also applies
to `:native-picker-files` and `:native-picker-buffers`. An invalid override
reports an error rather than falling back.

Use `:native-picker /absolute/path/provider.json` to open a particular
definition directly. Only load definitions you trust: they can run commands.
The browsing directory is never searched for definitions.

### Provider fields

| Key | Purpose |
| --- | --- |
| `source` | `files`, `buffers`, or a [command source](#add-a-source) |
| `matching` | `path` for path-aware scoring; otherwise `text` |
| `display`, `match_on` | Optional field references, e.g. `"{name}"`, `"{relative_path}"` |
| `preview` | A field, a template, or `none` |
| `computed` | Named values calculated only when needed |
| `preview_on_start` | `true`, `false`, or `"inherit"` (default) |
| `label`, `item` | Prompt label and the item name used in errors |
| `actions`, `default` | Named commands and the action Enter runs |

- File fields: `path`, `parent`, `name`, `relative_path`.
- Buffer fields: `name`, `filetype`.
- When the display and search text differ, the picker omits inline match highlights.

### Actions

A `kakoune` action runs once per result your selections touch, main
selection last. The array starts with a Kakoune command name. Each field
reference takes one argument, not code.
`"{selection}"` refers to the source's default target.

Enter runs the default. Run others with `:native-picker-action NAME`.

### Example: Back up selected files

Add this to the file provider's `actions`:

```json
"backup": { "kakoune": ["source", "/absolute/path/backup.kak", "{path}"] }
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

### Preview a result

Use `"preview": "{message}"` to show a field already in the row, or compose
a preview with a lazy value:

```json
"computed": {
  "diff": { "argv": ["git", "show", "--format=", "--no-color",
                    "--diff-merges=first-parent", "{commit}", "--"] }
},
"preview": {
  "title": "{label}",
  "template": "{message}\n\n{diff}",
  "debounce_ms": 200
}
```

- Press Escape, then `p`. The message is immediate; the diff runs after a pause.
- Only the highlighted row's command runs. Moving on cancels it; resizing
  doesn't run it again. The debounce defaults to 200 ms (0–5000).
- A producer uses row fields as whole arguments. It can't call an action or
  another producer. Only load commands you trust to run on selection.
- Explicit actions can also use computed values as arguments.
- Files and buffers use the same format with built-in excerpt producers.
  They preview unsaved edits when a live buffer exists.

### Add a source

A source supplies records; the provider chooses what to show, match, and run.
See the [Git commits example](examples/commits/provider.json).

1. Copy the example and point its command at
   [`commits.py`](examples/commits/commits.py) with an absolute path.
2. Run `:native-picker /absolute/path/provider.json [directory]`.
3. Filter by subject or short hash. Escape then `p` previews the message and diff.
   Enter shows the full message.

The command runs in the current or supplied directory, without an implicit shell.

- Output: one JSON object per line (default), or an array with `"format": "json"`.
- Each row needs a unique string `id` and a string for every declared field.
- `target` names the field used for `{selection}` and `native_picker_results`.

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
