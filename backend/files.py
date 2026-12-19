"""Публикация целого файла после успешной записи в том же каталоге."""

import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from backend.config import tr


@contextmanager
def writing(path: Path, *, binary=False, replace=False):
    temp = None
    try:
        if not replace and path.exists():
            raise FileExistsError
        with NamedTemporaryFile(
            dir=path.parent,
            mode="wb" if binary else "w",
            encoding=None if binary else "utf-8",
            delete=False,
        ) as out:
            temp = Path(out.name)
            yield out
            out.flush()
            os.fsync(out.fileno())
        if replace:
            temp.replace(path)
        elif os.name == "nt":
            # В Windows rename не перезаписывает существующий файл.
            temp.rename(path)
        else:
            # На POSIX такой гарантией обладает link, включая одновременные записи.
            path.hardlink_to(temp)
    except FileExistsError as exc:
        raise ValueError(
            tr("Файл с таким именем уже есть.", "File already exists.")
        ) from exc
    except OSError as exc:
        raise ValueError(
            tr(
                "Не удалось записать файл. Проверьте права доступа и свободное место.",
                "Could not save the file. Check permissions and free space.",
            )
        ) from exc
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
