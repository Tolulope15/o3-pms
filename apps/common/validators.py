from django.core.exceptions import ValidationError

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def validate_file_size(file) -> None:
    if file.size > MAX_UPLOAD_BYTES:
        raise ValidationError("File is too large. The maximum size is 10 MB.")
