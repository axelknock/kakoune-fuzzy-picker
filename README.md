# Kakoune Fuzzy Picker

![Terminal screencast: filter files with fuzzy text and regex, move the preview, and pass selected files to the buffer picker](docs/demo.gif)

Use [fuzzy matching][nucleo] to pick and act on files, buffers, and custom sources.

## Install

### Home Manager

Add the picker to your flake inputs:

```nix
inputs.kakoune-fuzzy-picker = {
  url = "github:axelknock/kakoune-fuzzy-picker";
  inputs.nixpkgs.follows = "nixpkgs";
};
```

Pass `inputs` to your Home Manager modules via `extraSpecialArgs`
(`home-manager.extraSpecialArgs` in NixOS or nix-darwin).

In your Home Manager module:

```nix
{ inputs, pkgs, ... }:
{
  programs.kakoune = {
    enable = true;
    plugins = [
      inputs.kakoune-fuzzy-picker.packages.${pkgs.stdenv.hostPlatform.system}.default
    ];
  };
}
```

### Manually

- Linux; Kakoune 2026.04.12 or newer (tested with 2026.05.21).
- ripgrep, GNU Make, Python 3.9+ with `wcwidth`, and Rust 1.85+ with Cargo.
- Git (optional) to find project roots.

```sh
make install PREFIX="$HOME/.local"
```

Load the installed plugin from your `kakrc`:

```kak
source %sh{
  printf '%s/.local/share/kak/autoload/plugins/kakoune-fuzzy-picker/fuzzy-picker.kak\n' "$HOME"
}
```

Or symlink the installed plugin **directory** into an existing
[autoload directory][kak-install] so its helpers stay beside it.

## Usage

### Modes

- **Insert mode** filters the results. Move through matches, accept the
  current result, or switch to selection mode.
- **Selection mode** freezes the results so you can use Kakoune motions and
  selections. Accept runs the default action on the selected results. You can
  also run a named action, toggle or move the preview, or resume filtering
  without losing your selection.
- Cancel from selection mode to return to the original buffer and selections.

### Pick files (builtin)

- `:fuzzy-picker files` lists files from the Git root, or the current directory
  outside a worktree. Pass a directory to narrow it: `:fuzzy-picker files src`.
- Includes hidden files, respects ripgrep ignore rules, and skips Git metadata.
- Filenames must be UTF-8.

### Pick buffers (builtin)

- `:fuzzy-picker buffers` lists open buffers, current buffer first, picker
  buffers excepted.
- Previews show unsaved edits. The default action switches buffers without
  reading files from disk or closing buffers.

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

## Configuration

Set these after loading the plugin:

| Kakoune option | Default | Values |
| --- | --- | --- |
| `fuzzy_picker_limit` | `1000` | Maximum displayed results |
| `fuzzy_picker_preview_on_start` | `false` | Set to `true` to open with preview |
| `fuzzy_picker_preview_side` | `right` | `left` or `right` |
| `fuzzy_picker_preview_width` | `45` | Side width, 10–70 percent |
| `fuzzy_picker_preview_height` | `50` | Bottom height, 10–70 percent |

If more matches are available, the status line shows how many fit and
suggests narrowing with a regex before `#`. The limit applies after ranking.

For example: `set-option global fuzzy_picker_preview_on_start true`.
The bottom height includes the divider and reserves at least two rows.
Preview follows the main selection. The preview and dividers aren't results.
Toggling or moving the preview affects only the current picker.

## Define a picker and its actions

Copy the bundled [file](libexec/providers/files.json) or
[buffer](libexec/providers/buffers.json) definition to
`$XDG_CONFIG_HOME/kfp/providers/NAME.json` (usually
`~/.config/kfp/providers/NAME.json`). Run `:fuzzy-picker NAME [directory]`. Press Tab after `:fuzzy-picker ` to complete provider names.

For a given name, the picker checks in order:

1. Your config
2. `$XDG_CONFIG_DIRS`
3. Bundled definitions

An invalid override reports an error rather than falling back.

Use `:fuzzy-picker /absolute/path/provider.json` to open a particular
definition directly.

**WARNING**: Providers can run arbitrary commands. Never load an untrusted
provider.

### Provider fields

