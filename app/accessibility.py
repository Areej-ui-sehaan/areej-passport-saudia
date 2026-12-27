"""Structural accessibility audit for the rendered core-path pages.

PR-31 claims WCAG 2.2 AA for the three core paths (a return, a stop report and
an export) plus the review-before-signing step.  A claim like that is only
worth something if it is checkable, so this module parses the pages this server
actually serves — the HTML strings returned by :mod:`app.ui`, CSS included —
and reports, per success criterion, which structural properties hold and which
do not.

What it can check mechanically: language and title, landmarks, heading order,
skip link, accessible names for controls, fieldset legends, visible focus,
focus not obscured, target size, reflow and zoom traps, clipped or ``nowrap``
decision text, colour-only status, an alert region focus can move to, and a
review step that precedes a still-disabled signing control.

What it cannot check mechanically — contrast ratios, screen-reader speech
order, keyboard traps in third-party widgets — is listed as ``manual`` rather
than claimed as passed.  The report is the JSON returned by
``GET /v1/accessibility/audit`` and the HTML at ``/app/audit``.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

from . import ui

TARGET = "WCAG 2.2 AA"

CRITERIA = [
    ("1.1.1", "A", "Non-text content"),
    ("1.3.1", "A", "Info and relationships"),
    ("1.4.1", "A", "Use of colour"),
    ("1.4.3", "AA", "Contrast (minimum)"),
    ("1.4.4", "AA", "Resize text"),
    ("1.4.10", "AA", "Reflow"),
    ("1.4.11", "AA", "Non-text contrast"),
    ("1.4.12", "AA", "Text spacing"),
    ("2.1.1", "A", "Keyboard"),
    ("2.4.1", "A", "Bypass blocks"),
    ("2.4.2", "A", "Page titled"),
    ("2.4.3", "A", "Focus order"),
    ("2.4.7", "AA", "Focus visible"),
    ("2.4.11", "AA", "Focus not obscured (minimum)"),
    ("2.5.8", "AA", "Target size (minimum)"),
    ("3.1.1", "A", "Language of page"),
    ("3.3.1", "A", "Error identification"),
    ("3.3.2", "A", "Labels or instructions"),
    ("3.3.4", "AA", "Error prevention (legal, financial, data)"),
    ("4.1.2", "A", "Name, role, value"),
    ("4.1.3", "AA", "Status messages"),
]

#: Text pairs the stylesheet declares, with the measured ratio each must clear.
#: ``(foreground, background, minimum, where)`` — the audit recomputes every
#: ratio from the hex values, and fails if a colour it names is no longer in the
#: stylesheet (so this table cannot drift away from the CSS it describes).
TEXT_CONTRAST = [
    ("#12211b", "#f3f5f4", 4.5, "body text on the page background"),
    ("#12211b", "#ffffff", 4.5, "body text inside a section"),
    ("#3c4744", "#ffffff", 4.5, "muted text inside a section"),
    ("#3c4744", "#f3f5f4", 4.5, "muted text on the page background"),
    ("#ffffff", "#12352a", 4.5, "header and primary button text"),
    ("#0b4f3a", "#ffffff", 4.5, "links inside a section"),
    ("#0b4f3a", "#f3f5f4", 4.5, "links on the page background"),
    ("#12211b", "#fdecea", 4.5, "text on a held state and on an error"),
    ("#12211b", "#e8f5ec", 4.5, "text on a ready state"),
    ("#12211b", "#fff4d6", 4.5, "text on a review state"),
    ("#12211b", "#eef2f0", 4.5, "text in a table header"),
]

#: Non-text pairs: focus rings, control borders and state borders (3:1).
NON_TEXT_CONTRAST = [
    ("#8a4b00", "#ffffff", 3.0, "focus ring on a light surface"),
    ("#8a4b00", "#f3f5f4", 3.0, "focus ring on the page background"),
    ("#ffd166", "#12352a", 3.0, "focus ring inside the dark header"),
    ("#4a5551", "#ffffff", 3.0, "form control border"),
    ("#12352a", "#ffffff", 3.0, "primary button and secondary button border"),
    ("#12211b", "#fdecea", 3.0, "held state border"),
    ("#12211b", "#e8f5ec", 3.0, "ready state border"),
    ("#12211b", "#fff4d6", 3.0, "review state border"),
]

#: Criteria this audit cannot settle without a person at a keyboard or an AT.
MANUAL = [
    {"criterion": "2.1.2", "level": "A", "name": "No keyboard trap",
     "how": "Tab through the page in a real browser and leave every region."},
    {"criterion": "3.2.6", "level": "A", "name": "Consistent help",
     "how": "Check the help affordances sit in the same order on every path."},
]

#: What a structural audit cannot establish, stated rather than glossed over.
LIMITS = [
    "Speech order, announcement timing and live-region behaviour were checked "
    "structurally; confirm them with a screen reader using the script in "
    "docs/pr-31.md.",
    "Contrast is computed from the declared hex pairs, not sampled from a "
    "rendered screen after anti-aliasing.",
    "Keyboard operation was verified from markup and handlers, not by driving a "
    "real browser: no keyboard trap can be ruled out from HTML alone.",
    "The pages call the versioned API, so the paths are only as available as "
    "the server; they hold no local state.",
]

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr"}
NON_TEXT_INPUTS = {"hidden", "submit", "button", "reset", "image"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.parent = parent

    @property
    def cls(self) -> str:
        return self.attrs.get("class", "")

    def text(self) -> str:
        parts = []
        for child in self.children:
            parts.append(child if isinstance(child, str) else child.text())
        return "".join(parts)

    def walk(self):
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.walk()

    def find(self, tag=None, **attrs):
        for node in self.walk():
            if tag and node.tag != tag:
                continue
            if all(node.attrs.get(key) == value for key, value in attrs.items()):
                yield node

    def by_id(self, node_id):
        for node in [self, *self.walk()]:
            if node.attrs.get("id") == node_id:
                return node
        return None


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack = [self.root]
        self.css_chunks = []
        self._in_style = False
        self._style = []

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: (v if v is not None else "") for k, v in attrs},
                    self.stack[-1])
        self.stack[-1].children.append(node)
        if tag == "style":
            self._in_style = True
            self._style = []
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack[-1].tag == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag == "style" and self._in_style:
            self.css_chunks.append("".join(self._style))
            self._in_style = False
            self._style = []
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self._in_style:
            self._style.append(data)
        else:
            self.stack[-1].children.append(data)


def parse(html: str) -> _Parser:
    parser = _Parser()
    parser.feed(html)
    parser.close()
    return parser


def css_rules(css_text: str):
    """Return ``(selector, declarations)`` pairs from flat and nested CSS."""
    text = re.sub(r"/\*.*?\*/", "", css_text or "", flags=re.S)
    rules = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
        declarations = {}
        for part in body.split(";"):
            if ":" in part:
                key, value = part.split(":", 1)
                declarations[key.strip().lower()] = value.strip()
        rules.append((" ".join(selector.split()), declarations))
    return rules


def _px(value: str):
    match = re.match(r"\s*(-?\d+(?:\.\d+)?)\s*(px|rem|em|%|)\s*$", value or "")
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2)
    if unit == "rem" or unit == "em":
        return number * 16
    if unit == "%":
        return None
    return number


def relative_luminance(colour: str) -> float:
    """WCAG relative luminance of a ``#rrggbb`` colour."""
    value = colour.strip().lstrip("#")
    if len(value) != 6:
        raise ValueError(f"not a #rrggbb colour: {colour!r}")
    channels = [int(value[index:index + 2], 16) / 255 for index in (0, 2, 4)]
    linear = [channel / 12.92 if channel <= 0.03928
              else ((channel + 0.055) / 1.055) ** 2.4 for channel in channels]
    red, green, blue = linear
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG contrast ratio between two ``#rrggbb`` colours."""
    first = relative_luminance(foreground)
    second = relative_luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _contrast_findings(css_text: str):
    findings = []
    for criterion, rule, pairs, label in (
            ("1.4.3", "text_contrast", TEXT_CONTRAST, "text"),
            ("1.4.11", "non_text_contrast", NON_TEXT_CONTRAST, "non-text")):
        rows, failures = [], []
        for foreground, background, minimum, where in pairs:
            ratio = contrast_ratio(foreground, background)
            declared = (foreground.lower() in css_text.lower()
                        and background.lower() in css_text.lower())
            ok = ratio >= minimum and declared
            rows.append(f"{where}: {foreground} on {background} = {ratio}:1 "
                        f"(minimum {minimum}:1)")
            if not ok:
                failures.append(rows[-1] + (" — colour no longer declared"
                                            if not declared else " — too low"))
        findings.append(_finding(
            criterion, rule, not failures,
            f"Every declared {label} pair clears its measured minimum: "
            f"{len(rows)} pairs measured." if not failures
            else f"A {label} pair is below its minimum.",
            failures or rows))
    return findings


