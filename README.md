# Kakoune Native Picker

Find project files in a Kakoune scratch buffer, filter them with Nucleo, and open several files with native selections. Each client gets its own picker. The launch command has no default key binding.

## Install

On Linux, install Kakoune, ripgrep, Python 3.9 or newer with the `wcwidth` package, GNU Make, and a Rust toolchain with Cargo. Git enables worktree-root detection. The integration tests run against Kakoune 2026.05.21.

From the source directory, run:

```sh
make install PREFIX="$HOME/.local"
```

Add this line to your `kakrc` and start a new session:

```kak
source %sh{printf '%s/.local/share/kak/autoload/plugins/native-picker/native-picker.kak' "$HOME"}
```

Alternatively, symlink the **installed plugin directory** into an existing Kakoune autoload directory. The script locates its private helpers alongside it. See the [Kakoune installation guide](https://github.com/mawww/kakoune/wiki/Installing-Plugins) for how a personal autoload directory affects the standard library.

### Nix

The package includes the matcher and wraps the controller with its runtime dependencies. In Home Manager, point `callPackage` at your checkout:

```nix
programs.kakoune = {
  enable = true;
  plugins = [ (pkgs.callPackage ./kakoune-native-picker { }) ];
};
```

To build the package from the checkout with a local Nixpkgs:

```sh
nix-build -E 'with import <nixpkgs> {}; callPackage ./. {}'
```

## Pick files

Run `:native-picker-files` and type part of a filename. By default, the picker searches from the root of the Git worktree containing Kakoune's current directory. Outside a worktree, it uses the current directory. Pass a directory explicitly to narrow the search, for example `:native-picker-files src`. Hidden files are included, ripgrep ignore rules apply, and Git metadata is excluded.

| Action | In the filter prompt | In the results buffer |
| --- | --- | --- |
| Move | Ctrl-n / Ctrl-p or arrow keys | Kakoune motions and selections |
| Open | Enter | Enter opens all selected files, with the main selection shown last |
| Switch mode | Escape freezes the result list | `i` resumes filtering with the previous query |
| Preview | | `p` toggles a preview of the main selection, including unsaved changes in an open file |
| Cancel | Escape, then Escape | Escape returns to the original buffer and selections |

For example, filter to two matching files, press Escape, use `%` to select both rows, press `p` to read the preview, then press Enter to open both files.

Set `native_picker_limit` to change how many matches appear (default 1000). Set `native_picker_preview_side` to `left` or `right`, and `native_picker_preview_width` to a percentage between 10 and 70. The scratch buffer renders the preview in a separate column so its text stays outside your selections.

Filenames must be valid UTF-8. If an included path contains invalid bytes, the picker rejects the entire listing and displays the offending path with escaped bytes. Press Escape twice to return, correct the filename or adjust the project's ignore rules, and reopen the picker.

## Alternatives

[fzf.kak](https://github.com/andreyorst/fzf.kak) integrates fzf with Kakoune, including file, buffer, and grep commands. It runs the chooser in a tmux pane or a terminal window. [Peneira](https://github.com/gustavo-hms/peneira) runs in the focused Kakoune client and offers built-in and custom filters through Lua/Luar. Choose this plugin when you want to freeze fuzzy file results, select ranges with Kakoune keys, and preview the main selection inside the results buffer.

## Development

Run `make test` with the dependencies above. It tests the Rust matcher, installs the plugin in a temporary prefix, then opens fresh Kakoune sessions for the file-selection and preview suites. It uses synthetic projects and a private runtime directory.

The original plugin and matcher wrapper are [MIT licensed](LICENSE). Dependency licenses and the source for the linked Nucleo matcher are listed in [THIRD-PARTY.md](THIRD-PARTY.md).
