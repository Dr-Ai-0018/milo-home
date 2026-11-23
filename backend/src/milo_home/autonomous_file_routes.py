"""Authorized activity file selection and byte delivery, without task foreign keys."""

from tempfile import TemporaryFile
from zipfile import ZIP_STORED, ZipFile

from .autonomous_files import read_sealed, select_files
from .autonomous_results import require_delivery
from .errors import ApiError
from .private_downloads import (
    DOWNLOAD_SLOTS,
    _download_headers,
    _DownloadStream,
    _release_archive,
    _SingleDownload,
)


def _recheck(database, user_id, attempt_id):
    with database.snapshot() as connection:
        require_delivery(connection, user_id, attempt_id)


def download_response(request, user_id, attempt_id, file_ids, *, archive):
    database = request.app.state.database
    store = request.app.state.autonomous_file_store
    items = select_files(database, user_id, attempt_id, file_ids)
    if not DOWNLOAD_SLOTS.acquire(blocking=False):
        raise ApiError(503, "activity_download_busy", "文件下载繁忙，请稍后再试。")
    output = None
    try:
        if not archive:
            (item,) = items
            data = read_sealed(store, attempt_id, item)
            _recheck(database, user_id, attempt_id)
            return _SingleDownload(
                data,
                media_type="application/octet-stream",
                headers=_download_headers(item["filename"], len(data)),
            )
        output = TemporaryFile(mode="w+b")
        with ZipFile(output, "w", compression=ZIP_STORED) as zipped:
            for item in items:
                zipped.writestr(item["filename"], read_sealed(store, attempt_id, item))
        size = output.tell()
        output.seek(0)
        _recheck(database, user_id, attempt_id)
        return _DownloadStream(output, size)
    except OSError as error:
        _release_archive(output)
        raise ApiError(503, "activity_download_busy", "文件暂时无法打包或读取。") from error
    except BaseException:
        _release_archive(output)
        raise
