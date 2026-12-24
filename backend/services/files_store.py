import uuid
from datetime import datetime
from pathlib import Path

import mammoth
from flask import abort
from openpyxl import load_workbook

from config import (
    ALLOWED_FILE_KINDS,
    IMAGE_MIME_TYPES,
    MAX_UPLOAD_MB,
    PREVIEW_COLS,
    PREVIEW_ROWS,
    UPLOAD_DIR,
)
from db import get_connection
from util import now_stamp


def ensure_upload_dir():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    return UPLOAD_DIR


def file_kind_from_name(filename):
    suffix = Path(filename or "").suffix.lower()
    return ALLOWED_FILE_KINDS.get(suffix), suffix


def image_mime_type(filename):
    suffix = Path(filename or "").suffix.lower()
    return IMAGE_MIME_TYPES.get(suffix, "application/octet-stream")


def looks_like_image(data, suffix):
    if not data or len(data) < 12:
        return False
    suffix = (suffix or "").lower()
    if suffix == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in (".jpg", ".jpeg"):
        return data.startswith(b"\xff\xd8\xff")
    if suffix == ".gif":
        return data.startswith(b"GIF87a") or data.startswith(b"GIF89a")
    if suffix == ".webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    return False


def stored_path(stored_name, conn=None):
    path = (ensure_upload_dir() / stored_name).resolve()
    if path.parent != ensure_upload_dir().resolve():
        abort(404)
    if not path.is_file():
        data = read_upload_blob(stored_name, conn=conn)
        if data is not None:
            tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.restore")
            tmp.write_bytes(data)
            tmp.replace(path)
    return path


def _blob_bytes(row):
    if not row:
        return None
    data = row["Data"]
    if data is None:
        return None
    if isinstance(data, memoryview):
        return data.tobytes()
    return bytes(data)


def read_upload_blob(stored_name, conn=None):
    sql = "SELECT Data FROM FileBlobs WHERE StoredName=?"
    if conn is not None:
        try:
            return _blob_bytes(conn.execute(sql, (stored_name,)).fetchone())
        except Exception:
            return None
    try:
        with get_connection() as active:
            return _blob_bytes(active.execute(sql, (stored_name,)).fetchone())
    except Exception:
        return None


def save_upload_blob(stored_name, data, conn=None):
    sql = """
        INSERT INTO FileBlobs (StoredName, Data) VALUES (?, ?)
        ON CONFLICT(StoredName) DO UPDATE SET Data=excluded.Data
    """
    if conn is not None:
        conn.execute(sql, (stored_name, data))
        return
    with get_connection() as active:
        active.execute(sql, (stored_name, data))


def delete_upload_bytes(stored_name, conn=None):
    path = (ensure_upload_dir() / stored_name).resolve()
    if path.parent == ensure_upload_dir().resolve() and path.is_file():
        path.unlink()
    sql = "DELETE FROM FileBlobs WHERE StoredName=?"
    if conn is not None:
        try:
            conn.execute(sql, (stored_name,))
        except Exception:
            pass
        return
    try:
        with get_connection() as active:
            active.execute(sql, (stored_name,))
    except Exception:
        pass


def file_to_dict(row):
    return {
        "id": row["ID"],
        "originalName": row["OriginalName"],
        "kind": row["Kind"],
        "size": row["Size"],
        "uploadedAt": row["UploadedAt"],
        "updatedAt": row["UpdatedAt"],
    }


def cell_to_text(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


_PREVIEW_ALLOWED_TAGS = [
    "a",
    "abbr",
    "b",
    "blockquote",
    "br",
    "code",
    "div",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "i",
    "li",
    "ol",
    "p",
    "pre",
    "span",
    "strong",
    "sub",
    "sup",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "u",
    "ul",
]
_PREVIEW_ALLOWED_ATTRIBUTES = {
    "a": ["href", "title"],
    "abbr": ["title"],
    "*": ["class"],
}
_PREVIEW_ALLOWED_PROTOCOLS = ["http", "https", "mailto"]


def sanitize_preview_html(value):
    import bleach

    return bleach.clean(
        value or "",
        tags=_PREVIEW_ALLOWED_TAGS,
        attributes=_PREVIEW_ALLOWED_ATTRIBUTES,
        protocols=_PREVIEW_ALLOWED_PROTOCOLS,
        strip=True,
    )


def preview_docx(path):
    with path.open("rb") as handle:
        result = mammoth.convert_to_html(handle)
    return {
        "kind": "docx",
        "html": sanitize_preview_html(result.value),
        "messages": [str(item) for item in (result.messages or [])][:8],
    }


def preview_xlsx(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheets = []
    try:
        for worksheet in workbook.worksheets:
            rows = []
            truncated = False
            for row_index, row in enumerate(worksheet.iter_rows(max_col=PREVIEW_COLS, values_only=True), start=1):
                if row_index > PREVIEW_ROWS:
                    truncated = True
                    break
                values = [cell_to_text(cell) for cell in row]
                if any(values):
                    rows.append(values)
            sheets.append({
                "name": worksheet.title,
                "rows": rows,
                "truncated": truncated,
            })
    finally:
        workbook.close()
    return {"kind": "xlsx", "sheets": sheets}


def validate_upload_bytes(original_name, data):
    kind, suffix = file_kind_from_name(original_name)
    if not kind:
        return None, "Please upload a .docx, .xlsx, or picture (PNG, JPEG, WebP, GIF)."
    if not data:
        return None, "The uploaded file is empty."
    if kind == "image" and not looks_like_image(data, suffix):
        return None, "That file is not a valid PNG, JPEG, WebP, or GIF image."
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        return None, f"File exceeds the {MAX_UPLOAD_MB} MB limit."
    display_name = Path(original_name).name.strip() or f"upload{suffix}"
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    return {
        "kind": kind,
        "suffix": suffix,
        "display_name": display_name,
        "stored_name": stored_name,
        "size": len(data),
    }, None


def write_upload_bytes(stored_name, data, conn=None):
    dest = (ensure_upload_dir() / stored_name).resolve()
    if dest.parent != ensure_upload_dir().resolve():
        abort(404)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    try:
        tmp.replace(dest)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise
    save_upload_blob(stored_name, data, conn=conn)
    return dest


def build_file_preview(kind, path, image_url, file_dict):
    if kind == "docx":
        preview = preview_docx(path)
    elif kind == "xlsx":
        preview = preview_xlsx(path)
    elif kind == "image":
        preview = {"kind": "image", "url": image_url}
    else:
        return None, "Preview is not available for this file type."
    preview["file"] = file_dict
    return preview, None


def save_bytes_as_file(original_name, data):
    from services.rag import index_file

    meta, error = validate_upload_bytes(original_name, data)
    if error:
        return None, error
    stamp = now_stamp()
    try:
        with get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO ToolkitFiles (OriginalName, StoredName, Kind, Size, UploadedAt, UpdatedAt)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    meta["display_name"],
                    meta["stored_name"],
                    meta["kind"],
                    meta["size"],
                    stamp,
                    stamp,
                ),
            )
            file_id = cur.lastrowid
            write_upload_bytes(meta["stored_name"], data, conn=conn)
            row = conn.execute("SELECT * FROM ToolkitFiles WHERE ID=?", (file_id,)).fetchone()
            index_file(conn, row["ID"])
        return file_to_dict(row), None
    except Exception:
        delete_upload_bytes(meta["stored_name"])
        raise
