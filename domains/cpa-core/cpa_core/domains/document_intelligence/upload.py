"""Persist the already-authorized resume input before the durable task exists."""

import logging
import os
import uuid


logger = logging.getLogger('cpa-agent.api.profile')
_RESUME_EXTENSIONS = frozenset({'pdf', 'docx', 'doc', 'txt', 'png', 'jpg', 'jpeg', 'bmp', 'webp', 'tiff', 'tif'})


class UnsupportedResumeFormat(ValueError):
    pass


def save_resume_upload(file, *, upload_root, student_id: str) -> str:
    """Raw bytes only. Identity, task creation and after-commit recovery stay with the host."""
    filename = file.filename
    extension = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'pdf'
    if extension not in _RESUME_EXTENSIONS:
        raise UnsupportedResumeFormat(
            f"不支持的文件格式: {extension}，仅支持 {', '.join(sorted(_RESUME_EXTENSIONS))}"
        )
    upload_dir = os.path.join(upload_root, student_id)
    destination = os.path.join(upload_dir, f"resume_{uuid.uuid4().hex[:8]}{os.path.splitext(filename)[1] or '.pdf'}")
    try:
        os.makedirs(upload_dir, exist_ok=True)
        file.save(destination)
    except OSError:
        try:
            os.remove(destination)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("简历上传残留清理失败: %s", exc)
        raise
    return destination
