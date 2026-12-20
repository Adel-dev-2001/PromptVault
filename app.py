"""PromptVault: Flask application for storing AI-generated images and their prompts."""

import hashlib
import hmac
import os
import re
import secrets
import shutil
import sqlite3
import unicodedata
from urllib.parse import unquote, urlsplit

from cs50 import SQL
from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_wtf.csrf import CSRFProtect
from PIL import Image, ImageSequence, UnidentifiedImageError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
EXPECTED_IMAGE_FORMATS = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "gif": "GIF",
    "webp": "WEBP",
}
MAX_IMAGE_PIXELS = 20_000_000
MAX_CONTENT_LENGTH = 10 * 1024 * 1024
PER_PAGE = 24
ALLOWED_JOINERS = {"\u200c", "\u200d"}
CATEGORY_ERROR_MSG = (
    "Category must be 1-30 characters using letters, combining marks, numbers, "
    "spaces, hyphens, underscores, or joiners."
)
KNOWN_PLACEHOLDER_SECRETS = {
    "change-this-to-a-secure-random-32-byte-hex-string",
    "replace_with_a_secure_production_secret_key_32_bytes",
    "replace-with-a-random-64-char-hex-key",
    "changeme",
    "secret",
}
# Update this date when templates/about.html changes.
ABOUT_LASTMOD = "2026-12-20"
FORM_ENDPOINTS = frozenset({"index", "add", "edit"})
PUBLIC_ENDPOINTS = frozenset({"robots_txt", "static"})


def resolve_secret_key(logger, is_production: bool) -> str:
    """Return SECRET_KEY from env, or fail in production / warn once in dev."""
    raw = os.environ.get("SECRET_KEY", "").strip()
    invalid = not raw or len(raw) < 32 or raw in KNOWN_PLACEHOLDER_SECRETS
    if not invalid:
        return raw
    if is_production:
        raise RuntimeError(
            "SECRET_KEY must be set to a non-placeholder value of at least 32 chars in production."
        )
    logger.warning(
        "SECRET_KEY is missing, short, or placeholder; generated a temporary development key."
    )
    return secrets.token_hex(32)


def resolve_app_path(raw_path: str, default_rel: str, app_root: str) -> str:
    """Resolve an env path; relative values resolve from app_root rather than cwd."""
    cleaned = (raw_path or "").strip()
    if not cleaned:
        return os.path.abspath(os.path.join(app_root, default_rel))
    if os.path.isabs(cleaned):
        return os.path.abspath(cleaned)
    return os.path.abspath(os.path.join(app_root, cleaned))


def resolve_database_path(raw_path: str, app_root: str) -> str:
    """Resolve DATABASE_PATH; relative values resolve from app_root rather than cwd."""
    return resolve_app_path(raw_path, "prompts.db", app_root)


def compute_static_version(static_root: str) -> str:
    """Compute a short digest of tracked static assets for cache-busting query strings."""
    hasher = hashlib.sha256()
    asset_names = (
        "styles.css",
        "favicon.svg",
        "manifest.json",
        "js/main.js",
        "js/gallery.js",
        "js/form.js",
    )
    for rel in asset_names:
        path = os.path.join(static_root, *rel.split("/"))
        if os.path.isfile(path):
            hasher.update(rel.encode("utf-8"))
            with open(path, "rb") as fh:
                hasher.update(fh.read())
    return hasher.hexdigest()[:10] or "1"


app = Flask(__name__)
IS_PRODUCTION = os.environ.get("APP_ENV", "development").strip().lower() == "production"
app.secret_key = resolve_secret_key(app.logger, IS_PRODUCTION)
STATIC_VERSION = compute_static_version(os.path.join(app.root_path, "static"))

UPLOAD_FOLDER = resolve_app_path(
    os.environ.get("UPLOAD_FOLDER", ""), os.path.join("data", "uploads"), app.root_path
)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = IS_PRODUCTION

if os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)


