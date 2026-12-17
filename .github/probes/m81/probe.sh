#!/usr/bin/env bash
# M81 probe: the balanced profile on Ollama, three runs of "click the settings button".
# On Linux it needs an X11 display: xvfb-run -a -s "-screen 0 1920x1080x24" bash probe.sh
# M81_GROUPS lists the windows to use: tk (a Tk window), qt (the practice app of the desktop tests).
set -uo pipefail

repo="$(cd "$(dirname "$0")/../../.." && pwd)"
probes="$repo/.github/probes/m81"
artifacts="$repo/artifacts"
downloads="${RUNNER_TEMP:-/tmp}/m81-downloads"
system="$(uname -s)"
groups=" ${M81_GROUPS:-tk} "
app_pid=""
at_spi_pid=""
proxy_pid=""
ollama_pid=""

say() { printf '\n=== %s\n' "$*"; }
# Ollama goes on with a call that localdive stopped waiting for. Let it end before the next task.
wait_idle() {
  local waited=0
  while (( $(cat "$artifacts/proxy-inflight.txt" 2> /dev/null || echo 0) > 0 && waited < 900 )); do
    sleep 5
    waited=$((waited + 5))
  done
  if (( waited > 0 )); then
    echo "waited ${waited} s until Ollama was idle"
  fi
}
stop() { if [[ -n "$1" ]]; then kill "$1" 2>/dev/null; fi; }
# shellcheck disable=SC2317
cleanup() { stop "$app_pid"; stop "$proxy_pid"; stop "$ollama_pid"; stop "$at_spi_pid"; }
trap cleanup EXIT

mkdir -p "$artifacts" "$downloads"
export PATH="$repo/.venv/bin:$PATH"
python="$repo/.venv/bin/python"

say "Runner"
{
  uname -a
  if [[ $system == Darwin ]]; then
    sw_vers
    sysctl hw.memsize
    sysctl -n hw.memsize | awk '{printf "memory_gib=%.2f\n", $1 / 1024 / 1024 / 1024}'
    sysctl -n machdep.cpu.brand_string
    sysctl vm.swapusage
    vm_stat | head -n 12
    csrutil status
    system_profiler SPDisplaysDataType | grep -E "Chipset Model|Total Number of Cores|Metal"
  else
    . /etc/os-release && echo "$PRETTY_NAME"
    grep MemTotal /proc/meminfo
    lscpu | grep -E "Model name|^CPU\(s\)"
  fi
  df -h "$repo"
} 2>&1 | tee "$artifacts/runner.txt"
echo "M81_GROUPS=$groups" | tee -a "$artifacts/runner.txt"

say "Install Ollama from its release archive"
case "$system" in
  Darwin)
    if [[ "$(uname -m)" == arm64 ]]; then
      archive="Ollama-darwin.zip"
      curl -fL --retry 5 --retry-delay 3 -o "$downloads/$archive" \
        "https://ollama.com/download/$archive"
      unzip -q "$downloads/$archive" -d "$HOME/ollama"
      xattr -dr com.apple.quarantine "$HOME/ollama/Ollama.app" 2>/dev/null || true
      ollama_dir="$HOME/ollama/Ollama.app/Contents/Resources"
      ollama_bin="$ollama_dir"
    else
      # The release has the command line program alone for Intel Macs, laid out as Homebrew does.
      archive="ollama-darwin.tgz"
      curl -fL --retry 5 --retry-delay 3 -o "$downloads/$archive" \
        "https://github.com/ollama/ollama/releases/latest/download/$archive"
      mkdir -p "$HOME/ollama/bin" "$HOME/ollama/lib/ollama"
      tar -xzf "$downloads/$archive" -C "$HOME/ollama/lib/ollama"
      mv "$HOME/ollama/lib/ollama/ollama" "$HOME/ollama/bin/ollama"
      ollama_dir="$HOME/ollama/lib/ollama"
      ollama_bin="$HOME/ollama/bin"
    fi
    export PATH="$ollama_bin:$PATH"
    ;;
  *)
    archive="ollama-linux-amd64.tar.zst"
    curl -fL --retry 5 --retry-delay 3 -o "$downloads/$archive" \
      "https://ollama.com/download/$archive"
    sudo tar -x --zstd -C /usr -f "$downloads/$archive"
    ;;
esac
ollama --version 2>&1 | tee "$artifacts/ollama-version.txt"
# Without a server the client says "Warning: client version is X" instead of one plain line.
version="$(ollama --version 2>&1 | tail -n 1 | awk '{print $NF}')"
curl -fsSL --retry 5 --retry-delay 3 -o "$downloads/sha256sum.txt" \
  "https://github.com/ollama/ollama/releases/download/v$version/sha256sum.txt" || exit 2
