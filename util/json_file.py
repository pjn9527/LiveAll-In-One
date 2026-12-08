"""本地 JSON 文件的写锁与原子替换。"""
import json
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def json_write_lock(path):
    from PySide6.QtCore import QLockFile

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(f"{path}.lock")
    if not lock.tryLock(2000):
        raise OSError(f"获取写锁失败 ({lock.error().name})")
    try:
        yield
    finally:
        lock.unlock()


def write_json(path, entries: dict) -> None:
    from PySide6.QtCore import QIODevice, QSaveFile

    data = json.dumps(entries, ensure_ascii=False, indent=2).encode("utf-8")
    output = QSaveFile(str(path))
    if not output.open(QIODevice.WriteOnly | QIODevice.Text):
        raise OSError(output.errorString())
    if output.write(data) != len(data):
        output.cancelWriting()
        raise OSError(output.errorString())
    if not output.commit():
        raise OSError(output.errorString())
