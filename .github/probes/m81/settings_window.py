"""A small window with a Settings button. Its state file says what was clicked.

The button stays in the toolbar. The first press shows the settings page, which changes the
heading, the text and the color of the window.

Usage: python settings_window.py STATE_FILE
"""

import json
import os
import sys
import time
import tkinter as tk

PAGES = {
    "home": ("Probe Notes", "No note is open.", "#ececec"),
    "settings": ("Settings", "Settings are open.", "#dbeafe"),
}


def main() -> None:
    state_file = sys.argv[1]
    data: dict[str, object] = {"clicks": 0, "page": "home", "events": []}
    root = tk.Tk()
    root.title("Probe Notes")
    root.geometry("640x400+120+120")

    toolbar = tk.Frame(root, bd=1, relief="raised")
    toolbar.pack(side="top", fill="x")
    title = tk.Label(root, font=("Helvetica", 26, "bold"))
    title.pack(pady=24)
    line = tk.Label(root, font=("Helvetica", 15))
    line.pack()
    button = tk.Button(toolbar, text="Settings", width=12, command=lambda: press("settings"))

    def box(widget: tk.Misc) -> list[int]:
        return [
            widget.winfo_rootx(),
            widget.winfo_rooty(),
            widget.winfo_width(),
            widget.winfo_height(),
        ]

    def save() -> None:
        if not root.winfo_viewable():
            return
        data["time"] = time.time()
        data["window"] = box(root)
        data["settings_box"] = box(button)
        temporary = f"{state_file}.tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(temporary, state_file)

    def show(page: str) -> None:
        heading, text, color = PAGES[page]
        data["page"] = page
        for widget in (root, title, line):
            widget.configure(bg=color)
        title.configure(text=heading)
        line.configure(text=text)
        save()

    def press(target: str) -> None:
        events = data["events"]
        assert isinstance(events, list)
        data["clicks"] = int(data["clicks"]) + 1
        events.append(f"{time.time():.3f} press:{target} on:{data['page']}")
        if data["page"] != target:
            show(target)
        save()

    def beat() -> None:
        save()
        root.after(500, beat)

    button.pack(side="left", padx=8, pady=8)
    show("home")
    root.after(400, beat)
    for delay in (100, 600):
        root.after(delay, root.lift)
        root.after(delay, root.focus_force)
    root.mainloop()


if __name__ == "__main__":
    main()
