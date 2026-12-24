"""Small ZIP checks shared by the review-package, Review Delta and Timeline verifiers."""
from __future__ import annotations

import stat
import zipfile
import zlib

# Everything ZipFile.read() can raise for a damaged or unsupported member.
MEMBER_READ_ERRORS = (zipfile.BadZipFile, zlib.error, RuntimeError, KeyError, NotImplementedError, OSError, EOFError)


def is_directory_entry(info: zipfile.ZipInfo) -> bool:
    """True for a name ending in '/' and for the Unix or DOS directory attribute."""
    return info.is_dir() or stat.S_ISDIR(info.external_attr >> 16) or bool(info.external_attr & 0x10)