expected="$(grep -E "[[:space:]/]${archive//./\\.}\$" "$downloads/sha256sum.txt" | awk '{print $1}')"
if command -v shasum > /dev/null; then
  actual="$(shasum -a 256 "$downloads/$archive" | awk '{print $1}')"
else
  actual="$(sha256sum "$downloads/$archive" | awk '{print $1}')"
fi
echo "sha256 $actual expected $expected" | tee "$artifacts/ollama-sha256.txt"
if [[ -z "$expected" || "$actual" != "$expected" ]]; then
  echo "The archive does not match the checksum of the release."
  exit 2
fi

say "Start Ollama and the logging proxy"
export OLLAMA_HOST=127.0.0.1:11435
if [[ $system == Darwin ]]; then
  total="$(sysctl -n hw.memsize)"
else
  total="$(awk '/MemTotal/ {print $2 * 1024}' /proc/meminfo)"
fi
# The brain needs 3.7 GB at 8,192 tokens and the eyes 3.8 GB, so they stay apart below 11 GiB.
if (( total < 11 * 1024 * 1024 * 1024 )); then
  export OLLAMA_MAX_LOADED_MODELS=1
  echo "OLLAMA_MAX_LOADED_MODELS=1: the two models need about 7.5 GB and this runner has less"
fi
if [[ $system != Darwin ]]; then
  home_free="$(df -Pk "$HOME" | awk 'NR == 2 {print $4}')"
  mnt_free="$(df -Pk /mnt 2> /dev/null | awk 'NR == 2 {print $4}')"
  if (( ${mnt_free:-0} > home_free )); then
    export OLLAMA_MODELS=/mnt/ollama/models
    mkdir -p "$OLLAMA_MODELS"
  fi
fi
"$python" "$probes/proxy.py" --upstream "$OLLAMA_HOST" --listen 127.0.0.1:11434 \
  --log "$artifacts/requests.jsonl" --images "$artifacts/requests" \
  --status "$artifacts/proxy-inflight.txt" > "$artifacts/proxy.log" 2>&1 &
proxy_pid=$!
if [[ $system == Darwin ]]; then
  cd "$ollama_dir" || exit 2
fi
ollama serve > "$artifacts/ollama-server.log" 2>&1 &
ollama_pid=$!
cd "$repo" || exit 2
curl -fsS --retry 30 --retry-delay 2 --retry-connrefused --retry-all-errors \
  http://127.0.0.1:11434/api/tags > "$artifacts/ollama-tags.json" || {
  tail -n 40 "$artifacts/ollama-server.log"
  exit 2
}

