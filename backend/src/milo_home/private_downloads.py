"""Bounded private file download responses shared by task and activity owners."""

from threading import BoundedSemaphore
from urllib.parse import quote

from starlette.responses import Response, StreamingResponse

DOWNLOAD_SLOTS = BoundedSemaphore(2)
CHUNK = 256 * 1024


def _download_headers(filename, size=None):
    headers = {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe="")}
    if size is not None:
        headers["Content-Length"] = str(size)
    return headers


def _chunks(file):
    while block := file.read(CHUNK):
        yield block


class _DownloadStream(StreamingResponse):
    def __init__(self, file, size):
        self.file = file
        super().__init__(
            _chunks(file),
            media_type="application/zip",
            headers=_download_headers("attachments.zip", size),
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            _release_archive(self.file)


class _SingleDownload(Response):
    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            DOWNLOAD_SLOTS.release()


def _release_archive(file):
    try:
        if file is not None:
            file.close()
    finally:
        DOWNLOAD_SLOTS.release()
