#!/usr/bin/env python3
"""Compile waybar's style.css from tokens.json (one token file drives the
shell). Run at session start (labwc autostart) and after any Personalize
write: visor-style.py TOKENS OUT_CSS."""
import json
import sys


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 1
    with open(sys.argv[1]) as f:
        tokens = json.load(f)
    c = tokens.get("color", {})
    radius = tokens.get("radius", {}).get("control", 6)
    css = f"""
/* compiled from tokens.json by waybar-style.py — do not edit by hand */
* {{
    font-family: 'Inter', 'Selawik', sans-serif;
    font-size: 13px;
    color: {c.get("text_primary", "#1a1a1a")};
}}
window#waybar {{
    background: {c.get("bg_solid_control", "#ffffff")};
    border-top: 1px solid {c.get("stroke_divider", "#e5e5e5")};
}}
#custom-start {{
    background: {c.get("accent", "#0067c0")};
    color: {c.get("text_on_accent", "#ffffff")};
    border-radius: {radius}px;
    padding: 4px 14px;
    margin: 6px 4px;
}}
#custom-start:hover {{ background: {c.get("accent_hover", "#1975c5")}; }}
#taskbar button {{
    border-radius: {radius}px;
    padding: 2px 8px;
    margin: 4px 1px;
}}
#taskbar button.active {{
    background: {c.get("bg_subtle_control", "#eaeaea")};
    border-bottom: 2px solid {c.get("accent", "#0067c0")};
}}
#clock, #cpu, #memory, #tray, #pulseaudio, #network {{
    padding: 0 10px;
    color: {c.get("text_secondary", "#5f5f5f")};
}}
/* the agent status module: amber when a human decision is pending,
   quiet green-gray when the agents need nothing */
#custom-visor {{ padding: 0 12px; }}
#custom-visor.ask {{
    color: {c.get("ask_amber", "#9d5d00")};
    font-weight: bold;
}}
#custom-visor.ok {{ color: {c.get("text_secondary", "#5f5f5f")}; }}
"""
    with open(sys.argv[2], "w") as f:
        f.write(css)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
