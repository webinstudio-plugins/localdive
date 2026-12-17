"""What the M81 probe needs around localdive: the window's state, a look at the desktop, a summary.

Usage:
  probe_tools.py wait STATE.json
  probe_tools.py dismiss
  probe_tools.py preflight ARTIFACTS
  probe_tools.py capture OUT.png
  probe_tools.py summarize ARTIFACTS LABEL...
"""

from __future__ import annotations

import json
import math
import platform
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
WINDOW = HERE / "settings_window.py"
DECISION = re.compile(r"Decision (\w+): (.*) \((\d+)%\)\s*$")
RESULT = re.compile(r"Result after (\d+) steps: (\w+)\.(?: (.*))?\s*$")
MODEL = re.compile(r"\s(\w+) (\S+) answered in ([\d.]+) s\s*$")
ACTION = re.compile(r"(\w+): (planned|done|failed|denied)(?: \((.*)\))?\s*$")


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def window_state(path: Path) -> dict[str, Any]:
    state = read_json(path)
    button = state.get("settings_box") or (state.get("boxes") or {}).get("Settings") or [0, 0, 0]
    box = state.get("window") or [0, 0, 0, 0]
    if box[2] > 1 and button[3] > 1:
        return state
    return {}


def wait_for_window(path: Path, seconds: float = 30) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if state := window_state(path):
            return state
        time.sleep(0.2)
    raise SystemExit(f"the window did not come up within {seconds:g} seconds")


def wait(path: Path) -> int:
    print(json.dumps(wait_for_window(path)))
    return 0


def dismiss() -> int:
    print(json.dumps(_dismiss()))
    return 0


def _dismiss() -> dict[str, Any]:
    """On macOS, answer a question the system asks over the desktop, so that it covers nothing.

    A fresh runner asks whether Python may find devices on local networks, and that dialog stays
    above every window. Nothing here needs a local network, so the answer is no.
    """
    report: dict[str, Any] = {"buttons": [], "pressed": [], "gone": None}
    if sys.platform != "darwin":
        return report
    from localdive.a11y import make_source
    from localdive.actions.input import PynputActuator

    for alert in _alerts():
        buttons = [
            element
            for element in make_source().snapshot(window=alert).elements
            if element.role == "button"
        ]
        report["buttons"].append([element.name or "" for element in buttons])
        for button in buttons:
            if (button.name or "").replace("\u2019", "'") == "Don't Allow":
                PynputActuator().click(*button.center)
                report["pressed"].append(button.name or "")
                break
    if report["pressed"]:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and _alerts():
            time.sleep(0.2)
        report["gone"] = not _alerts()
    return report


def _alerts() -> list[Any]:
    from localdive.perception.windows import make_windows

    return [window for window in make_windows().windows() if window.app == "UserNotificationCenter"]


def capture(out: Path) -> int:
    from localdive.perception.screen import MSSScreen

    shot = MSSScreen().capture()
    shot.image.save(out)
    print(f"{out} {shot.image.size} scale {shot.scale}")
    return 0


