import hashlib
import json
import subprocess

import ezdxf
import pytest

import pafta.kat as kat_mod
import pafta.dwg_okuyucu as dwg_mod
from pafta.kat import KatPaftasi
from pafta.dwg_okuyucu import DwgDonusumHatasi


class _TempOwner:
    def __init__(self):
        self.cleaned = False

    def cleanup(self):
        self.cleaned = True


def test_dwg_reader_is_explicit_and_reports_provenance_without_touching_source(tmp_path, monkeypatch):
    source = tmp_path / "source.dwg"
    source.write_bytes(b"DWG fixture placeholder")
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    converted = tmp_path / "converted.dxf"
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    doc.saveas(converted)
    owner = _TempOwner()
    summary = {
        "reader": "ACadSharp", "source_commit": "d7fd6b0", "status": "converted_with_warnings",
        "insunits": 4, "warning_count": 1, "warning_counts": {"Warning": 1},
        "warning_samples": {"Warning": "non-geometric metadata notice"},
    }
    monkeypatch.setattr(kat_mod, "acadsharp_dxf_hazirla", lambda _: (owner, converted, summary))

    with pytest.raises(ValueError, match="açıkça seçin"):
        KatPaftasi(source, birim_zorla="mm")

    pafta = KatPaftasi(source, birim_zorla="mm", dwg_okuyucu="acadsharp")
    report = pafta.temizle(tmp_path / "result.dxf")
    assert report.dwg_okuyucu_ozeti["source_commit"] == "d7fd6b0"
    assert json.loads(report.to_json())["dwg_okuyucu_ozeti"]["reader"] == "ACadSharp"
    assert [item.kod for item in report.bulgular].count("DWG_DONUSTURULDU") == 1
    assert any(item.kod == "DWG_OKUYUCU_UYARISI" for item in report.bulgular)
    assert report.birim_insunits_kodu == 4
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash

    with pytest.raises(ValueError, match="çıkış yolu belirtin"):
        pafta.temizle()
    with pytest.raises(ValueError, match=r"\.dxf olmalıdır"):
        pafta.aks_uret(source)
    pafta.close()
    assert owner.cleaned


def test_dxf_input_keeps_existing_path_and_does_not_call_dwg_reader(tmp_path, monkeypatch):
    source = tmp_path / "input.dxf"
    ezdxf.new().saveas(source)

    def fail(_):
        raise AssertionError("DXF path must not call the optional DWG reader")

    monkeypatch.setattr(kat_mod, "acadsharp_dxf_hazirla", fail)
    pafta = KatPaftasi(source, birim_zorla="mm")
    assert pafta.dwg_okuyucu is None
    assert pafta.dwg_okuyucu_ozeti is None


def test_dwgs_are_not_accepted_as_acadsharp_output_files(tmp_path, monkeypatch):
    source = tmp_path / "input.dwg"
    source.write_bytes(b"unchanged")
    converted = tmp_path / "converted.dxf"
    ezdxf.new().saveas(converted)
    monkeypatch.setattr(
        kat_mod,
        "acadsharp_dxf_hazirla",
        lambda _: (_TempOwner(), converted, {"reader": "ACadSharp", "status": "converted", "warning_counts": {}}),
    )
    pafta = KatPaftasi(source, birim_zorla="mm", dwg_okuyucu="acadsharp")
    with pytest.raises(ValueError, match=r"\.dxf olmalıdır"):
        pafta.temizle(source)
    alias = tmp_path / "alias.dxf"
    alias.symlink_to(source)
    with pytest.raises(ValueError, match="aynı dosyaya"):
        pafta.temizle(alias)
    assert source.read_bytes() == b"unchanged"
    pafta.close()


def test_critical_reader_notice_blocks_partial_dwg_conversion(tmp_path, monkeypatch):
    source = tmp_path / "broken.dwg"
    source.write_bytes(b"unchanged")
    payload = {
        "status": "reader_error",
        "notices": [{"type": "Error", "message": "Could not read graphical entity"}],
    }
    monkeypatch.setattr(dwg_mod, "_acadsharp_command", lambda: ["reader-test-double"])
    monkeypatch.setattr(
        dwg_mod.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 2, json.dumps(payload), ""),
    )

    with pytest.raises(DwgDonusumHatasi, match="Could not read graphical entity"):
        dwg_mod.acadsharp_dxf_hazirla(source)
    assert source.read_bytes() == b"unchanged"