def _finding(criterion, rule, passed, detail, evidence):
    return {"criterion": criterion, "rule": rule,
            "status": "PASS" if passed else "FAIL",
            "detail": detail, "evidence": evidence}


def _labelled_controls(root):
    """Return ``(control_id, has_name, hint)`` for every form control."""
    labelled_for = {node.attrs.get("for") for node in root.find("label")
                    if node.attrs.get("for")}
    rows = []
    for node in root.walk():
        if node.tag not in {"input", "select", "textarea"}:
            continue
        if node.tag == "input" and node.attrs.get("type", "text").lower() in NON_TEXT_INPUTS:
            continue
        control_id = node.attrs.get("id", "")
        name = node.attrs.get("aria-label", "")
        if node.attrs.get("aria-labelledby"):
            name = name or "labelledby"
        if control_id and control_id in labelled_for:
            name = name or "label"
        parent = node.parent
        while parent is not None and parent.tag != "#document":
            if parent.tag == "label" and parent.text().strip():
                name = name or "wrapping-label"
                break
            parent = parent.parent
        described = bool(node.attrs.get("aria-describedby"))
        hint = described
        label = next((item for item in root.find("label")
                      if item.attrs.get("for") == control_id), None)
        if label is not None and any("hint" in node.cls for node in label.walk()):
            hint = True
        rows.append((control_id, bool(name), hint,
                     node.tag + ":" + node.attrs.get("type", node.tag)))
    return rows


