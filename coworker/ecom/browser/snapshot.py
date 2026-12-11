"""A compact, actionable view of the page for the model.

The upstream browser tools hand the model raw DOM or a screenshot. Neither is a good
instruction surface: one is huge, the other cannot be clicked. Here every actionable
element gets a short ref (`e12`) written onto the node as `data-ecom-ref`, and the model
sees one line per element. Actions accept the ref; a fresh snapshot re-tags the page, so
refs are only valid for the view that produced them (same rule as ego lite).
"""

from __future__ import annotations

from typing import Any

MAX_ELEMENTS = 250

SNAPSHOT_JS = """
() => {
  const MAX = %d;
  const nodes = [];
  const pick = 'a[href],button,input,select,textarea,[role],' +
    '[contenteditable="true"],[tabindex]:not([tabindex="-1"])';
  let n = 0;
  for (const el of document.querySelectorAll(pick)) {
    if (n >= MAX) break;
    const rect = el.getBoundingClientRect();
    if (!rect || rect.width < 2 || rect.height < 2) continue;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') continue;
    const tag = el.tagName.toLowerCase();
    n += 1;
    const ref = 'e' + n;
    el.setAttribute('data-ecom-ref', ref);
    const role = (el.getAttribute('role') || '').trim() ||
      ({a: 'link', button: 'button', select: 'combobox', textarea: 'textbox'}[tag] ||
       (tag === 'input' ? (el.type === 'checkbox' ? 'checkbox' : (el.type === 'submit' || el.type === 'button') ? 'button' : 'textbox') : tag));
    const name = (el.getAttribute('aria-label') || el.getAttribute('placeholder') ||
      el.getAttribute('name') || el.innerText || el.value || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
    nodes.push({ref, role, name, tag, type: el.type || '', value: el.value || '',
                checked: !!el.checked});
  }
  return {url: location.href, title: document.title, truncated: n >= MAX, nodes};
}
""" % MAX_ELEMENTS


def format_snapshot(payload: dict[str, Any]) -> str:
    """One line per actionable node, in page order."""
    lines = [
        f"url: {payload.get('url') or ''}",
        f"title: {payload.get('title') or ''}",
    ]
    nodes = payload.get("nodes") or []
    if not nodes:
        lines.append("(no actionable elements found)")
    for node in nodes:
        extra = ""
        if node.get("type"):
            extra += f" type={node['type']}"
        if node.get("value"):
            extra += f" value={node['value']!r}"
        if node.get("checked"):
            extra += " checked"
        name = f" {node.get('name')!r}" if node.get("name") else ""
        lines.append(f"[{node.get('ref')}] {node.get('role')}{name}{extra}")
    if payload.get("truncated"):
        lines.append(f"(showing the first {MAX_ELEMENTS} elements; scroll or narrow the page)")
    return "\n".join(lines)


def selector_for(target: str) -> str:
    """`e12`, `@e12`, or `ref=e12` → the tagged node; anything else is a selector."""
    value = target.strip()
    if value.startswith("ref="):
        value = value[4:]
    if value.startswith("@"):
        value = value[1:]
    if value.startswith("e") and value[1:].isdigit():
        return f'[data-ecom-ref="{value}"]'
    return target
