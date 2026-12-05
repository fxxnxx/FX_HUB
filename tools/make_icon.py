"""Рисует значок FLEETHUB и сохраняет assets/app.ico (несколько размеров внутри)."""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from fleethub.ui import icons, theme  # noqa: E402

SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def main() -> None:
    app = QApplication([])  # нужен для шрифтов
    theme.load_fonts()
    color = theme.ACCENTS[theme.DEFAULT_ACCENT][1]
    images = []
    for s in SIZES:
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        icons.app_pixmap(color, s).toImage().save(buf, "PNG")
        images.append((s, bytes(buf.data())))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = b"", b""
    for s, data in images:
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        blobs += data
    out = ROOT / "assets" / "app.ico"
    out.write_bytes(header + entries + blobs)
    print("icon:", out)
    del app


if __name__ == "__main__":
    main()