def _configured_app_password() -> str:
    expected = app.config.get("APP_PASSWORD")
    if expected is None:
        expected = os.environ.get("APP_PASSWORD", "")
    return expected


@app.before_request
def require_app_password():
    """Require Basic auth on all non-public routes when APP_PASSWORD is set.

    Only /robots.txt and /static/ assets are allow-listed; uploaded files live
    outside static/ and are served via /media/, so they require authentication.
    Only the Basic auth password is verified; the username is ignored.
    """
    expected = _configured_app_password()
    if not expected:
        return None
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None

    auth = request.authorization
    provided = auth.password if auth and auth.type == "basic" else None
    if provided is None or not hmac.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    ):
        return Response(
            "Authentication required.",
            401,
            {"WWW-Authenticate": 'Basic realm="PromptVault"'},
        )
    return None


# Registered after Basic auth hook so unauthenticated POSTs return 401 before CSRF checks.
csrf = CSRFProtect(app)

database_path = resolve_database_path(os.environ.get("DATABASE_PATH", ""), app.root_path)
os.makedirs(os.path.dirname(database_path), exist_ok=True)
sqlite3.connect(database_path).close()
db = SQL(f"sqlite:///{database_path}")

db.execute("""
    CREATE TABLE IF NOT EXISTS images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        image_path TEXT NOT NULL,
        prompt_text TEXT NOT NULL,
        category TEXT NOT NULL,
        is_favorite INTEGER DEFAULT 0,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
    )
""")
db.execute("CREATE INDEX IF NOT EXISTS idx_images_category ON images (category)")
db.execute("CREATE INDEX IF NOT EXISTS idx_images_favorite ON images (is_favorite)")
db.execute("CREATE INDEX IF NOT EXISTS idx_images_timestamp ON images (timestamp)")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def normalize_legacy_image_path(raw_path: str) -> str:
    """Convert legacy full/prefixed upload URLs to relative 'Category/file.ext' paths."""
    if not isinstance(raw_path, str):
        return ""
    for marker in ("/static/uploads/", "/media/"):
        if marker in raw_path:
            return unquote(raw_path.split(marker, 1)[1]).lstrip("/")
    for prefix in ("static/uploads/", "media/"):
        if raw_path.startswith(prefix):
            return unquote(raw_path.removeprefix(prefix)).lstrip("/")
    return raw_path.lstrip("/")


def migrate_legacy_image_paths() -> None:
    """Rewrite any pre-existing URL-form image_path rows to relative upload paths."""
    rows = db.execute("SELECT id, image_path FROM images")
    for row in rows:
        normalized = normalize_legacy_image_path(row["image_path"])
        if normalized and normalized != row["image_path"]:
            db.execute("UPDATE images SET image_path = ? WHERE id = ?", normalized, row["id"])


def migrate_legacy_upload_files() -> None:
    """Move pre-existing files from static/uploads/ into UPLOAD_FOLDER without overwriting."""
    legacy_root = os.path.abspath(os.path.join(app.root_path, "static", "uploads"))
    upload_root = os.path.abspath(app.config["UPLOAD_FOLDER"])
    if legacy_root == upload_root or not os.path.isdir(legacy_root):
        return

    for dirpath, _dirnames, filenames in os.walk(legacy_root, topdown=False):
        for filename in filenames:
            if filename == ".gitkeep":
                continue
            src = os.path.join(dirpath, filename)
            rel = os.path.relpath(src, legacy_root)
            rel_posix = rel.replace(os.sep, "/")
            dst = os.path.abspath(os.path.join(upload_root, rel))
            try:
                if os.path.commonpath([upload_root, dst]) != upload_root:
                    continue
            except ValueError:
                continue
            if os.path.exists(dst):
                if os.path.exists(src):
                    app.logger.warning(
                        "Skipped legacy upload %s; target exists, file left in static/uploads/",
                        rel_posix,
                    )
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                shutil.move(src, dst)
            except FileNotFoundError:
                continue
            except OSError as exc:
                app.logger.warning("Could not move legacy upload %s: %s", rel_posix, exc)
                continue
            app.logger.info("Moved legacy upload %s to %s", rel_posix, dst)

        try:
            if os.path.isdir(dirpath) and not os.listdir(dirpath):
                os.rmdir(dirpath)
        except OSError:
            pass


