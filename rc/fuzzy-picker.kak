declare-option -hidden str fuzzy_picker_libexec %sh{ printf '%s/libexec' "$(dirname "$kak_source")" }
declare-option -docstring 'Show the preview when a file or buffer picker opens' bool fuzzy_picker_preview_on_start false
declare-option -docstring 'Preview side: right or left' str fuzzy_picker_preview_side right
declare-option -hidden range-specs fuzzy_picker_preview_right
declare-option -hidden int fuzzy_picker_gap_after 0
declare-option -hidden int fuzzy_picker_gap_size 0
declare-option -hidden line-specs fuzzy_picker_preview
declare-option -hidden int fuzzy_picker_rows 0
declare-option -docstring 'File paths or buffer names for displayed picker results in order' str-list fuzzy_picker_results
declare-option -docstring 'Preview column width as a percentage of the window (10–70)' int fuzzy_picker_preview_width 45
declare-option -docstring 'Bottom preview height as a percentage of the window (10–70)' int fuzzy_picker_preview_height 50
declare-option -hidden str-list fuzzy_picker_ancestors
declare-option -hidden str fuzzy_picker_socket
declare-option -hidden str fuzzy_picker_owner
declare-option -hidden str fuzzy_picker_query
declare-option -hidden str fuzzy_picker_revision
declare-option -hidden str fuzzy_picker_preview_command nop
declare-option -hidden str fuzzy_picker_target
declare-option -hidden str fuzzy_picker_title
declare-option -hidden str fuzzy_picker_status
declare-option -hidden int fuzzy_picker_epoch 0
declare-option -hidden bool fuzzy_picker_filtering false
declare-option -hidden range-specs fuzzy_picker_matches
declare-option -hidden range-specs fuzzy_picker_active_row
declare-option -docstring 'Maximum number of fuzzy picker results displayed' int fuzzy_picker_limit 1000
set-face global FuzzyPickerMatch +b@Information
set-face global FuzzyPickerActiveRow +r@Default