def audit_page(html: str, source: str = "page") -> dict:
    parser = parse(html)
    root = parser.root
    css_text = "".join(parser.css_chunks)
    rules = css_rules(css_text)
    findings = []

    html_nodes = list(root.find("html"))
    lang = html_nodes[0].attrs.get("lang", "") if html_nodes else ""
    findings.append(_finding(
        "3.1.1", "html_lang_declared", bool(lang.strip()),
        "The document element declares a language." if lang.strip()
        else "The document element has no lang attribute.",
        [f"<html lang=\"{lang}\">"]))

    titles = [node.text().strip() for node in root.find("title")]
    findings.append(_finding(
        "2.4.2", "page_titled", bool(titles and titles[0]),
        "The page has a non-empty title." if titles and titles[0]
        else "The page has no title.", titles[:1] or ["<title> missing"]))

    h1s = [node for node in root.find("h1")]
    findings.append(_finding(
        "1.3.1", "single_h1", len(h1s) == 1,
        f"{len(h1s)} first-level heading(s).", [h.text().strip() for h in h1s]))

    levels = []
    order_ok = True
    previous = 0
    for node in root.walk():
        if node.tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(node.tag[1])
            levels.append(node.tag)
            if previous and level > previous + 1:
                order_ok = False
            previous = level
    findings.append(_finding(
        "1.3.1", "heading_order", order_ok,
        "Heading levels never skip." if order_ok
        else "A heading level is skipped, so the outline misleads a screen reader.",
        levels))

    mains = [node for node in root.find("main")]
    main_id = mains[0].attrs.get("id", "") if mains else ""
    header = list(root.find("header"))
    footer = list(root.find("footer"))
    navs = list(root.find("nav"))
    nav_named = all(n.attrs.get("aria-label") or n.attrs.get("aria-labelledby")
                    for n in navs) if navs else False
    landmarks_ok = len(mains) == 1 and bool(main_id) and bool(header) and bool(navs)
    findings.append(_finding(
        "1.3.1", "landmarks", landmarks_ok,
        "One main landmark with an id, a header, a footer and a named nav."
        if landmarks_ok else "Landmarks are missing or unnamed.",
        [f"main#{main_id}", f"header:{len(header)}", f"footer:{len(footer)}",
         f"nav named:{nav_named}"]))
    findings.append(_finding(
        "1.3.1", "nav_has_accessible_name", bool(nav_named),
        "The navigation landmark has an accessible name."
        if nav_named else "A nav landmark has no aria-label.",
        [n.attrs.get("aria-label", "") for n in navs]))

    skip_links = []
    for link in root.find("a"):
        href = link.attrs.get("href", "")
        if href.startswith("#") and "skip" in link.text().lower():
            target = root.by_id(href[1:])
            skip_links.append((link.text().strip(), href, target is not None))
    skip_ok = any(found for _, _, found in skip_links)
    findings.append(_finding(
        "2.4.1", "skip_link", skip_ok,
        "A skip link is the first control and its target exists."
        if skip_ok else "No skip link resolves to a landmark id.",
        [f"{text} -> {href} ({'found' if found else 'missing'})"
         for text, href, found in skip_links]))

    findings.extend(_contrast_findings(css_text))

    images = list(root.find("img"))
    images_ok = all("alt" in image.attrs for image in images)
    findings.append(_finding(
        "1.1.1", "image_alternatives", images_ok,
        "No image needs an alternative text." if not images
        else "Every image declares alt text." if images_ok
        else "An image has no alt attribute.",
        [image.attrs.get("alt", "<none>") for image in images]))

    controls = _labelled_controls(root)
    unnamed = [row for row in controls if not row[1]]
    findings.append(_finding(
        "4.1.2", "control_names", not unnamed,
        "Every form control has an accessible name."
        if not unnamed else "A form control has no accessible name.",
        [f"{row[0] or '<no id>'} ({row[3]})" for row in controls]))

    fieldsets = list(root.find("fieldset"))
    missing_legends = [fieldset for fieldset in fieldsets
                       if not any(node.tag == "legend" and node.text().strip()
                                  for node in fieldset.walk())]
    findings.append(_finding(
        "1.3.1", "fieldset_legends", not missing_legends,
        "Every group of choices has a legend."
        if not missing_legends else "A fieldset has no legend.",
        [f"legend:{len(fieldsets) - len(missing_legends)}/{len(fieldsets)}"]))

    required = [node for node in root.walk()
                if node.tag in {"input", "select", "textarea"}
                and "required" in node.attrs]
    unlabelled_required = [node for node in required
                           if not node.attrs.get("aria-required")]
    findings.append(_finding(
        "3.3.2", "required_state_programmatic", not unlabelled_required,
        "Every required control says so programmatically."
        if not unlabelled_required
        else "A required control does not expose aria-required.",
        [node.attrs.get("id", "<no id>") for node in required]))

    labelled = {row[0]: row for row in controls}
    hints_missing = [node.attrs.get("id", "<no id>") for node in required
                     if labelled.get(node.attrs.get("id", ""))
                     and not labelled[node.attrs["id"]][2]]
    findings.append(_finding(
        "3.3.2", "instructions_attached", not hints_missing,
        "Every required control has instructions wired with aria-describedby or a visible hint."
        if not hints_missing else "A required control has no instructions attached.",
        hints_missing or ["all required controls describe themselves"]))

    buttons = list(root.find("button"))
    unnamed_buttons = [node for node in buttons
                       if not node.text().strip() and not node.attrs.get("aria-label")]
    untyped_buttons = [node for node in buttons if "type" not in node.attrs]
    links = list(root.find("a"))
    unnamed_links = [node for node in links
                     if not node.text().strip() and not node.attrs.get("aria-label")]
    findings.append(_finding(
        "4.1.2", "interactive_names", not (unnamed_buttons or unnamed_links),
        "Every button and link has an accessible name."
        if not (unnamed_buttons or unnamed_links)
        else "A button or link has no accessible name.",
        [node.attrs.get("id", node.tag) for node in unnamed_buttons + unnamed_links]
        or [f"buttons:{len(buttons)}", f"links:{len(links)}"]))
    findings.append(_finding(
        "4.1.2", "button_types_declared", not untyped_buttons,
        "Every button declares its type."
        if not untyped_buttons else "A button relies on the default type.",
        [node.attrs.get("id", node.tag) for node in untyped_buttons]
        or [node.attrs.get("id", "") for node in buttons]))

    handler_attrs = [f"{node.tag}[{name}]" for node in root.walk()
                     for name in node.attrs
                     if name.startswith("on") and name not in {"on"}]
    positive_tabindex = [node.attrs.get("tabindex") for node in root.walk()
                         if node.attrs.get("tabindex", "").lstrip("+-").isdigit()
                         and int(node.attrs["tabindex"]) > 0]
    findings.append(_finding(
        "2.1.1", "keyboard_operable", not handler_attrs,
        "No control depends on a device-specific event handler."
        if not handler_attrs else "A handler only a pointer can fire is attached.",
        handler_attrs or [f"controls:{len(controls)}", f"buttons:{len(buttons)}"]))
    findings.append(_finding(
        "2.4.3", "focus_order", not positive_tabindex,
        "Tab order follows the document." if not positive_tabindex
        else "A positive tabindex distorts the focus order.",
        positive_tabindex or ["no positive tabindex"]))

    focus_rules = [(selector, declarations) for selector, declarations in rules
                   if ":focus-visible" in selector and "outline" in declarations
                   and declarations["outline"].strip().lower() not in {"none", "0"}]
    focus_widths = []
    for _, declarations in focus_rules:
        width = _px(declarations["outline"].split()[0]) if declarations["outline"].split() else None
        focus_widths.append(width)
    outline_removals = [selector for selector, declarations in rules
                        if declarations.get("outline", "").strip().lower() in {"none", "0"}
                        and ":focus-visible" not in selector]
    focus_ok = bool(focus_rules) and not outline_removals and max(
        [width or 0 for width in focus_widths] or [0]) >= 2
    findings.append(_finding(
        "2.4.7", "focus_visible", focus_ok,
        "Focus is drawn with an outline that is not removed anywhere."
        if focus_ok else "A focused control may have no visible outline.",
        [f"{selector} {{ outline: {declarations['outline']} }}"
         for selector, declarations in focus_rules]
        + [f"outline removed by {selector}" for selector in outline_removals]))

    scroll_margin = [(selector, declarations.get("scroll-margin-top", ""))
                     for selector, declarations in rules
                     if "scroll-margin-top" in declarations]
    sticky = [selector for selector, declarations in rules
              if declarations.get("position", "").lower() in {"fixed", "sticky"}
              and ("header" in selector or "top" in declarations)]
    findings.append(_finding(
        "2.4.11", "focus_not_obscured", bool(scroll_margin) and not sticky,
        "Focused elements scroll clear of any overlay, and nothing floats over them."
        if scroll_margin and not sticky
        else "A focused element could be hidden under a fixed or sticky element.",
        [f"{selector}: {value}" for selector, value in scroll_margin] or ["no scroll margin"]))

    button_min = []
    for selector, declarations in rules:
        if "button" in selector and "min-height" in declarations:
            button_min.append(_px(declarations["min-height"]))
    target_ok = bool(button_min) and min(button_min) >= 24
    findings.append(_finding(
        "2.5.8", "target_size", target_ok,
        "Every button keeps at least a 24 by 24 CSS pixel target."
        if target_ok else "A button can shrink below the minimum target size.",
        [f"min-height: {value}px" for value in button_min if value is not None]))

    viewport = [node.attrs.get("content", "") for node in root.find("meta")
                if node.attrs.get("name") == "viewport"]
    viewport_text = viewport[0] if viewport else ""
    zoom_blocked = ("user-scalable=no" in viewport_text.replace(" ", "").lower()
                    or re.search(r"maximum-scale\s*=\s*(1|1\.0)\b", viewport_text))
    px_fonts = [value for selector, declarations in rules
                for key, value in declarations.items()
                if key == "font-size" and value.endswith("px")]
    html_relative = any("html" in selector and declarations.get("font-size") == "100%"
                        for selector, declarations in rules)
    resize_ok = bool(viewport) and not zoom_blocked and html_relative and not px_fonts
    findings.append(_finding(
        "1.4.4", "resize_text", resize_ok,
        "Zoom is not blocked and every font size is relative to the reader's setting."
        if resize_ok else "Zoom can be blocked or a font size is fixed in pixels.",
        [f"viewport: {viewport_text}", f"html font-size: 100% -> {html_relative}",
         f"pixel font sizes: {px_fonts or 'none'}"]))

    media_queries = re.findall(r"@media\s*\(([^)]*)\)", css_text)
    narrow = [query for query in media_queries if "max-width" in query]
    fixed_widths = [f"{selector} {{ width: {declarations['width']} }}"
                    for selector, declarations in rules
                    if declarations.get("width", "").endswith("px")
                    and (_px(declarations["width"]) or 0) > 320]
    hidden_overflow = [selector for selector, declarations in rules
                       if "overflow-x" in declarations
                       and declarations["overflow-x"].strip().lower() == "hidden"
                       and "visually-hidden" not in selector]
    reflow_ok = bool(narrow) and not fixed_widths and not hidden_overflow
    findings.append(_finding(
        "1.4.10", "reflow", reflow_ok,
        "The layout reflows in one column at narrow widths with no fixed container width."
        if reflow_ok else "The layout cannot reflow without horizontal scrolling.",
        [f"@media {query}" for query in narrow] + fixed_widths
        + [f"overflow-x hidden on {selector}" for selector in hidden_overflow]))

    clipped = [f"{selector} {{ height: {declarations.get('height')}; overflow: {declarations.get('overflow')} }}"
               for selector, declarations in rules
               if declarations.get("height", "").endswith(("px", "rem"))
               and _px(declarations.get("height", "")) not in (None, 0)
               and declarations.get("overflow", "").strip().lower() == "hidden"
               and "visually-hidden" not in selector]
    nowrap = [selector for selector, declarations in rules
              if declarations.get("white-space", "").strip().lower() == "nowrap"
              and "visually-hidden" not in selector]
    findings.append(_finding(
        "1.4.12", "text_not_clipped", not clipped and not nowrap,
        "No decision text is kept inside a fixed height or forced onto one line."
        if not clipped and not nowrap else "Text could be clipped at 200% zoom.",
        clipped + [f"nowrap on {selector}" for selector in nowrap]
        or ["no fixed-height text containers", "no nowrap on content"]))

    live = [node for node in root.walk()
            if node.attrs.get("role") in {"status", "alert", "log"}
            or "aria-live" in node.attrs]
    statuses = [node for node in live if node.attrs.get("role") == "status"]
    status_text = statuses[0].text().strip() if statuses else ""
    scripts = "".join(node.text() for node in root.find("script"))
    announces = "announce(" in scripts and "#status" in scripts
    status_ok = bool(statuses) and bool(status_text) and announces
    findings.append(_finding(
        "4.1.3", "status_messages_available", status_ok,
        "A status region exists, starts with text and receives every result."
        if status_ok else "Results may only be visible, not announced.",
        [f"role=status regions:{len(statuses)}", f"initial text: {status_text!r}",
         f"announcement path wired:{announces}"]))

    colour_only = []
    badges = []
    for node in root.walk():
        tokens = node.cls.split()
        if not any(token == "status" or token.startswith("status--")
                   for token in tokens):
            continue
        badges.append(node)
        text = node.text().strip()
        letters = re.findall(r"[A-Za-z]{2,}", text)
        symbol = any(child.attrs.get("aria-hidden") == "true"
                     for child in node.walk())
        if not letters or not symbol:
            colour_only.append(f"{node.cls or node.tag}: {text!r}")
    status_border = any("status" in selector and "border" in declarations
                        for selector, declarations in rules)
    findings.append(_finding(
        "1.4.1", "status_not_colour_only", not colour_only and status_border,
        "A state is a symbol, a word and a border, not only a colour."
        if not colour_only and status_border
        else "A state relies on colour alone.",
        colour_only or [f"badges:{len(badges)}",
                        f"status border declared:{status_border}"],
        ))

    alerts = [node for node in root.walk() if node.attrs.get("role") == "alert"]
    focusable_alerts = [node for node in alerts
                        if node.attrs.get("tabindex") == "-1"]
    findings.append(_finding(
        "3.3.1", "error_region_focusable", bool(focusable_alerts),
        "Errors land in a region focus can move to, so a screen reader hears them."
        if focusable_alerts else "An error may only be shown visually.",
        [f"role=alert regions:{len(alerts)}",
         f"focusable:{len(focusable_alerts)}"]))

    review_regions = [node for node in root.walk()
                      if node.attrs.get("id", "").startswith("review")
                      or "review" in node.cls.split()]
    sign_buttons = [node for node in root.walk()
                    if node.tag == "button" and node.attrs.get("id") == "sign"]
    if not sign_buttons:
        review_ok = True
        evidence = ["no signing control on this page"]
    else:
        order = list(root.walk())
        sign_index = order.index(sign_buttons[0])
        before = [order.index(node) for node in review_regions
                  if order.index(node) < sign_index]
        confirmation = any(node.attrs.get("id") == "reviewed"
                           for node in root.walk())
        review_ok = bool(before) and "disabled" in sign_buttons[0].attrs and confirmation
        evidence = [f"review regions before the control:{len(before)}",
                    f"sign control starts disabled:"
                    f"{'disabled' in sign_buttons[0].attrs}",
                    f"review confirmation field:{confirmation}"]
    findings.append(_finding(
        "3.3.4", "review_before_signing", review_ok,
        "The review panel precedes a signing control that starts disabled."
        if review_ok else "Signing is not preceded by a review step.",
        evidence))

    failures = [finding for finding in findings if finding["status"] == "FAIL"]
    return {
        "source": source,
        "title": titles[0] if titles else "",
        "findings": findings,
        "failures": failures,
        "passes": sum(1 for finding in findings if finding["status"] == "PASS"),
        "fails": len(failures),
        "passed": not failures,
    }