if [[ $system != Darwin && "$groups" == *qt* ]]; then
  # The practice app shows its controls to the accessibility service of a D-Bus session.
  say "Start the accessibility service"
  export QT_ACCESSIBILITY=1
  if [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
    eval "$(dbus-launch --sh-syntax)" 2> /dev/null || true
  fi
  /usr/libexec/at-spi-bus-launcher --launch-immediately > "$artifacts/at-spi.log" 2>&1 &
  at_spi_pid=$!
fi
if [[ "$groups" == *qt* ]]; then
  say "Install the practice app's Qt in an environment of its own"
  uv venv --python 3.13 "$downloads/qt"
  uv pip install --python "$downloads/qt/bin/python" "PySide6>=6.7"
fi

say "Configure localdive"
config="$(localdive config path)"
mkdir -p "$(dirname "$config")"
printf 'profile = "balanced"\n' > "$config"
localdive config show | tee "$artifacts/localdive-config.txt"
# The models come from the profile itself, so the probe cannot drift from the catalog.
read -r brain eyes < <(localdive config show | "$python" -c '
import sys, tomllib
config = tomllib.loads(sys.stdin.read())
print(config["brain"]["model"], config["eyes"]["model"])
')
localdive --version | tee "$artifacts/localdive-version.txt"

for model in "$brain" "$eyes"; do
  say "Pull $model"
  if ! ollama pull "$model" > "$artifacts/ollama-pull.log" 2>&1; then
    tail -n 20 "$artifacts/ollama-pull.log"
    tail -n 40 "$artifacts/ollama-server.log"
    exit 2
  fi
  tail -n 2 "$artifacts/ollama-pull.log"
done
ollama list | tee "$artifacts/ollama-list.txt"

say "Check the desktop"
if [[ $system == Darwin ]]; then
  "$python" "$probes/probe_tools.py" dismiss | tee "$artifacts/dismiss.json"
fi
if ! "$python" "$probes/probe_tools.py" preflight "$artifacts"; then
  echo "This runner cannot click in the window or record the screen."
  exit 3
fi

say "Doctor"
localdive doctor < /dev/null 2>&1 | tee "$artifacts/localdive-doctor.log"
doctor_status=${PIPESTATUS[0]}
wait_idle
echo "doctor_status=$doctor_status" | tee "$artifacts/status.txt"
# A slow runner is the only reason to move a timeout, so the timeout follows what was measured.
slowest="$("$python" - "$artifacts/requests.jsonl" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    # Loading a model has a timeout of its own, so only real calls count.
    seconds = [
        float(entry["seconds"])
        for entry in map(json.loads, handle)
        if (entry.get("request") or {}).get("messages")
    ]
print(f"{max(seconds):.1f}" if seconds else "")
PY
)"
echo "slowest model call in doctor: ${slowest:-0} s" | tee -a "$artifacts/status.txt"
if [[ -n "$slowest" ]] && awk -v s="$slowest" 'BEGIN { exit !(s > 30) }'; then
  printf 'profile = "balanced"\n\n[brain]\ntimeout = 600.0\n\n[eyes]\ntimeout = 600.0\n' \
    > "$config"
  echo "timeout of the brain and the eyes raised from 60 s to 600 s: the slowest model call in \
doctor took $slowest s on this runner" | tee "$artifacts/timeout.txt"
  localdive config show > "$artifacts/localdive-config.txt"
fi

# Two phrasings of the same task. The first is a plain command that localdive runs without a model
# since 0.2.0, the second reaches the decision planner.
# shellcheck disable=SC2317
start_tk() {
  "$python" "$probes/settings_window.py" "$1" > "$2" 2>&1 &
}

# shellcheck disable=SC2317
start_qt() {
  "$downloads/qt/bin/python" "$repo/tests/desktop/practice_app.py" "$1" --at 120,120 \
    > "$2" 2>&1 &
}

run_set() {
  local label="$1" task="$2" start="$3" out="$artifacts/$1" run before after
  mkdir -p "$out"
  echo "$task -> $(parse "$task")" >> "$artifacts/route.txt"
  for run in 1 2 3; do
    say "Run $label $run: $task"
    wait_idle
    "$python" "$probes/probe_tools.py" dismiss >> "$out/dismiss.jsonl" || true
    rm -f "$out/run-$run-window.json"
    "$start" "$out/run-$run-window.json" "$out/run-$run-window.log"
    app_pid=$!
    "$python" "$probes/probe_tools.py" wait "$out/run-$run-window.json" > /dev/null || exit 3
    sleep 2
    before="$(wc -l < "$artifacts/requests.jsonl" | tr -d ' ')"
    # shellcheck disable=SC1010
    localdive do --verbose "$task" < /dev/null > "$out/run-$run.log" 2>&1
    echo "exit=$?" > "$out/run-$run-status.txt"
    after="$(wc -l < "$artifacts/requests.jsonl" | tr -d ' ')"
    echo "$before $after" > "$out/run-$run-requests.txt"
    localdive logs > "$out/run-$run-last-run.log" 2>&1
    "$python" "$probes/probe_tools.py" capture "$out/run-$run-after.png" || true
    if [[ $system == Darwin ]]; then
      screencapture -x "$out/run-$run-screen.png" 2> /dev/null || true
    fi
    cat "$out/run-$run.log"
    stop "$app_pid"
    wait "$app_pid" 2> /dev/null
    app_pid=""
    sleep 1
  done
}

parse() {
  "$python" -c 'import sys; from localdive.agent.commands import parse; print(parse(sys.argv[1]))' "$1"
}

if [[ "$groups" == *tk* ]]; then
  run_set plain "click the settings button" start_tk
  run_set planner "find the settings button and click it" start_tk
fi
if [[ "$groups" == *qt* ]]; then
  run_set plain "click the settings button" start_qt
  run_set planner "find the settings button and click it" start_qt
fi

say "Models in memory"
ollama ps | tee "$artifacts/ollama-ps.txt"

say "Summary"
"$python" "$probes/probe_tools.py" summarize "$artifacts" plain planner \
  | tee "$artifacts/summary-log.txt"
passed="$(grep -cE '^Passed [2-3] of 3\.?$' "$artifacts/summary.md")"
echo "sets_passed=$passed of 2" >> "$artifacts/status.txt"
if [[ "$passed" == 2 ]]; then
  exit 0
fi
exit 1