migrate_legacy_image_paths()
migrate_legacy_upload_files()


def allowed_file(filename: str) -> bool:
    """Return True if filename has an allowed image extension."""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _is_allowed_category_char(ch: str) -> bool:
    if ch in {" ", "-", "_"} or ch in ALLOWED_JOINERS:
        return True
    return unicodedata.category(ch)[0] in {"L", "M", "N"}


def normalize_category(raw: str) -> str:
    """NFC-normalize a category, collapse runs of spaces, and title-case."""
    if not isinstance(raw, str):
        return ""
    # Only strip/collapse ASCII spaces so control chars like \n or \t remain to be rejected.
    normalized = unicodedata.normalize("NFC", raw)
    collapsed = re.sub(r" +", " ", normalized.strip(" "))
    return collapsed.title()


def valid_category(name: str) -> bool:
    """Return True if name is 1-30 chars of Unicode L*/M*/N*, space, -, _, or ZW(N)J."""
    if not isinstance(name, str):
        return False
    normalized = unicodedata.normalize("NFC", name)
    collapsed = re.sub(r" +", " ", normalized.strip(" "))
    if not collapsed or len(collapsed) > 30:
        return False
    if not all(_is_allowed_category_char(ch) for ch in collapsed):
        return False
    return any(unicodedata.category(ch)[0] in {"L", "N"} for ch in collapsed)


def resolve_upload_path(relative_path: str):
    """Resolve a relative 'Category/file.ext' path inside UPLOAD_FOLDER, or return None."""
    if not isinstance(relative_path, str) or not relative_path or relative_path.startswith("/"):
        return None
    if "\\" in relative_path or "\x00" in relative_path:
        return None
    if any(part == ".." for part in relative_path.split("/")):
        return None
    upload_root = os.path.abspath(app.config["UPLOAD_FOLDER"])
    full_path = os.path.abspath(os.path.join(upload_root, relative_path))
    try:
        if os.path.commonpath([upload_root, full_path]) != upload_root:
            return None
    except ValueError:
        return None
    return full_path


@app.template_global("image_url")
def image_url(item) -> str:
    """Build the /media URL for an entry's relative upload path."""
    rel = item["image_path"] if isinstance(item, dict) else str(item)
    return url_for("media_file", filename=rel)


@app.template_global("asset_url")
def asset_url(filename: str) -> str:
    """Build a cache-busted /static URL for CSS, JS, and icon assets."""
    return url_for("static", filename=filename, v=STATIC_VERSION)


def validate_uploaded_image(file_storage, extension: str) -> None:
    """Verify binary image format and per-frame pixel bounds; resets stream to start."""
    with Image.open(file_storage.stream) as uploaded_image:
        if uploaded_image.format != EXPECTED_IMAGE_FORMATS.get(extension):
            raise ValueError("Image contents do not match the extension.")
        for frame in ImageSequence.Iterator(uploaded_image):
            frame_pixels = frame.width * frame.height
            tile_pixels = 0
            for tile in frame.tile or ():
                if len(tile) >= 2 and isinstance(tile[1], tuple) and len(tile[1]) == 4:
                    x0, y0, x1, y1 = tile[1]
                    tile_pixels = max(tile_pixels, max(0, x1 - x0) * max(0, y1 - y0))
            if max(frame_pixels, tile_pixels) > MAX_IMAGE_PIXELS:
                raise ValueError("Image frame exceeds pixel limit.")
    file_storage.stream.seek(0)
    with Image.open(file_storage.stream) as verified_image:
        verified_image.verify()
    file_storage.stream.seek(0)