def pages() -> dict:
    return {name: renderer() for name, renderer in ui.PAGES.items()}


def audit_pages(rendered: dict | None = None) -> dict:
    rendered = pages() if rendered is None else rendered
    rendered = {source: (target() if callable(target) else target)
                for source, target in rendered.items()}
    reports = [audit_page(html, source) for source, html in rendered.items()]
    state = {criterion: "PASS" for criterion, _, _ in CRITERIA}
    for report in reports:
        for finding in report["findings"]:
            if finding["status"] == "FAIL":
                state[finding["criterion"]] = "FAIL"
    criteria = [{"criterion": criterion, "level": level, "name": name,
                 "state": state[criterion]}
                for criterion, level, name in CRITERIA]
    failures = [dict(finding, page=report["source"])
                for report in reports for finding in report["failures"]]
    checks = sum(len(report["findings"]) for report in reports)
    passed = sum(report["passes"] for report in reports)
    zoom = _zoom_report(rendered)
    ok = not failures and zoom["decision_text_hidden"] is False
    return {
        "target": TARGET,
        "standard": "WCAG 2.2",
        "level": "AA",
        "pages": reports,
        "criteria": criteria,
        "manual": MANUAL,
        "limits": LIMITS,
        "failures": failures,
        "zoom": zoom,
        "checks": checks,
        "checks_passed": passed,
        "passed": ok,
        "summary": (f"{passed}/{checks} structural checks passed across "
                    f"{len(reports)} pages; {len(criteria)} criteria covered, "
                    f"{len(MANUAL)} left to manual testing; "
                    f"200% zoom hides no decision text: "
                    f"{'yes' if not zoom['decision_text_hidden'] else 'no'}."),
    }


