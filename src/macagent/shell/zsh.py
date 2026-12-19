SCRIPT = r"""# MacAgent zsh integration. Review before sourcing.
if (( ! $+functions[ma] && ! $+aliases[ma] && ! $+commands[ma] )); then
  function ma() {
    command macagent "$@"
  }
fi

if (( $+functions[compdef] )); then
  function _macagent() {
    local -a macagent_commands
    macagent_commands=(ask plan doctor diagnose mutate undo history find duplicates organize
      reveal launch shortcuts port network brew performance config session data workflow shell)
    if (( CURRENT == 2 )); then
      compadd -- "${macagent_commands[@]}"
    else
      case "${words[2]}" in
        config) compadd -- list set delete ;;
        session) compadd -- list show delete ;;
        workflow) compadd -- list save show delete run ;;
        data) compadd -- export prune clear ;;
        shell) compadd -- init ;;
        shortcuts) compadd -- list run ;;
        mutate) compadd -- mkdir move trash terminate reveal ;;
        *) _files ;;
      esac
    fi
  }
  compdef _macagent macagent
  if (( $+functions[ma] )) && [[ ${functions[ma]} == *'command macagent "$@"'* ]]; then
    compdef _macagent ma
  fi
fi
"""
