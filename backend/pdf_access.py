"""Text-extraction permission of a PDF (owner decision 2026-12-12).

The owner approved using a PDF's text for ACCESSIBLE READING AND NARRATION
when the PDF explicitly permits accessibility extraction, even if ordinary
copying is prohibited — with strict limits: no copy/export/download/
redistribution of that text, and nothing is ever bypassed.

How the permission is read (verified against pypdf 7.2 and ISO 32000-2,
Table 22 "User access permissions"):

- bit 5  = ``UserAccessPermissions.EXTRACT`` (16): copy/extract text in general;
- bit 10 = ``UserAccessPermissions.EXTRACT_TEXT_AND_GRAPHICS`` (512): extract
  text and graphics in support of accessibility. Defined only for security
  handler revision >= 3 (``reader._encryption.revision``); for revision 2 the
  bit has no meaning and is ignored here.
- For AES-256 (revision 5/6) the /P value is trusted only if
  ``reader.are_permissions_valid`` is true (the /Perms integrity check).

Bit 5 is never read as accessibility permission and bit 10 is never read as
general copy permission. Only an EMPTY user password is tried — exactly what
any PDF viewer does to open the file; a PDF that asks for a password stays
closed.
"""
from __future__ import annotations

from typing import Any

OPEN = "open"                    # not encrypted
COPY = "copy"                    # encrypted, general extraction permitted (bit 5)
ACCESSIBILITY = "accessibility"  # only accessibility extraction permitted (bit 10, rev >= 3)
NONE = "none"                    # no extraction permitted (or permissions not trustworthy)
LOCKED = "locked"                # needs a password: nothing is read

TEXT_ALLOWED = (OPEN, COPY, ACCESSIBILITY)

NOTES = {
    OPEN: "",
    COPY: "",
    ACCESSIBILITY: ("this PDF permits text extraction only for accessibility, so its text is used for "
                    "reading and narration only (no copying or export)"),
    NONE: "this PDF does not permit text extraction (not even for accessibility), so only its page pictures "
          "were looked at",
    LOCKED: "password-protected PDF: nothing inside was read",
}


def text_access(reader: Any) -> str:
    """Decide for an open ``pypdf.PdfReader``; may call ``decrypt("")``."""
    from pypdf.constants import UserAccessPermissions as U

    if not reader.is_encrypted:
        return OPEN
    try:
        opened = reader.decrypt("")
    except Exception:  # noqa: BLE001 - unsupported/odd encryption: treat as locked
        return LOCKED
    if not opened:
        return LOCKED
    try:
        if reader.are_permissions_valid is False:  # tampered /P (AES-256 /Perms check failed)
            return NONE
        perms = int(reader.user_access_permissions or 0)
        revision = int(getattr(reader._encryption, "revision", 0) or 0)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return NONE
    if perms & int(U.EXTRACT):
        return COPY
    if revision >= 3 and perms & int(U.EXTRACT_TEXT_AND_GRAPHICS):
        return ACCESSIBILITY
    return NONE
