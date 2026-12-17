#!/usr/bin/env bash
set -uo pipefail

repo="$(cd "$(dirname "$0")/../../.." && pwd)"
artifacts="$repo/artifacts/iqt"
qt_python="${RUNNER_TEMP:?}/iqt-qt/bin/python"
local_python="$repo/.venv/bin/python"
active_pid=""

stop_active() {
  if [[ -n "$active_pid" ]]; then
    kill "$active_pid" 2>/dev/null || true
    wait "$active_pid" 2>/dev/null || true
    active_pid=""
  fi
}
trap stop_active EXIT

mkdir -p "$artifacts"

{
  uname -a
  sw_vers
  sysctl -n machdep.cpu.brand_string
} > "$artifacts/runner.txt" 2>&1

record_qt() {
  "$1" - <<'PY'
import importlib.metadata
import platform
import sys

import PySide6

print(f"python={sys.version}")
print(f"platform={platform.platform()}")
print(f"machine={platform.machine()}")
print(f"pyside6={PySide6.__version__}")
for distribution in importlib.metadata.distributions():
    name = distribution.metadata["Name"]
    if not name or not name.casefold().startswith(("pyside6", "shiboken6")):
        continue
    wheel = next(
        (path for path in distribution.files or () if str(path).endswith(".dist-info/WHEEL")),
        None,
    )
    tags = []
    if wheel is not None:
        tags = [
            line.removeprefix("Tag: ")
            for line in distribution.locate_file(wheel).read_text(encoding="utf-8").splitlines()
            if line.startswith("Tag: ")
        ]
    print(f"{name}=={distribution.version} tags={','.join(tags)}")
PY
}

record_qt "$qt_python" > "$artifacts/practice-qt.txt" 2>&1
record_qt "$local_python" > "$artifacts/localdive-qt.txt" 2>&1

run_window() {
  local name="$1" state="$artifacts/$1-state.json" log="$artifacts/$1-window.log"
  local ps_log="$artifacts/$1-ps.log" sample_log="$artifacts/$1-sample.log"
  local status="$artifacts/$1-status.txt" started now elapsed exit_status
  shift
  rm -f "$state" "$log" "$ps_log" "$sample_log" "$status"
  "$@" "$state" > "$log" 2>&1 &
  active_pid=$!
  started="$(date +%s)"
  printf 'pid=%s\n' "$active_pid" > "$status"
  while true; do
    now="$(date +%s)"
    elapsed=$((now - started))
    if [[ -f "$state" ]]; then
      printf 'result=shown\nelapsed_seconds=%s\n' "$elapsed" >> "$status"
      break
    fi
    if ! kill -0 "$active_pid" 2>/dev/null; then
      wait "$active_pid"
      exit_status=$?
      active_pid=""
      printf 'result=exited\nelapsed_seconds=%s\nexit_status=%s\n' \
        "$elapsed" "$exit_status" >> "$status"
      break
    fi
    if (( elapsed > 0 && elapsed % 30 == 0 )); then
      {
        printf 'elapsed_seconds=%s\n' "$elapsed"
        ps -p "$active_pid" -o pid=,ppid=,stat=,etime=,%cpu=,%mem=,command=
      } >> "$ps_log" 2>&1
    fi
    if (( elapsed == 60 )); then
      sample "$active_pid" 5 > "$sample_log" 2>&1 || true
    fi
    if (( elapsed >= 300 )); then
      printf 'result=timeout\nelapsed_seconds=%s\n' "$elapsed" >> "$status"
      break
    fi
    sleep 1
  done
  stop_active
}

run_window practice "$qt_python" "$repo/tests/desktop/practice_app.py" --at 120,120
run_window minimal "$qt_python" "$repo/.github/probes/iqt/minimal_window.py"
run_window overlay "$local_python" "$repo/.github/probes/iqt/overlay_window.py"

for status in "$artifacts"/*-status.txt; do
  printf '%s\n' "$(basename "$status")"
  cat "$status"
done | tee "$artifacts/summary.txt"
