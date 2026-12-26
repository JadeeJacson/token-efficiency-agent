"""校验随仓库分发的历史批次和恢复边界，不依赖本地 Git 历史。"""

from io import BytesIO
from zipfile import ZipFile

import pytest

from analysis.history import catalog, open_source, read_batch, restore


def test_complete_history_index():
    batches = catalog()
    assert len(batches) == 44
    assert sum(int(batch["files"]) for batch in batches.values()) == 10648
    bundled = [batch for batch in batches.values() if batch["location"] == "early.zip"]
    assert len(bundled) == 5
    count = 0
    for batch in bundled:
        with open_source(batch, None) as archive:
            count += len(read_batch(archive, batch))
    assert count == 1507


@pytest.mark.parametrize(
    "path", ["../other", "nested/../../other", "C:/other", "folder\\name", "report.json"]
)
def test_reject_unsafe_or_changed_archive(path):
    row = catalog()["sandbox-all-20261215"]
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(f"eval-runs/{row['batch']}/{path}", b"changed")
    with ZipFile(buffer) as archive, pytest.raises(ValueError):
        read_batch(archive, row)


def test_restore_keeps_original_layout_and_never_overwrites(tmp_path):
    row = catalog()["sandbox-all-20261215"]
    with open_source(row, None) as archive:
        data = read_batch(archive, row)
    folder = tmp_path / row["batch"]
    restore(folder, data)
    assert {
        path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()
    } == data
    with pytest.raises(FileExistsError):
        restore(folder, data)
