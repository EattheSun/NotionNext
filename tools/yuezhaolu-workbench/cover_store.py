"""本地文章封面的版本和图片存储。"""
import hashlib
from io import BytesIO
from PIL import Image, UnidentifiedImageError

MAX_BYTES = 8 * 1024 * 1024
TYPES = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp', 'GIF': 'image/gif'}


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS article_cover_versions(
        id TEXT NOT NULL, version INTEGER PRIMARY KEY, digest TEXT NOT NULL, mime TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS cover_by_article ON article_cover_versions(id, version)")


def current(db, work_id):
    row = db.execute("SELECT version,digest,mime FROM article_cover_versions WHERE id=? ORDER BY version DESC LIMIT 1",
                     (work_id,)).fetchone()
    return dict(zip(('version', 'digest', 'mime'), row or (0, '', '')))


def save(db, work_id, version, data):
    if current(db, work_id)['version'] != version:
        raise RuntimeError('版本冲突')
    digest = mime = ''
    if data:
        try:
            with Image.open(BytesIO(data)) as image:
                mime = TYPES[image.format]
                if image.width * image.height > 24_000_000:
                    raise ValueError('封面分辨率过大')
                image.verify()
            with Image.open(BytesIO(data)) as image:
                image.load()
        except (UnidentifiedImageError, OSError, KeyError, SyntaxError, Image.DecompressionBombError) as error:
            raise ValueError('图片无效') from error
        digest = hashlib.sha256(data).hexdigest()
        db.execute('INSERT OR IGNORE INTO preview_media VALUES(?,?,?)', (digest, mime, data))
    db.execute('INSERT INTO article_cover_versions(id,digest,mime) VALUES(?,?,?)', (work_id, digest, mime))
    return current(db, work_id)
