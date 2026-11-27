"""Bounded, server-side resolution of explicit private document references."""
from __future__ import annotations

import re

MAX_DOCUMENTS = 5
MAX_PAGES = 5
EXT = r"(?:txt|md|pdf|docx)"
FILENAME = re.compile(
    r"""(?P<quote>["'`])(?P<quoted>(?:(?!(?P=quote))[^\r\n]){1,255}\."""
    + EXT + r""")(?P=quote)|"""
    r"""(?<![\w./\\'`"-])(?P<bare>[\w][\w.-]*\."""
    + EXT + r""")(?=$|[\s,;:!?)}\]"'`]|\.(?=$|\s))""",
    re.IGNORECASE,
)
FILE_HINT = re.compile(r"\." + EXT + r"\b", re.IGNORECASE)


class ScopeUnavailable(ValueError):
    pass


def requested_filenames(question: str) -> tuple[str, ...]:
    matches = list(FILENAME.finditer(question))
    for hint in FILE_HINT.finditer(question):
        if not any(m.start() <= hint.start() and hint.end() <= m.end() for m in matches):
            raise ScopeUnavailable("Document reference unavailable.")
    names = []
    for match in matches:
        name = match.group("quoted") or match.group("bare")
        if (len(name) > 255 or name != name.strip() or name.startswith(".")
                or any(c in name for c in '/\\:*?"<>|')
                or any(not c.isprintable() for c in name)):
            raise ScopeUnavailable("Document reference unavailable.")
        key = name.casefold()
        if key not in names:
            names.append(key)
    if len(names) > MAX_DOCUMENTS:
        raise ScopeUnavailable("Too many requested documents.")
    return tuple(names)


def resolve_scope(question, user, repository, cancellation=None):
    from ingestion.lifecycle import require_retrieval_eligible
    names = requested_filenames(question)
    if not names:
        return ()
    if repository is None:
        raise ScopeUnavailable("Document scope unavailable.")
    context = user.principal.access_context
    found = {name: set() for name in names}
    cursor = None
    seen = set()
    for _ in range(MAX_PAGES):
        if cancellation is not None and cancellation.is_set():
            raise ScopeUnavailable("Research cancelled.")
        page = repository.list_documents(context=context, limit=20, cursor=cursor)
        for item in page["documents"]:
            filename = item.get("filename")
            if not isinstance(filename, str):
                continue
            key = filename.casefold()
            # Do not accidentally resolve a suffix of a known spaced filename.
            if " " in key and key not in found and key in question.casefold():
                if any(key.endswith(" " + name) for name in names):
                    raise ScopeUnavailable("Quote filenames containing spaces.")
            if key not in found or item.get("state") != "authorized":
                continue
            doc_id = item["document_id"]
            owned = repository.get_owned_access_record(context=context, document_id=doc_id)
            if owned is None:
                raise ScopeUnavailable("Document unavailable.")
            record = require_retrieval_eligible(owned[0], user)
            if (record.document_id != doc_id or not record.filename
                    or record.filename.casefold() != key):
                raise ScopeUnavailable("Document unavailable.")
            found[key].add(doc_id)
        cursor = page.get("next_cursor")
        if cursor is None:
            break
        if not isinstance(cursor, str) or cursor in seen:
            raise ScopeUnavailable("Document scope unavailable.")
        seen.add(cursor)
    else:
        raise ScopeUnavailable("Document scope limit reached.")
    if any(len(ids) != 1 for ids in found.values()):
        raise ScopeUnavailable("Requested document unavailable or ambiguous.")
    return tuple(next(iter(found[name])) for name in names)