define-command -params 0..1 -docstring 'Pick files from a directory (default: Git root or current directory)' fuzzy-picker-files %{
  fuzzy-picker files %arg{@}
}
define-command -docstring 'Pick an already open Kakoune buffer' fuzzy-picker-buffers %{
  fuzzy-picker-start buffers
}
define-command -params 1..2 -docstring 'Start a named picker or a trusted absolute JSON definition' fuzzy-picker %{
  evaluate-commands %sh{
    if [ -n "$kak_opt_fuzzy_picker_socket" ]; then
      printf 'fuzzy-picker-event pick'
    else
      printf 'fuzzy-picker-start'
    fi
    for arg do
      # Preserve quotes and trailing newlines in arguments.
      escaped=$(printf '%s.' "$arg" | sed "s/'/''/g")
      printf " '%s'" "${escaped%.}"
    done
  }
}
define-command -hidden -params 1..3 fuzzy-picker-start %{
  evaluate-commands %sh{
    "$kak_opt_fuzzy_picker_libexec/picker" start "$1" "$2" "$kak_session" "$kak_client" "$kak_bufname" "$kak_selections_desc" "$kak_selection_desc" "$kak_opt_fuzzy_picker_limit" "$kak_opt_fuzzy_picker_preview_on_start" "$3" ||
      printf '%s\n' "fail 'Unable to start the picker. Check the installation and Python interpreter.'"
  }
}
define-command -hidden -params 1..3 fuzzy-picker-event %{
  evaluate-commands %sh{
    "$kak_opt_fuzzy_picker_libexec/picker" event "$kak_opt_fuzzy_picker_socket" "$kak_client" "$1" "$kak_opt_fuzzy_picker_epoch" "$kak_opt_fuzzy_picker_query" "$kak_opt_fuzzy_picker_revision" "$kak_selections_desc" "$kak_cursor_line" "$kak_window_range" "$kak_window_height" "$kak_window_width" "$kak_opt_fuzzy_picker_preview_width" "$kak_opt_fuzzy_picker_preview_height" "$kak_opt_fuzzy_picker_preview_side" "$kak_selection_desc" "$kak_opt_fuzzy_picker_gap_after" "$kak_opt_fuzzy_picker_gap_size" "$2" "$3"
  }
}
define-command -hidden -params 1 fuzzy-picker-query %{
  set-option buffer fuzzy_picker_query %arg{1}
  set-option -add buffer fuzzy_picker_epoch 1
  fuzzy-picker-event query
}
define-command -hidden fuzzy-picker-freeze %{
  set-option buffer fuzzy_picker_filtering false
  set-option buffer fuzzy_picker_active_row %val{timestamp}
  set-option -add buffer fuzzy_picker_epoch 1
  unmap buffer prompt <c-n>
  unmap buffer prompt <c-p>
  unmap buffer prompt <down>
  unmap buffer prompt <up>
  fuzzy-picker-event freeze
}
define-command -hidden -params 1 fuzzy-picker-step %{
  evaluate-commands -draft %{
    execute-keys %arg{1}
    set-option buffer fuzzy_picker_target %sh{
      row=$kak_cursor_line
      rows=$((kak_opt_fuzzy_picker_rows + kak_opt_fuzzy_picker_gap_size))
      [ "$rows" -gt 0 ] || rows=1
      [ "$row" -le "$rows" ] || row=$rows
      printf '%s.1,%s.1' "$row" "$row"
    }
  }
  select %opt{fuzzy_picker_target}
  fuzzy-picker-skip-preview %arg{1}
  fuzzy-picker-mark-active
  fuzzy-picker-refresh-preview
}
define-command -hidden fuzzy-picker-filter %{
  set-option buffer fuzzy_picker_filtering true
  fuzzy-picker-mark-active
  map buffer prompt <c-n> '<a-semicolon>:fuzzy-picker-step ,j<ret>'
  map buffer prompt <down> '<a-semicolon>:fuzzy-picker-step ,j<ret>'
  map buffer prompt <c-p> '<a-semicolon>:fuzzy-picker-step ,k<ret>'
  map buffer prompt <up> '<a-semicolon>:fuzzy-picker-step ,k<ret>'
  fuzzy-picker-query %opt{fuzzy_picker_query}
  prompt -init %opt{fuzzy_picker_query} \
    -on-change %{ fuzzy-picker-query %val{text} } \
    -on-abort %{ fuzzy-picker-freeze } \
    %opt{fuzzy_picker_title} %{
      fuzzy-picker-freeze
      fuzzy-picker-event accept
    }
}
define-command -hidden fuzzy-picker-mark-active %{
  evaluate-commands -draft -no-hooks %{
    evaluate-commands %sh{
      after=$kak_opt_fuzzy_picker_gap_after
      end=$((after + kak_opt_fuzzy_picker_gap_size))
      if [ "$kak_opt_fuzzy_picker_filtering" = true ] &&
         [ "$kak_cursor_line" -le "$((kak_opt_fuzzy_picker_rows + kak_opt_fuzzy_picker_gap_size))" ] &&
         { [ "$kak_cursor_line" -le "$after" ] || [ "$kak_cursor_line" -gt "$end" ]; }; then
        printf '%s\n' 'execute-keys ,x' 'set-option buffer fuzzy_picker_active_row %val{timestamp} "%val{selection_desc}|FuzzyPickerActiveRow"'
      else
        printf '%s\n' 'set-option buffer fuzzy_picker_active_row %val{timestamp}'
      fi
    }
  }
}
define-command -params 1 -docstring 'Run a named action on the selected results of a frozen picker' fuzzy-picker-action %{
  evaluate-commands %sh{
    if [ "$kak_opt_filetype" != fuzzy-picker ] || [ "$kak_opt_fuzzy_picker_filtering" = true ]; then
      printf '%s\n' "fail 'Picker actions require frozen picker results (press Escape once)'"
    fi
  }
  fuzzy-picker-event named-action %arg{1}
}
define-command -hidden fuzzy-picker-accept %{
  fuzzy-picker-event accept
}
define-command -hidden fuzzy-picker-cancel %{
  set-option buffer fuzzy_picker_filtering false
  set-option -add buffer fuzzy_picker_epoch 1
  fuzzy-picker-event cancel
}
define-command -hidden -params 1 fuzzy-picker-skip-preview %{
  evaluate-commands %sh{
    after=$kak_opt_fuzzy_picker_gap_after
    end=$((after + kak_opt_fuzzy_picker_gap_size))
    if [ "$kak_cursor_line" -gt "$after" ] && [ "$kak_cursor_line" -le "$end" ]; then
      if [ "$1" = j ] || [ "$1" = ,j ]; then
        row=$((kak_cursor_line + kak_opt_fuzzy_picker_gap_size))
        last=$((kak_opt_fuzzy_picker_rows + kak_opt_fuzzy_picker_gap_size))
        [ "$row" -le "$last" ] || row=$last
        [ "$row" -gt "$end" ] || row=$after
      elif [ "$after" -gt 0 ]; then
        row=$((kak_cursor_line - kak_opt_fuzzy_picker_gap_size))
        [ "$row" -gt 0 ] || row=1
      elif [ "$kak_opt_fuzzy_picker_rows" -gt 0 ]; then
        row=$((end + 1))
      else
        exit 0
      fi
      [ "$row" -gt 0 ] && printf 'select %s.1,%s.1\n' "$row" "$row"
    fi
  }
}
define-command -hidden fuzzy-picker-toggle-preview %{
  fuzzy-picker-event toggle-preview
}
define-command -hidden fuzzy-picker-refresh-preview %{
  evaluate-commands %opt{fuzzy_picker_preview_command}
}

define-command -hidden -params 1 fuzzy-picker-pad-preview %{
  evaluate-commands -draft -no-hooks %{
    set-option buffer readonly false
    evaluate-commands %sh{
      missing=$(($1 - kak_buf_line_count))
      if [ "$missing" -gt 0 ]; then
        printf "execute-keys 'ge%so<esc>'\n" "$missing"
      fi
    }
    set-option buffer readonly true
  }
}
define-command -hidden fuzzy-picker-clear-preview %{
  set-option buffer fuzzy_picker_preview %val{timestamp}
  set-option buffer fuzzy_picker_preview_right %val{timestamp}
  evaluate-commands -draft -no-hooks %{
    set-option buffer readonly false
    evaluate-commands %sh{
      rows=$kak_opt_fuzzy_picker_rows
      [ "$rows" -gt 0 ] || rows=1
      if [ "$kak_buf_line_count" -gt "$rows" ]; then
        printf 'select %s.1,%s.1\nexecute-keys d\n' "$((rows + 1))" "$kak_buf_line_count"
      fi
    }
    set-option buffer readonly true
  }
}
