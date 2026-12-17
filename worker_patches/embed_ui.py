#!/usr/bin/env python3
"""Embed worker_patches/aichat_ui_v2.html into the aichat worker bundle safely."""
import pathlib, json
root = pathlib.Path(__file__).resolve().parent
html = (root / "aichat_ui_v2.html").read_text()
bundle = root / "aichat_edge_compat_holoio_chat.js"
s = bundle.read_text()
start = s.find("var __AICHAT_V2_HTML = ")
end = s.find("\n// ---- Same-site top-up", start)
assert start > 0 and end > start, (start, end)
s = s[:start] + "var __AICHAT_V2_HTML = " + json.dumps(html) + ";\n" + s[end:]
bundle.write_text(s)
print("embedded", len(html), "html bytes; bundle", len(s))
