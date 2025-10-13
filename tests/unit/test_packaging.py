"""打包配置测试：入口存在且可被解析为独立部署配置。"""

from __future__ import annotations

import configparser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_packaging_spec_points_to_entry_and_has_no_placeholder() -> None:
    spec_path = ROOT / "packaging" / "desklet.spec"
    text = spec_path.read_text(encoding="utf-8")
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    assert parser["app"]["title"] == "Desklet"
    entry = parser["app"]["input_file"]
    assert entry == "src/desklet/app.py"
    assert (ROOT / entry).is_file()
    assert parser["nuitka"]["mode"] == "standalone"
    assert "占位" not in text and "placeholder" not in text.lower()