def preflight(artifacts: Path) -> int:
    """Check that the runner shows the window, records it, and that a click reaches it."""
    from localdive.actions.input import PynputActuator
    from localdive.perception.screen import MSSScreen
    from localdive.perception.windows import make_windows

    report: dict[str, Any] = {"platform": platform.platform(), "machine": platform.machine()}
    state = artifacts / "preflight-window.json"
    state.unlink(missing_ok=True)
    process = None
    front = None
    shot = None
    try:
        report.update(_permissions())
        if report.get("alerts"):
            report["alert_dismissed"] = _dismiss()
        with (artifacts / "preflight-window.log").open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, str(WINDOW), str(state)], stdout=log, stderr=subprocess.STDOUT
            )
        time.sleep(1)
        opened = wait_for_window(state)
        windows = make_windows()
        front = windows.target()
        report["front_window"] = _window(front)
        report["activate"] = windows.activate(front) if front is not None else None
        report["front_after_activate"] = _window(windows.target() or front)
        shot = MSSScreen().capture()
        shot.image.save(artifacts / "preflight-open.png")
        report["screen"] = {"size": list(shot.image.size), "scale": shot.scale}
        report.update(_accessibility(artifacts))
        x, y, width, height = opened["settings_box"]
        PynputActuator().click(x + width // 2, y + height // 2)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and window_state(state).get("clicks", 0) < 1:
            time.sleep(0.1)
        clicked = window_state(state)
        report["click_lands"] = int(clicked.get("clicks", 0)) >= 1
        report["window_after_click"] = {
            "page": clicked.get("page"),
            "events": clicked.get("events"),
        }
        MSSScreen().capture().image.save(artifacts / "preflight-settings.png")
    except Exception as error:
        report["error"] = f"{type(error).__name__}: {error}"
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(5)
    if shot is not None and front is not None:
        time.sleep(1)
        closed = MSSScreen().capture()
        closed.image.save(artifacts / "preflight-closed.png")
        report["screen_shows_windows"] = _changed(shot.image, closed.image, front, shot)
    report["ok"] = bool(
        report.get("click_lands")
        and report.get("screen_shows_windows")
        and report.get("activate") is not False
    )
    (artifacts / "preflight.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


def _permissions() -> dict[str, Any]:
    if sys.platform != "darwin":
        return {}
    import Quartz
    from ApplicationServices import AXIsProcessTrusted

    return {
        "alerts": len(_alerts()),
        "accessibility_permission": bool(AXIsProcessTrusted()),
        "post_events_permission": bool(Quartz.CGPreflightPostEventAccess()),
        "screen_recording_permission": bool(Quartz.CGPreflightScreenCaptureAccess()),
    }


def _window(window: Any) -> dict[str, Any] | None:
    if window is None:
        return None
    return {
        "title": window.title,
        "app": window.app,
        "box": list(window.box),
        "focused": window.focused,
    }


def _accessibility(artifacts: Path) -> dict[str, Any]:
    """Keep what the accessibility tree of the front window holds."""
    from localdive.a11y import make_source

    snapshot = make_source().snapshot()
    elements = [
        {"id": element.id, "role": element.role, "name": element.name, "box": element.box}
        for element in snapshot.elements
    ]
    (artifacts / "preflight-a11y.json").write_text(
        json.dumps(
            {"source": snapshot.source, "note": snapshot.note, "elements": elements},
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "accessibility": {
            "source": snapshot.source,
            "note": snapshot.note,
            "elements": len(elements),
        }
    }


def _changed(opened: Any, closed: Any, front: Any, shot: Any) -> bool | None:
    """Whether the window's place in the picture changed after the window was closed."""
    from PIL import ImageChops

    if front is None:
        return None
    left, top, width, height = front.box
    x = round(left * shot.scale) - shot.origin[0]
    y = round(top * shot.scale) - shot.origin[1]
    region = (x, y, x + round(width * shot.scale), y + round(height * shot.scale))
    difference = ImageChops.difference(opened.crop(region), closed.crop(region))
    red, green, blue = difference.split()
    strongest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    moved = strongest.point([255 if value > 16 else 0 for value in range(256)]).histogram()[255]
    return moved > 0.05 * (region[2] - region[0]) * (region[3] - region[1])


def read_run(folder: Path, number: int, requests: Path) -> dict[str, Any]:
    """Collect what one task did from its output, the window's state and the request log."""
    output = (folder / f"run-{number}.log").read_text(encoding="utf-8", errors="replace")
    run: dict[str, Any] = {"run": number, "decisions": [], "models": [], "actions": []}
    questions: list[str] = []
    for line in output.splitlines():
        if found := DECISION.search(line):
            run["decisions"].append(
                {
                    "question": found[1],
                    "chosen": found[2],
                    "confidence": int(found[3]) / 100,
                }
            )
        elif line.startswith("  Other choices: ") and run["decisions"]:
            run["decisions"][-1]["others"] = line.removeprefix("  Other choices: ").strip()
        elif found := RESULT.search(line):
            run["result"] = {"steps": int(found[1]), "code": found[2], "text": found[3] or ""}
        elif line.strip().startswith("Question: "):
            questions.append(line.strip().removeprefix("Question: "))
        elif found := MODEL.search(line):
            run["models"].append({"role": found[1], "model": found[2], "seconds": float(found[3])})
        elif (found := ACTION.search(line)) and not line.startswith(" "):
            run["actions"].append(
                {"action": found[1], "status": found[2], "target": found[3] or ""}
            )
    for label in ("Failed", "Reason", "Fix"):
        if found := re.search(rf"^{label}: (.*)$", output, re.MULTILINE):
            run[label.lower()] = found[1]
    run["questions"] = questions
    run["exit"] = int((folder / f"run-{number}-status.txt").read_text().strip().split("=")[1])
    state = read_json(folder / f"run-{number}-window.json")
    events = [str(event) for event in state.get("events") or []]
    clicks = state.get("clicks")
    if clicks is None:  # the practice app writes a line for every change of page instead
        clicks = sum(event.endswith("open:settings") for event in events)
    run["window"] = {"clicks": clicks, "page": state.get("page")}
    run["events"] = events
    run["calls"] = _calls(folder, number, requests)
    result = run.get("result") or {}
    run["pass"] = bool(
        run["exit"] == 0
        and result.get("code") == "done"
        and run["window"]["clicks"] >= 1
        and not questions
    )
    return run


def _calls(folder: Path, number: int, requests: Path) -> list[dict[str, Any]]:
    """The requests Ollama had during one task, with what its first token alternatives were."""
    marks = (folder / f"run-{number}-requests.txt").read_text().split()
    first, last = int(marks[0]) + 1, int(marks[1])
    calls = []
    for line in requests.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if not isinstance(entry, dict) or not first <= entry.get("n", 0) <= last:
            continue
        request, answer = entry.get("request") or {}, entry.get("answer") or {}
        call: dict[str, Any] = {
            "n": entry["n"],
            "path": entry["path"],
            "model": request.get("model"),
            "seconds": entry.get("seconds"),
            "status": entry.get("status"),
            "state": entry.get("state"),
        }
        messages = request.get("messages") or []
        call["pictures"] = sum(1 for message in messages if message.get("images"))
        call["text"] = "\n".join(
            message["content"] for message in messages if isinstance(message.get("content"), str)
        )
        if isinstance(answer, dict):
            call["content"] = (answer.get("message") or {}).get("content")
            call["timings"] = {
                key: round(answer[key] / 1e9, 2)
                for key in ("load_duration", "prompt_eval_duration", "eval_duration")
                if isinstance(answer.get(key), int | float)
            }
            call["tokens"] = {
                key: answer.get(key)
                for key in ("prompt_eval_count", "eval_count")
                if answer.get(key) is not None
            }
            logprobs = answer.get("logprobs") or []
            if isinstance(logprobs, dict):
                logprobs = logprobs.get("content") or []
            if logprobs:
                call["first_token"] = logprobs[0].get("token")
                call["alternatives"] = [
                    (item["token"], round(math.exp(item["logprob"]), 4))
                    for item in logprobs[0].get("top_logprobs") or []
                ]
        calls.append(call)
    return calls


def read_set(artifacts: Path, label: str) -> dict[str, Any]:
    folder = artifacts / label
    numbers = sorted(
        int(path.name.removeprefix("run-").removesuffix("-status.txt"))
        for path in folder.glob("run-*-status.txt")
    )
    runs = [read_run(folder, number, artifacts / "requests.jsonl") for number in numbers]
    return {
        "label": label,
        "passes": sum(run["pass"] for run in runs),
        "of": len(runs),
        "runs": runs,
    }


TABLE = (
    "| Run | Steps | Decisions (confidence) | Question asked | Click landed | Result | Pass |",
    "|---|---|---|---|---|---|---|",
)


def _table(set_: dict[str, Any]) -> list[str]:
    lines = list(TABLE)
    for run in set_["runs"]:
        result = run.get("result") or {}
        decisions = "; ".join(
            f"{decision['question']}: {decision['chosen']} ({decision['confidence']:.0%})"
            for decision in run["decisions"]
        )
        lines.append(
            f"| {run['run']} | {result.get('steps', '')} | {decisions or 'none'} | "
            f"{'; '.join(run['questions']) or 'no'} | "
            f"{'yes' if run['window']['clicks'] else 'no'} ({run['window']['clicks']}) | "
            f"{result.get('code', 'no result')}: {result.get('text', '')} | "
            f"{'yes' if run['pass'] else 'no'} |"
        )
    return lines


def _details(set_: dict[str, Any]) -> list[str]:
    lines = []
    for run in set_["runs"]:
        lines += [f"### Run {run['run']}", f"- Exit code: {run['exit']}"]
        lines += [f"- Window events: {run['events']}"]
        for decision in run["decisions"]:
            lines.append(f"- Others of {decision['question']}: {decision.get('others', '')}")
        for label in ("failed", "reason", "fix"):
            if run.get(label):
                lines.append(f"- {label.capitalize()}: {run[label]}")
        lines += [
            "",
            "| n | Path | Model | Pictures | Seconds | First token | Alternatives |",
            "|---|---|---|---|---|---|---|",
        ]
        for call in run["calls"]:
            alternatives = ", ".join(
                f"{token!r} {share:.0%}" for token, share in call.get("alternatives", [])[:8]
            )
            lines.append(
                f"| {call['n']} | {call['path']} | {call['model']} | {call['pictures']} | "
                f"{call['seconds']} | {call.get('first_token', '')!r} | {alternatives} |"
            )
        lines.append("")
    return lines


def summarize(artifacts: Path, labels: list[str]) -> int:
    sets = [read_set(artifacts, label) for label in labels]
    report = {"sets": sets}
    (artifacts / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    lines: list[str] = []
    for set_ in sets:
        lines += [f"## {set_['label']}", ""]
        lines += _table(set_)
        lines += ["", f"Passed {set_['passes']} of {set_['of']}.", ""]
        lines += _details(set_)
    (artifacts / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


def main() -> int:
    command, *arguments = sys.argv[1:]
    if command == "wait":
        return wait(Path(arguments[0]))
    if command == "dismiss":
        return dismiss()
    if command == "preflight":
        return preflight(Path(arguments[0]))
    if command == "capture":
        return capture(Path(arguments[0]))
    if command == "summarize":
        return summarize(Path(arguments[0]), arguments[1:])
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
