"""Chat: the errors a chat action can end with, and the checks on an uploaded file.

A file is accepted by what it is, not by what its name says: the first bytes must be a JPG, a PNG, a PDF, a Word or
an Excel file, and the name's ending must agree. A file with macros is refused. When a virus scanner (ClamAV) is
installed on the server every file goes through it before it is saved.
"""
import io
import os
import re
import shutil
import subprocess
import zipfile

MAX_TEXT = 1000
MAX_FILES = 5
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PER_MINUTE = 20
POLL_SECONDS = 10  # a side that asked for the chat in the last seconds is looking at it

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
KINDS = {  # ending -> mimetype
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class ChatError(Exception):
    """``status`` is the HTTP code the API answers with; ``code`` is the stable word the apps read."""

    def __init__(self, status, code, message, fields=None, extra=None):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.fields, self.extra = fields or {}, extra or {}


def clean_name(name):
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    name = re.sub(r"[\x00-\x1f\"<>|:*?]", "", name)
    return name[:100] or "file"


def _sniff(ending, data):
    """The ending the content really is, or None."""
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:5] == b"%PDF-":
        return ".pdf"
    if data[:8] == OLE:  # old Word and Excel share the container; the ending tells which
        if "VBA".encode("utf-16-le") in data or b"_VBA_PROJECT" in data:  # macros
            return None
        return ending if ending in (".doc", ".xls") else None
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
                if len(names) > 3000 or sum(info.file_size for info in archive.infolist()) > 300 * 1024 * 1024:
                    return None
        except zipfile.BadZipFile:
            return None
        if any(name.lower().endswith(("vbaproject.bin", ".exe", ".dll", ".js")) for name in names):
            return None
        if any(name.startswith("word/") for name in names):
            return ".docx"
        if any(name.startswith("xl/") for name in names):
            return ".xlsx"
    return None


def scanner():
    """The virus scanner command of the server, or None when there is none."""
    for binary in ("clamdscan", "clamscan"):
        found = shutil.which(binary)
        if found:
            return [found, "--no-summary", "--stream", "-"] if binary == "clamdscan" else [found, "--no-summary", "-"]
    return None


def scan(data):
    """Raise ``ChatError`` when the scanner finds a virus, or cannot tell. No scanner: nothing to do."""
    command = scanner()
    if not command:
        return
    try:
        result = subprocess.run(command, input=data, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        result = None
    if result is None or result.returncode != 0:  # infected (1) or the scanner failed (2): the file is not let in
        raise ChatError(422, "file_infected", "The file was rejected because it is not safe")


def inspect(filename, data):
    """``(name, mimetype)`` of an allowed file; ``ChatError`` (422) otherwise."""
    if len(data) > MAX_FILE_BYTES:
        raise ChatError(422, "file_too_big", "The file is larger than 10 MB")
    name = clean_name(filename)
    ending = os.path.splitext(name)[1].lower()
    kind = _sniff(".jpg" if ending == ".jpeg" else ending, data) if data else None
    wanted = ".jpg" if ending == ".jpeg" else ending
    if not kind or kind != wanted or wanted not in KINDS:
        raise ChatError(422, "file_type", "File type not allowed. Allowed: JPG, PNG, PDF, Word, Excel")
    scan(data)
    return name, KINDS[kind]