| Key | Purpose |
| --- | --- |
| `source` | `files`, `buffers`, or a [command source](#add-a-source) |
| `accepts` | Optional input type for a [picker handoff](#pick-from-selected-results) |
| `matching` | `path` for path-aware scoring; otherwise `text` |
| `display`, `match_on` | Optional field references, e.g. `"{name}"`, `"{relative_path}"` |
| `preview` | A field, a template, or `none` |
| `computed` | Named values calculated only when needed |
| `preview_on_start` | `true`, `false`, or `"inherit"` (default) |
| `label`, `item` | Prompt label and the item name used in errors |
| `actions`, `default` | Named commands and the action Accept runs |

- File fields: `path`, `parent`, `name`, `relative_path`.
- Buffer fields: `name`, `filetype`, `path` (empty for scratch buffers).
- When the display and search text differ, the picker omits inline match highlights.

### Actions

A `kakoune` action runs once per result your selections touch, main
selection last. The array starts with a Kakoune command name.
`"{selection}"` refers to the source's default target.

Accept runs the default action. In selection mode, run any action by name
with `:fuzzy-picker-action NAME`.

### Pick from selected results

From a normal buffer, `:fuzzy-picker files` searches the project.
From another picker, press Escape, select the rows, and run the same
command. It searches only the distinct paths from those rows.
Escape returns you to the previous query and selections.

- The destination declares `"accepts": "file-path"`. Files and Buffers both do.
- The source declares types on its fields, not which pickers can use them.
  A command source can use `"fields": {"path": "file-path", "text": "text"}`.
  The values in each JSON row are still strings.
- The source must have exactly one field of the accepted type. Missing or
  ambiguous fields report an error rather than starting an unscoped search.
- Every selected row must have a nonempty value for that field. For
  example, a scratch buffer cannot be handed to Files.

Buffers → Files uses each selected buffer’s backing path, not its name.
Files → Buffers shows already-open buffers for those paths, without opening
new ones.

A command provider can accept any named type. It receives the distinct
values as a UTF-8 JSON array on stdin and must honor that scope.
Unscoped starts still receive EOF. The picker resolves `file-path` values
against the source directory before removing duplicates.

### Rebind selection-mode keys

In your `kakrc`, wrap the picker command and add buffer-local mappings
after it opens. Kakoune calls selection mode `normal` for mappings. For
example, this replaces the file picker's selection-mode accept key:

```kak
define-command pick-project-files %{
  fuzzy-picker files
  unmap buffer normal <ret>
  map buffer normal <c-o> ':fuzzy-picker-action open<ret>'
}
```

Use the same pattern to bind other named actions. The provider's `default`
chooses the action, not the key. Acceptance in insert mode is unchanged.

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

Filter, switch to selection mode, select the files, and run
`:fuzzy-picker-action backup`.
This copies each selected file to a sibling ending in `.bak`, overwriting any
previous backup with that name.

![Backup screencast: fuzzy-find drafts, select two files, and verify their .bak copies](docs/backup-demo.gif)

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

- Toggle the preview in selection mode. The message appears immediately;
  the diff runs after a pause.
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
2. Run `:fuzzy-picker /absolute/path/provider.json [directory]`.
3. Filter by subject or short hash. In selection mode, toggle the preview to
   see the message and diff. Accept to show the full message.

The command runs in the current or supplied directory, without an implicit shell.

- Output: one JSON object per line (default), or an array with `"format": "json"`.
- Each row needs a unique string `id` and a string for every declared field.
- `target` names the field used for `{selection}` and `fuzzy_picker_results`.

If your tool already emits matching JSON, use it directly. To reshape
it, use a script or an explicit `sh -c` pipeline with something like
[`jq`](https://jqlang.org/). Neither needs a new picker module.

### Refresh a source while typing

Add a whole `"{query}"` argument to a trusted command source and, optionally,
set its `debounce_ms` (default 200). For example, inside `source`:

```json
{
  "command": ["/path/to/produce-records", "{query}"],
  "fields": ["label", "target"],
  "target": "target",
  "debounce_ms": 150
}
```

- The command receives the regex before the first unescaped `#`. It is
  responsible for applying the pattern. No shell expansion is performed.
- With fuzzy text only, the command receives an empty argument. The producer
  chooses what to return for that case. With both parts empty, nothing runs.
- With `"fuzzy_prefilter": true` and no explicit regex, the command instead
  receives a loose regex derived from the longest positive fuzzy term.
  For example, `#dck` sends `d.*c.*k`. Nucleo still ranks the result using the
  original fuzzy query.
- Changes only to the fuzzy text don't restart the command unless that
  changes its generated prefilter. A newer source request cancels the old one.
- When results arrive, the picker keeps the highlighted ID if it still exists.
  If preview is on, it follows that row with its own debounce.

## Use all displayed results

Each picker instance has its own `fuzzy_picker_results` list. It includes
all displayed targets in order, not just the selected rows.

- Switch to selection mode to freeze the list.
- Pass `%opt{fuzzy_picker_results}` unquoted to keep one argument per target.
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
