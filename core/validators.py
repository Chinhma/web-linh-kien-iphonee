from django.conf import settings
from django.core.exceptions import ValidationError

ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP'}


def validate_image_file(file) -> None:
    """Kiểm tra ảnh upload: tối đa 5 MB, định dạng JPG/PNG/WEBP (kiểm tra bằng Pillow, không dựa vào đuôi file)."""
    if not file:
        return
    if getattr(file, 'size', 0) > settings.MAX_UPLOAD_SIZE:
        raise ValidationError('Ảnh vượt quá 5 MB.')
    # Chỉ kiểm tra file mới upload (file đã lưu thì bỏ qua)
    if getattr(file, '_committed', True) and not hasattr(file, 'content_type'):
        return
    from PIL import Image, UnidentifiedImageError

    try:
        file.seek(0)
        with Image.open(file) as img:
            fmt = img.format
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise ValidationError('File không phải ảnh hợp lệ.')
    finally:
        try:
            file.seek(0)
        except Exception:  # pragma: no cover
            pass
    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError('Chỉ chấp nhận ảnh JPG, PNG hoặc WEBP.')


# ---------------------------------------------------------------- Banner trang chủ
BANNER_IMAGE_EXTENSIONS = ('jpg', 'jpeg', 'png', 'webp')
BANNER_VIDEO_EXTENSIONS = ('mp4', 'webm')
BANNER_VIDEO_MAX_SIZE = 20 * 1024 * 1024
BANNER_VIDEO_CONTENT_TYPES = {'video/mp4', 'video/webm', 'application/mp4', 'application/octet-stream'}


def _extension(file) -> str:
    name = getattr(file, 'name', '') or ''
    return name.rsplit('.', 1)[-1].lower() if '.' in name else ''


def validate_banner_image(file) -> None:
    """Ảnh banner: đuôi jpg/jpeg/png/webp + nội dung đúng là ảnh (Pillow) + tối đa 5 MB."""
    if not file:
        return
    if _extension(file) not in BANNER_IMAGE_EXTENSIONS:
        raise ValidationError('Ảnh chỉ nhận đuôi .jpg, .jpeg, .png, .webp.')
    validate_image_file(file)  # kiểm tra dung lượng 5 MB + nội dung thật (file .exe đổi đuôi .jpg sẽ bị chặn)


def validate_banner_video(file) -> None:
    """Video banner: chỉ mp4 (H.264) / webm, tối đa 20 MB; kiểm tra đuôi, content-type và chữ ký đầu file."""
    if not file:
        return
    if _extension(file) not in BANNER_VIDEO_EXTENSIONS:
        raise ValidationError('Video chỉ nhận đuôi .mp4 hoặc .webm.')
    if getattr(file, 'size', 0) > BANNER_VIDEO_MAX_SIZE:
        raise ValidationError('Video vượt quá 20 MB. Hãy cắt ngắn 5–15 giây và bỏ tiếng.')
    if getattr(file, '_committed', True) and not hasattr(file, 'content_type'):
        return  # file đã lưu từ trước – không kiểm tra lại
    content_type = (getattr(file, 'content_type', '') or '').split(';')[0].strip().lower()
    if content_type and content_type not in BANNER_VIDEO_CONTENT_TYPES:
        raise ValidationError('File không phải video MP4/WebM.')
    try:
        file.seek(0)
        head = file.read(16)
    finally:
        try:
            file.seek(0)
        except Exception:  # pragma: no cover
            pass
    is_mp4 = len(head) >= 12 and head[4:8] == b'ftyp'
    is_webm = head[:4] == b'\x1a\x45\xdf\xa3'
    if not (is_mp4 or is_webm):
        raise ValidationError('Nội dung file không phải video MP4/WebM hợp lệ.')
