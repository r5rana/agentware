#!/bin/bash
# shellcheck shell=bash
# scripts/hooks/python.sh — find a Python 3 that actually RUNS.
#
# Sourced by common.sh (every hook) and scripts/loop/preflight.sh; executed by
# scripts/agentware on Windows as `python.sh <script> [args]`.
#
# On macOS and Linux the answer is `python3`, exactly as before this file
# existed: no probe, no fallback, nothing exported.
#
# On Windows the NAME proves nothing. The python.org installer provides
# `python.exe` and the `py` launcher but no `python3`, while Windows itself ships
# a `python3` placeholder that only advertises the Microsoft Store. So there each
# candidate is run once, and the winner is exported as AW_PYTHON so that child
# processes (a session start runs the CLI several times) do not probe again.
#
# Sourcing it on Windows also makes `jq` write plain line ends; see the end.
#
# Same contract as common.sh when sourced: silent, and never a failing status.

# aw_is_windows — Git Bash. Older Git for Windows reports `msys`, newer `cygwin`.
aw_is_windows() {
  case "${OSTYPE:-}" in msys*|cygwin*) return 0 ;; *) return 1 ;; esac
}

# aw_python_runs <path> — 0 when it starts and is Python 3. stdin is closed off
# so that a probe can never swallow a hook's payload.
aw_python_runs() {
  "$1" -I -S -c 'import sys; sys.exit(sys.version_info[0] != 3)' \
    </dev/null >/dev/null 2>&1
}

# aw_find_python — set AW_PYTHON, or return 1 when no Python 3 works. Both
# answers are remembered for the life of the process.
aw_find_python() {
  local name path
  if ! aw_is_windows; then
    AW_PYTHON=python3
    command -v python3 >/dev/null 2>&1
    return
  fi
  if [ -n "${AW_PYTHON_MISSING:-}" ]; then return 1; fi
  if [ -n "${AW_PYTHON:-}" ] && [ -x "$AW_PYTHON" ]; then return 0; fi
  # A probe must not trigger the Python install manager's download-on-demand.
  local -x PYTHON_MANAGER_AUTOMATIC_INSTALL=false
  for name in python3 python; do
    # Every match, not just the first: the placeholder can hide a real install
    # that comes later on PATH.
    while IFS= read -r path; do
      if [ -n "$path" ] && aw_python_runs "$path"; then
        export AW_PYTHON="$path"
        return 0
      fi
    done <<< "$(type -aP "$name" 2>/dev/null)"
  done
  # `py` is on PATH even when the installer's "Add to PATH" box was left empty.
  path="$(py -3 -I -S -c 'import sys; sys.stdout.buffer.write(sys.executable.encode("utf-8"))' \
    </dev/null 2>/dev/null)" || path=""
  path="${path//\\//}"
  if [ -n "$path" ] && aw_python_runs "$path"; then
    export AW_PYTHON="$path"
    return 0
  fi
  AW_PYTHON_MISSING=1
  return 1
}

# aw_python_advice — one line saying what is wrong and how to fix it.
aw_python_advice() {
  if aw_is_windows; then
    printf '%s\n' "agentware needs Python 3, and no working one was found (Windows' own 'python3' is only a Microsoft Store placeholder). Install it with: winget install -e --id Python.Python.3.13 -- then open a new terminal."
  else
    printf '%s\n' "agentware needs Python 3, and 'python3' is not on PATH. Install it, then open a new terminal."
  fi
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  if aw_find_python; then exec "$AW_PYTHON" "$@"; fi
  aw_python_advice >&2
  exit 127
fi

# jq.exe ends every line with CR LF unless it gets -b. The probe fails when there
# is no jq, so that `command -v jq` still says so, and on jq 1.6 or older, which
# rejects -b and is left as it was. Below the block above, because the CLI starts
# through it and never calls jq.
if aw_is_windows && command jq -b -n 1 </dev/null >/dev/null 2>&1; then
  jq() { command jq -b "$@"; }
fi
:
