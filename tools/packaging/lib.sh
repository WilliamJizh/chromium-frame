# Shared by build-flatpak.sh, run-uninstalled.sh and run-installed.sh (sourced).
# Set PK_NAME (the script's name, for messages) before sourcing.
# shellcheck shell=bash

pk_die() { echo "${PK_NAME:-packaging}: $*" >&2; exit 2; }

# pk_operand <option> <number of arguments left, $#> <next argument, ${2-}>:
# the option has a value, and the value is not the next option.
pk_operand() {
  (( $2 >= 2 )) || pk_die "$1 needs a value"
  [[ -n $3 && $3 != --* ]] || pk_die "$1 needs a value, not '$3'"
}

# pk_canonical <path>: absolute path with symlinks resolved; the last component
# may not exist yet, its parent must.
pk_canonical() {
  local d=$1 parent
  [[ -n $d ]] || pk_die "empty path"
  if [[ -e $d || -L $d ]]; then
    readlink -f -- "$d" || pk_die "cannot resolve $d"
  else
    parent=$(readlink -f -- "$(dirname -- "$d")" 2>/dev/null) || true
    [[ -n $parent && -d $parent ]] || pk_die "no parent directory for $d"
    [[ $parent == / ]] && parent=
    printf '%s/%s\n' "$parent" "$(basename -- "$d")"
  fi
}

# pk_refuse_system <canonical dir>: never a work or install root that would
# put deletions near the system or the home directory itself.
pk_refuse_system() {
  local c=$1 h
  h=$(readlink -f -- "$HOME")
  case $c in
    /|"$h"|/usr|/usr/*|/etc|/etc/*|/bin|/sbin|/lib|/lib64|/boot|/boot/*|/var|/opt|/proc|/proc/*|/sys|/sys/*|/dev|/dev/*|/run|/home|/root|/tmp)
      pk_die "refusing $c" ;;
  esac
  [[ $h == "$c"/* ]] && pk_die "refusing $c: it contains your home directory"
  return 0
}

# pk_field <file> <label>: value of the first "<label>: value" line, or empty
# (no pipeline, so no SIGPIPE under pipefail; a missing file is empty).
pk_field() {
  local line
  [[ -f $1 ]] || return 0
  while IFS= read -r line || [[ -n $line ]]; do
    if [[ $line == "$2: "* ]]; then printf '%s\n' "${line#"$2: "}"; return 0; fi
  done <"$1"
  return 0
}

# pk_field_eq <file> <key>: value of the first "key=value" line, or empty.
pk_field_eq() {
  local line
  [[ -f $1 ]] || return 0
  while IFS= read -r line || [[ -n $line ]]; do
    if [[ $line == "$2="* ]]; then printf '%s\n' "${line#"$2="}"; return 0; fi
  done <"$1"
  return 0
}

# pk_safe_word <what> <value>: letters, digits and . _ + - only, not starting
# with a dot or dash (versions, branches: used in paths and templates).
pk_safe_word() {
  [[ $2 =~ ^[A-Za-z0-9_+][A-Za-z0-9._+-]*$ ]] || pk_die "$1 '$2' must be letters, digits and . _ + - only"
}

# pk_elf_machine <file>: e_machine of an ELF file (183 = aarch64, 62 = x86-64),
# "none" for any other file.
pk_elf_machine() {
  [[ $(head -c 4 -- "$1" | od -An -c | tr -d ' ') == 177ELF ]] || { echo none; return 0; }
  od -An -t u2 -j 18 -N 2 -- "$1" | tr -d ' '
}
