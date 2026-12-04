from django.core.exceptions import ValidationError

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def validate_file_size(file) -> None:
    if file.size > MAX_UPLOAD_BYTES:
        raise ValidationError("File is too large. The maximum size is 10 MB.")


# The first bytes of each file type we accept. Checks that a file really is what its name says.
_SIGNATURES = {
    ".pdf": (b"%PDF",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".docx": (b"PK\x03\x04",),
    ".doc": (b"\xd0\xcf\x11\xe0",),
}


def validate_file_signature(file) -> None:
    import os

    ext = os.path.splitext(getattr(file, "name", "") or "")[1].lower()
    expected = _SIGNATURES.get(ext)
    if not expected:
        return
    try:
        file.open("rb")
        head = file.read(8)
        file.seek(0)
    except (OSError, ValueError):
        return  # a stored file that is missing is reported where it is used, not here
    if not head.startswith(expected):
        raise ValidationError(f"This file is not a real {ext[1:].upper()} file.")