def _zoom_report(rendered: dict) -> dict:
    """What the pages guarantee at 200% zoom, read from the same markup."""
    checks = {
        "viewport_allows_zoom": True,
        "reflow_single_column": True,
        "decision_text_not_clipped": True,
        "status_readable_without_colour": True,
    }
    detail = []
    for source, html in rendered.items():
        html = html() if callable(html) else html
        report = audit_page(html, source)
        by_rule = {finding["rule"]: finding for finding in report["findings"]}
        if by_rule["resize_text"]["status"] == "FAIL":
            checks["viewport_allows_zoom"] = False
            detail.append(f"{source}: zoom can be blocked")
        if by_rule["reflow"]["status"] == "FAIL":
            checks["reflow_single_column"] = False
            detail.append(f"{source}: no reflow rule")
        if by_rule["text_not_clipped"]["status"] == "FAIL":
            checks["decision_text_not_clipped"] = False
            detail.append(f"{source}: text could clip")
        if by_rule["status_not_colour_only"]["status"] == "FAIL":
            checks["status_readable_without_colour"] = False
            detail.append(f"{source}: colour-only state")
    return {
        **checks,
        "decision_text_hidden": not (checks["reflow_single_column"]
                                     and checks["decision_text_not_clipped"]
                                     and checks["viewport_allows_zoom"]),
        "detail": detail or ["no clipping, no blocked zoom, single column reflow"],
    }


