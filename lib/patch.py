"""
Patch/splice logic for the tagged-markdown mind-map outline.

This is what makes "targeted refine, not full regeneration" (architecture
doc §7) actually true rather than just requested in a prompt: the Architect
Agent is only ever handed one branch's new subtree, and this module is what
finds that branch in the full outline and replaces exactly that span --
nothing else in the document is touched, byte for byte.

Also implements the validation half of the Class A error-recovery policy
(§9.1): before a patch is applied, the incoming subtree is checked for
well-formedness, so a malformed Architect output can be caught and retried
with feedback instead of corrupting the stored map.
"""

import re

HEADING_RE = re.compile(r'^(#{1,4})\s+(.*)$')


def _plain_label(raw_heading_text):
    """
    Strip HTML tags and the italic 'flagged: ...' sub-line marker from a
    heading's text, to get a plain label usable for matching
    ("Venue & Date" regardless of whether it's currently flagged or settled).
    """
    text = raw_heading_text
    text = re.sub(r'<br\s*/?>.*', '', text)          # drop everything from <br/> on (the reason line)
    text = re.sub(r'<[^>]+>', '', text).strip()       # strip remaining HTML tags
    text = text.replace('&amp;', '&').replace('&#39;', "'")
    return text.strip()


def parse_outline(text):
    """
    Returns a list of {level, raw_line, label, line_no} for every heading in
    the document, in order. line_no is 0-indexed into text.splitlines().
    """
    nodes = []
    for i, line in enumerate(text.splitlines()):
        m = HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            raw = m.group(2)
            nodes.append({
                "level": level,
                "raw_line": line,
                "label": _plain_label(raw),
                "line_no": i,
            })
    return nodes


def validate_outline(text, expect_min_level=1, expect_max_level=4):
    """
    Class A error-recovery check: is this a well-formed tagged outline?
    Returns (is_valid: bool, error_message: str | None).
    Rules checked (deliberately simple -- this is a lint, not a full parser):
      - at least one heading exists
      - heading levels never jump by more than 1 (e.g. '#' directly to '###')
      - heading levels stay within the level cap from the depth heuristic
      - no two headings at the same level have the exact same label (MECE proxy)
    """
    nodes = parse_outline(text)
    if not nodes:
        return False, "no headings found in outline"

    prev_level = None
    seen_labels_by_level = {}
    for n in nodes:
        lvl = n["level"]
        if lvl < expect_min_level or lvl > expect_max_level:
            return False, f"heading level {lvl} outside allowed range ({expect_min_level}-{expect_max_level}): '{n['label']}'"
        if prev_level is not None and lvl > prev_level + 1:
            return False, f"heading level jumps from {prev_level} to {lvl} at '{n['label']}' -- skipped a level"
        seen_labels_by_level.setdefault(lvl, set())
        if n["label"] in seen_labels_by_level[lvl]:
            return False, f"duplicate sibling label '{n['label']}' at level {lvl}"
        seen_labels_by_level[lvl].add(n["label"])
        prev_level = lvl

    return True, None


def find_branch_span(text, label):
    """
    Find the line range [start, end) covering a branch's heading and all of
    its descendant content, matched by plain label. Returns (start, end,
    heading_level) or None if not found.
    """
    lines = text.splitlines()
    nodes = parse_outline(text)
    for idx, n in enumerate(nodes):
        if n["label"] == label:
            start = n["line_no"]
            level = n["level"]
            # the branch ends where the next heading at level <= this one begins
            end = len(lines)
            for later in nodes[idx + 1:]:
                if later["level"] <= level:
                    end = later["line_no"]
                    break
            return start, end, level
    return None


def splice_branch(text, label, new_subtree_text):
    """
    Replace the branch matched by `label` (heading + all its current
    descendants) with `new_subtree_text` (the Architect's refine-pass output
    for that branch only). Everything outside that span is byte-for-byte
    unchanged -- this is the guarantee behind "untouched branches cannot
    drift between passes" (architecture doc §7).

    A blank/empty `new_subtree_text` (or None) means DELETE the branch
    entirely -- the whole span is removed and nothing replaces it. This is
    the one case where "at least one heading in the replacement" doesn't
    apply, by design: there's nothing to validate about an intentionally
    empty replacement. See `delete_branch` for the more readable call site.

    Whatever the outcome (replace or delete), the FULL resulting document is
    re-validated afterward, not just the inserted subtree -- this catches
    seam problems a subtree-only check would miss (e.g. a deletion that
    leaves the document with no headings at all, or a replacement that
    creates a duplicate-sibling collision with a neighbor it now sits next
    to).

    Raises ValueError if the branch isn't found, if a non-empty
    new_subtree_text doesn't validate as well-formed on its own, or if the
    patched document as a whole fails validation.
    """
    span = find_branch_span(text, label)
    if span is None:
        raise ValueError(f"branch '{label}' not found in outline -- nothing to patch")
    start, end, _level = span

    is_deletion = new_subtree_text is None or new_subtree_text.strip() == ""

    if not is_deletion:
        is_valid, err = validate_outline(new_subtree_text)
        if not is_valid:
            raise ValueError(f"replacement subtree for '{label}' is malformed: {err}")

    lines = text.splitlines()
    new_lines = [] if is_deletion else new_subtree_text.rstrip("\n").splitlines()
    patched = lines[:start] + new_lines + lines[end:]
    patched_text = "\n".join(patched) + "\n"

    is_valid, err = validate_outline(patched_text)
    if not is_valid:
        action = "deleting" if is_deletion else "patching"
        raise ValueError(f"{action} '{label}' leaves the outline malformed: {err}")

    return patched_text


def delete_branch(text, label):
    """
    Remove a branch (heading + all descendants) entirely. Thin, readable
    wrapper around splice_branch's deletion case -- this is what the
    user-initiated "delete this branch" edit action calls (see
    orchestrator.request_user_edit).
    """
    return splice_branch(text, label, "")


def unflag_heading(raw_heading_text, plain_label):
    """
    Convert a flagged heading's raw text back to a plain settled heading,
    used when the Architect finalizes an expansion (the flag is resolved,
    so the tag comes off).
    """
    return plain_label
