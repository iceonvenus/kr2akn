from pathlib import Path

from kr2akn.cli import _read_ids_file


def test_read_ids_file_with_comments(tmp_path: Path):
    path = tmp_path / "ids.txt"
    path.write_text(
        "# header\n"
        "001706    # 민법\n"
        "\n"
        "001702\n"
        "  001692  # 형법\n",
        encoding="utf-8",
    )
    assert _read_ids_file(path) == ["001706", "001702", "001692"]