def prune_empty_folder(folder: str) -> None:
    """Remove folder if it is empty and inside UPLOAD_FOLDER."""
    upload_root = os.path.abspath(app.config["UPLOAD_FOLDER"])
    folder_abs = os.path.abspath(folder)
    try:
        if (
            os.path.commonpath([upload_root, folder_abs]) == upload_root
            and folder_abs != upload_root
            and os.path.isdir(folder_abs)
            and not os.listdir(folder_abs)
        ):
            os.rmdir(folder_abs)
    except (OSError, ValueError):
        pass


def escape_like(value: str) -> str:
    """Escape SQL LIKE wildcard characters so they match literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def safe_same_origin_redirect(referrer: str | None) -> str:
    """Return a relative redirect target when referrer matches request host, else index."""
    if not referrer:
        return url_for("index")
    host_parts = urlsplit(request.host_url)
    ref_parts = urlsplit(referrer)
    same_origin = ref_parts.scheme == host_parts.scheme and ref_parts.netloc == host_parts.netloc
    if same_origin and ref_parts.path.startswith("/") and not ref_parts.path.startswith("//"):
        return f"{ref_parts.path}?{ref_parts.query}" if ref_parts.query else ref_parts.path
    return url_for("index")


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=(), payment=()"

    csp_directives = [
        "default-src 'self'",
        "img-src 'self' data: blob:",
        # Templates load external stylesheets only and avoid inline style attributes.
        "style-src 'self' https://fonts.googleapis.com https://cdnjs.cloudflare.com",
        "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com",
        "script-src 'self'",
        "connect-src 'self'",
        "frame-ancestors 'self'",
        "base-uri 'self'",
        "form-action 'self'",
    ]
    response.headers["Content-Security-Policy"] = "; ".join(csp_directives)

    if request.endpoint == "media_file" and response.status_code == 200:
        visibility = "private" if _configured_app_password() else "public"
        response.headers["Cache-Control"] = f"{visibility}, max-age=3600, must-revalidate"
    elif request.endpoint == "static" and response.status_code == 200:
        if "v" in request.args:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "public, max-age=86400"
    elif request.endpoint in FORM_ENDPOINTS and response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store"

    if request.is_secure:
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


def _render_error(
    code: int,
    title: str,
    message: str,
    icon: str,
    *,
    description: str | None = None,
    action_endpoint: str = "index",
    action_icon: str = "fa-arrow-left",
    action_label: str = "Return to Gallery",
):
    return (
        render_template(
            "error.html",
            code=code,
            title=title,
            message=message,
            icon=icon,
            description=description,
            action_endpoint=action_endpoint,
            action_icon=action_icon,
            action_label=action_label,
        ),
        code,
    )


@app.errorhandler(400)
def bad_request_error(error):
    return _render_error(
        400,
        "Bad Request",
        "The request could not be processed due to invalid input or a missing CSRF token.",
        "fa-exclamation-triangle",
    )


@app.errorhandler(404)
def not_found_error(error):
    return _render_error(
        404,
        "Page Not Found",
        "The prompt, image, or page you requested does not exist or has been removed.",
        "fa-ghost",
    )


@app.errorhandler(405)
def method_not_allowed_error(error):
    return _render_error(
        405,
        "Method Not Allowed",
        "The HTTP method used for this request is not allowed for this route.",
        "fa-ban",
    )


@app.errorhandler(413)
def upload_too_large(error):
    return _render_error(
        413,
        "Upload Too Large",
        "The uploaded file exceeds the 10 MB request limit. Reduce the file size and try again.",
        "fa-file-upload",
        description="HTTP 413 payload too large error page in PromptVault.",
        action_endpoint="add",
        action_icon="fa-redo",
        action_label="Try Another Upload",
    )


@app.errorhandler(500)
def internal_error(error):
    return _render_error(
        500,
        "Internal Server Error",
        "An unexpected error occurred while processing your request. Please try again later.",
        "fa-server",
        description="HTTP 500 internal server error page in PromptVault.",
    )


def _pagination_window(current: int, total: int) -> list[int | None]:
    """Return page numbers to display with None marking collapsed gaps."""
    if total <= 7:
        return list(range(1, total + 1))
    pages: list[int | None] = [1]
    start = max(2, current - 1)
    end = min(total - 1, current + 1)
    if start > 2:
        pages.append(None)
    pages.extend(range(start, end + 1))
    if end < total - 1:
        pages.append(None)
    pages.append(total)
    return pages


@app.route("/")
def index():
    categories = db.execute("SELECT DISTINCT category FROM images ORDER BY category")
    sort = request.args.get("sort", "newest")
    if sort not in {"newest", "oldest"}:
        sort = "newest"
    selected_cat = request.args.get("category", "")
    show_fav = request.args.get("favorites", "")
    q = request.args.get("q", "").strip()
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1

    order = "DESC" if sort == "newest" else "ASC"

    clauses = []
    params = []
    if show_fav:
        clauses.append("is_favorite = 1")
    elif selected_cat:
        clauses.append("category = ?")
        params.append(selected_cat)

    if q:
        search_pattern = f"%{escape_like(q)}%"
        # Bind the escape character as a parameter so cs50's sqlparse tokenizer
        # does not mistake literal '\\' for an escaped SQL quote.
        clauses.append("(prompt_text LIKE ? ESCAPE ? OR category LIKE ? ESCAPE ?)")
        params.extend([search_pattern, "\\", search_pattern, "\\"])

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    filtered_total = db.execute(f"SELECT COUNT(*) AS count FROM images{where_sql}", *params)[0][
        "count"
    ]
    total_pages = max(1, (filtered_total + PER_PAGE - 1) // PER_PAGE)

    def build_gallery_url(target_page: int, external: bool = False) -> str:
        query = {}
        if selected_cat and not show_fav:
            query["category"] = selected_cat
        if show_fav:
            query["favorites"] = show_fav
        if q:
            query["q"] = q
        if sort != "newest":
            query["sort"] = sort
        if target_page > 1:
            query["page"] = target_page
        return url_for("index", _external=external, **query)

    if page > total_pages:
        return redirect(build_gallery_url(total_pages))

    offset = (page - 1) * PER_PAGE

    prompts = db.execute(
        f"SELECT * FROM images{where_sql} ORDER BY timestamp {order}, id {order} LIMIT ? OFFSET ?",
        *params,
        PER_PAGE,
        offset,
    )

    stats_row = db.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(CASE WHEN is_favorite = 1 THEN 1 ELSE 0 END), 0) AS favorites "
        "FROM images"
    )[0]
    stats = {
        "total": stats_row["total"],
        "favorites": stats_row["favorites"],
        "categories": len(categories),
    }

    pagination = {
        "page": page,
        "per_page": PER_PAGE,
        "total_items": filtered_total,
        "total_pages": total_pages,
        "prev_url": build_gallery_url(page - 1) if page > 1 else None,
        "next_url": build_gallery_url(page + 1) if page < total_pages else None,
        "prev_url_abs": build_gallery_url(page - 1, external=True) if page > 1 else None,
        "next_url_abs": build_gallery_url(page + 1, external=True) if page < total_pages else None,
        "pages": [
            {
                "number": num,
                "url": build_gallery_url(num) if num is not None else None,
                "current": num == page,
            }
            for num in _pagination_window(page, total_pages)
        ],
    }

    prompt_items = [
        {
            "id": p["id"],
            "imagePath": image_url(p),
            "promptText": p["prompt_text"],
            "category": p["category"],
            "date": str(p["timestamp"])[:10],
            "downloadUrl": url_for("download_file", filename=p["image_path"]),
        }
        for p in prompts
    ]

    return render_template(
        "index.html",
        prompts=prompts,
        prompt_items=prompt_items,
        categories=categories,
        sort=sort,
        selected_cat=selected_cat,
        show_fav=show_fav,
        q=q,
        stats=stats,
        pagination=pagination,
    )


@app.route("/add", methods=["GET", "POST"])
def add():
    if request.method == "POST":
        file = request.files.get("image_file")
        prompt = request.form.get("prompt_text", "").strip()
        cat = normalize_category(request.form.get("category", ""))

        if not prompt or not cat:
            flash("Please fill in all fields.", "error")
            return render_template("add.html"), 400

        if not valid_category(cat):
            flash(CATEGORY_ERROR_MSG, "error")
            return render_template("add.html"), 400

        if not file or file.filename == "":
            flash("Please select an image file.", "error")
            return render_template("add.html"), 400

        if not allowed_file(file.filename):
            flash(
                "Invalid file type. Please upload an image (png, jpg, jpeg, gif, webp).",
                "error",
            )
            return render_template("add.html"), 400

        extension = file.filename.rsplit(".", 1)[1].lower()
        try:
            validate_uploaded_image(file, extension)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            flash(
                "Please upload a valid image with matching extension within pixel limits.",
                "error",
            )
            return render_template("add.html"), 400

        stem, ext = file.filename.rsplit(".", 1)
        stem = secure_filename(stem) or "image"
        ext = ext.lower()
        filename = f"{stem}.{ext}"

        cat_folder = os.path.join(app.config["UPLOAD_FOLDER"], cat)
        os.makedirs(cat_folder, exist_ok=True)

        counter = 1
        while os.path.exists(os.path.join(cat_folder, filename)):
            filename = f"{stem}_{counter}.{ext}"
            counter += 1

        file_destination = os.path.join(cat_folder, filename)
        file.save(file_destination)
        image_path = f"{cat}/{filename}"

        try:
            db.execute(
                "INSERT INTO images (image_path, prompt_text, category) VALUES (?, ?, ?)",
                image_path,
                prompt,
                cat,
            )
        except Exception:
            if os.path.isfile(file_destination):
                os.remove(file_destination)
            prune_empty_folder(cat_folder)
            raise

        flash("Prompt added successfully!", "success")
        return redirect(url_for("index"))

    return render_template("add.html")


@app.route("/edit/<int:id>", methods=["GET", "POST"])
def edit(id: int):
    rows = db.execute("SELECT * FROM images WHERE id = ?", id)
    if not rows:
        flash("Item not found.", "error")
        return redirect(url_for("index"))

    prompt_data = rows[0]

    if request.method == "POST":
        new_prompt = request.form.get("prompt_text", "").strip()
        new_cat = normalize_category(request.form.get("category", ""))

        if not new_prompt or not new_cat:
            flash("Please fill in all fields.", "error")
            return render_template("edit.html", item=prompt_data), 400

        if not valid_category(new_cat):
            flash(CATEGORY_ERROR_MSG, "error")
            return render_template("edit.html", item=prompt_data), 400

        image_path = prompt_data["image_path"]
        source_path = resolve_upload_path(image_path)
        upload_root = os.path.abspath(app.config["UPLOAD_FOLDER"])

        if new_cat != prompt_data["category"]:
            if not source_path or not os.path.isfile(source_path):
                flash("Cannot change category because the image file is missing on disk.", "error")
                return render_template("edit.html", item=prompt_data), 400

            target_folder = os.path.abspath(os.path.join(upload_root, new_cat))
            try:
                if os.path.commonpath([upload_root, target_folder]) != upload_root:
                    raise ValueError("Invalid category folder.")
            except ValueError:
                flash("Could not move the image to that category.", "error")
                return render_template("edit.html", item=prompt_data), 400

            os.makedirs(target_folder, exist_ok=True)
            original_name = os.path.basename(source_path)
            stem, ext = os.path.splitext(original_name)
            target_path = os.path.join(target_folder, original_name)
            counter = 1
            while os.path.exists(target_path) and (
                os.path.abspath(target_path) != os.path.abspath(source_path)
            ):
                target_path = os.path.join(target_folder, f"{stem}_{counter}{ext}")
                counter += 1

            if os.path.abspath(target_path) != os.path.abspath(source_path):
                try:
                    os.replace(source_path, target_path)
                except OSError:
                    flash("Could not move the image. Your changes were not saved.", "error")
                    return render_template("edit.html", item=prompt_data), 500

                image_path = os.path.relpath(target_path, upload_root).replace(os.sep, "/")
                prune_empty_folder(os.path.dirname(source_path))

        db.execute(
            "UPDATE images SET prompt_text = ?, category = ?, image_path = ? WHERE id = ?",
            new_prompt,
            new_cat,
            image_path,
            id,
        )
        flash("Updated successfully!", "success")
        return redirect(url_for("index"))

    return render_template("edit.html", item=prompt_data)


@app.route("/favorite/<int:id>", methods=["POST"])
def favorite(id: int):
    rows = db.execute("SELECT id FROM images WHERE id = ?", id)
    if not rows:
        abort(404)
    db.execute("UPDATE images SET is_favorite = 1 - is_favorite WHERE id = ?", id)
    return redirect(safe_same_origin_redirect(request.referrer))


@app.route("/delete/<int:id>", methods=["POST"])
def delete(id: int):
    data = db.execute("SELECT image_path FROM images WHERE id = ?", id)
    if not data:
        abort(404)

    path = resolve_upload_path(data[0]["image_path"])
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass
        prune_empty_folder(os.path.dirname(path))

    db.execute("DELETE FROM images WHERE id = ?", id)
    flash("Deleted successfully.", "success")
    return redirect(url_for("index"))


@app.route("/about")
def about():
    return render_template("about.html")


def _resolve_requested_upload(filename: str) -> str:
    """Validate and resolve a requested upload path inside UPLOAD_FOLDER or abort(404)."""
    if "\\" in filename or "\x00" in filename or "%" in filename:
        abort(404)
    if any(part in {"", ".", ".."} for part in filename.split("/")):
        abort(404)

    full_path = resolve_upload_path(filename)
    if not full_path or not os.path.isfile(full_path):
        abort(404)
    return full_path


@app.route("/media/<path:filename>")
def media_file(filename: str):
    full_path = _resolve_requested_upload(filename)
    return send_from_directory(
        os.path.dirname(full_path),
        os.path.basename(full_path),
    )


@app.route("/download/<path:filename>")
def download_file(filename: str):
    full_path = _resolve_requested_upload(filename)
    return send_from_directory(
        os.path.dirname(full_path),
        os.path.basename(full_path),
        as_attachment=True,
    )


@app.route("/robots.txt")
def robots_txt():
    base_url = request.url_root.rstrip("/")
    lines = [
        "User-agent: *",
        "Allow: /",
        "Allow: /static/",
        "Allow: /about",
        "Disallow: /add",
        "Disallow: /edit/",
        "Disallow: /delete/",
        "Disallow: /favorite/",
        "Disallow: /download/",
        "",
        f"Sitemap: {base_url}/sitemap.xml",
    ]
    return Response("\n".join(lines), mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    base_url = request.url_root.rstrip("/")
    latest_row = db.execute("SELECT MAX(timestamp) AS latest FROM images")[0]
    gallery_lastmod = str(latest_row["latest"])[:10] if latest_row["latest"] else ABOUT_LASTMOD

    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        "  <url>",
        f"    <loc>{base_url}/</loc>",
        f"    <lastmod>{gallery_lastmod}</lastmod>",
        "  </url>",
        "  <url>",
        f"    <loc>{base_url}/about</loc>",
        f"    <lastmod>{ABOUT_LASTMOD}</lastmod>",
        "  </url>",
        "</urlset>",
    ]
    return Response("\n".join(xml_lines), mimetype="application/xml")


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG") == "1"
    app.run(host=host, port=port, debug=debug)