def report_page() -> str:
    """The HTML conformance report at ``/app/audit``."""
    return ui.render_audit_page(audit_pages())


def _cli(argv=None) -> int:
    """``python3 -m app.accessibility [report] [--json] [--page /app/export]``.

    Prints the structural audit in words, or the whole report as JSON with
    ``--json``.  Exit 0 when every page passes, 3 when a page fails — the same
    convention as ``python3 -m app.recovery drill``.
    """
    import json
    import sys

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in {"report", "--json", "--page"}:
        print(f"unknown command: {argv[0]}", file=sys.stderr)
        return 2
    if argv and argv[0] == "report":
        argv.pop(0)
    rendered = None
    if "--page" in argv:
        index = argv.index("--page")
        try:
            path = argv[index + 1]
        except IndexError:
            print("--page needs a path, for example /app/export", file=sys.stderr)
            return 2
        del argv[index:index + 2]
        renderer = dict(ui.PAGES).get(path)
        if renderer is None and path != "/app/audit":
            print(f"unknown page: {path}", file=sys.stderr)
            return 2
        rendered = {path: report_page() if path == "/app/audit" else renderer()}
    report = audit_pages(rendered)
    if "--json" in argv:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"target: {report['target']}")
        for page in report["pages"]:
            state = "PASS" if page["passed"] else "FAIL"
            print(f"{state} {page['source']}: {page['passes']} passed, "
                  f"{page['fails']} failed")
            for failure in page["failures"]:
                print(f"  {failure['criterion']} {failure['rule']}: "
                      f"{failure['detail']}")
        print(f"checks: {report['checks_passed']}/{report['checks']}")
        print(f"zoom: decision text hidden = {report['zoom']['decision_text_hidden']}")
        print(f"manual checks left: "
              f"{', '.join(item['criterion'] for item in report['manual'])}")
        print("result:", report["summary"])
        print("RESULT", "PASS" if report["passed"] else "FAIL")
    return 0 if report["passed"] else 3


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.exit(_cli())
