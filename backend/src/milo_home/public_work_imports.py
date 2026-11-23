"""Register explicitly provided immutable asset bytes, independently of their source path."""

import hashlib
from pathlib import Path

from .errors import ApiError
from .public_asset_store import display_filename


def import_bytes(connection, store, work_id, item, data, now):
    if store is None:
        raise ValueError("Configure a public asset store before importing")
    filename = display_filename(item["filename"])
    selected = {
        "id": item["id"],
        "work_id": work_id,
        "filename": filename,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if any(selected[key] != item[key] for key in ("size_bytes", "sha256")):
        raise ValueError("Public copy differs from its exact selected bytes")
    for workspace in connection.execute("SELECT root_path FROM workspaces"):
        store.check_workspace(Path(workspace["root_path"]))
    previous = connection.execute(
        "SELECT * FROM public_work_assets WHERE id=?", (item["id"],)
    ).fetchone()
    if previous is not None and any(previous[key] != value for key, value in selected.items()):
        raise ApiError(409, "work_asset_changed", "该文件身份已封存不同内容，请使用新身份。")
    store.seal(work_id, selected, data)
    if previous is None:
        connection.execute(
            "INSERT INTO public_work_assets "
            "(id,work_id,filename,size_bytes,sha256,created_at) VALUES (?,?,?,?,?,?)",
            (*selected.values(), now),
        )
    return selected
