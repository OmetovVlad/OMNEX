import base64
from pathlib import Path
from typing import Any

from app.services.files import FileService

MEDIA_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


def images(raw: Any) -> list[dict]:
    """Проверка вложений: до 10 картинок, до 20 МБ в сумме, только base64 разрешённых типов."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > 10:
        raise ValueError("Не больше 10 картинок за раз")
    out, total = [], 0
    for im in raw:
        if not isinstance(im, dict):
            raise ValueError("Некорректное изображение")
        mt, b64 = im.get("media_type"), im.get("data")
        if mt not in MEDIA_TYPES or not isinstance(b64, str) or not b64:
            raise ValueError("Неподдерживаемый формат картинки")
        total += len(b64)
        if total > 20_000_000:
            raise ValueError("Картинки слишком большие")
        try:
            base64.b64decode(b64[:4096] + "=" * (-len(b64[:4096]) % 4), validate=True)
        except ValueError:
            raise ValueError("Повреждённая картинка") from None
        out.append({"media_type": mt, "data": b64})
    return out


def files(service: FileService, raw: Any) -> list[dict]:
    """Вложения: загруженные с устройства (data/uploads) или выбранные в проводнике файлы на ПК."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > 20:
        raise ValueError("Не больше 20 файлов за раз")
    out = []
    for f in raw:
        if not isinstance(f, dict):
            raise ValueError("Некорректное вложение")
        p = Path(str(f.get("path", "")))
        if not service.downloadable(p):
            raise ValueError(f"Файл не найден: {p.name or p}")
        out.append({"path": str(p), "name": str(f.get("name") or p.name)[:150], "size": p.stat().st_size})
    return out
