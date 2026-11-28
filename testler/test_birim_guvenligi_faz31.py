import json

import ezdxf
import pytest

from aks import main as aks_main
from pafta.birim import BirimBelirsizHatasi, birim_tahmin
from pafta.kat import KatPaftasi


def _plan(path, insunits, dimensions=(30, 60), *, count=5, axes=False):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = insunits
    for layer in ("KOLON", "KIRIS", "AKS", "PERDE"):
        doc.layers.add(layer)
    msp = doc.modelspace()
    width, height = dimensions
    for i in range(count):
        x = i * 200
        msp.add_lwpolyline(
            [(x, 0), (x + width, 0), (x + width, height), (x, height)],
            close=True,
            dxfattribs={"layer": "KOLON"},
        )
    if axes:
        msp.add_line((0, -100), (0, 200), dxfattribs={"layer": "AKS"})
        msp.add_line((-100, 0), (1000, 0), dxfattribs={"layer": "AKS"})
    doc.saveas(path)
    return path


def test_insunits_sifir_geometriyle_birim_tahminini_korur(tmp_path):
    source = _plan(tmp_path / "unset.dxf", 0)

    result = birim_tahmin(ezdxf.readfile(source), ["KOLON"])
    report = KatPaftasi(source).temizle(tmp_path / "unset-out.dxf")
    data = json.loads(report.to_json())

    assert result.birim == "cm"
    assert result.bagimsiz_kaynak_adedi == 5
    assert data["birim"] == "cm"
    assert data["birim_insunits_kodu"] == 0
    assert data["birim_secim_kaynagi"] == "OTOMATIK_GEOMETRI"
    assert data["birim_durumu"] == "OTOMATIK_GEOMETRI_BASLIK_YOK"
    assert data["birim_olcum_adedi"] == 5
    assert data["birim_fiziksel_gozlem_adedi"] == 5
    assert data["birim_bagimsiz_kaynak_adedi"] == 5
    assert "kolon_sayisi" in data and "kiris_sayisi" in data and "bulgular" in data


def test_insunits_inch_olan_geometri_cm_gibi_gorunse_de_otomatik_secim_durur(tmp_path):
    source = _plan(tmp_path / "inches.dxf", 1, (16, 24))

    result = birim_tahmin(ezdxf.readfile(source), ["KOLON"])

    assert result.birim is None
    assert result.baslik == "inch"
    assert result.bulgular[-1].kod == "BIRIM_BASLIK_DESTEKLENMIYOR"
    with pytest.raises(BirimBelirsizHatasi, match="BIRIM_BASLIK_DESTEKLENMIYOR"):
        KatPaftasi(source)


def test_insunits_mm_ile_cm_geometrisi_otomatikte_celiskili_kalir(tmp_path):
    source = _plan(tmp_path / "mm-cm-conflict.dxf", 4)

    result = birim_tahmin(ezdxf.readfile(source), ["KOLON"])

    assert result.birim is None
    assert result.bulgular[-1].kod == "BIRIM_BASLIK_UYUSMUYOR"
    with pytest.raises(BirimBelirsizHatasi):
        KatPaftasi(source)


def test_insunits_cm_ile_cm_geometrisi_otomatik_secimi_korur(tmp_path):
    source = _plan(tmp_path / "cm.dxf", 5)

    result = birim_tahmin(ezdxf.readfile(source), ["KOLON"])

    assert result.birim == "cm"
    assert result.baslik == "cm"


def test_acik_kullanici_birimi_baslik_celiskisini_ve_json_kokenini_raporlar(tmp_path):
    source = _plan(tmp_path / "forced-conflict.dxf", 4)
    report = KatPaftasi(source, birim_zorla="cm").temizle(tmp_path / "out.dxf")

    data = json.loads(report.to_json())
    assert data["birim"] == "cm"
    assert data["birim_baslik"] == "mm"
    assert data["birim_insunits_kodu"] == 4
    assert data["birim_secim_kaynagi"] == "KULLANICI_SECIMI"
    assert data["birim_durumu"] == "KULLANICI_SECIMI_BASLIK_CELISKILI"
    assert data["birim_geometrik_adayi"] == "cm"
    assert data["birim_olcum_adedi"] == 5
    assert data["birim_fiziksel_gozlem_adedi"] == 5
    assert data["birim_bagimsiz_kaynak_adedi"] == 5
    assert "kolon_sayisi" in data and "kiris_sayisi" in data and "bulgular" in data
    assert any(b["kod"] == "BIRIM_SECIM_BASLIK_CELISKISI" for b in data["bulgular"])


def test_baslikla_uyumlu_acik_birim_geometriyle_celisiyorsa_uyari_verir(tmp_path):
    source = _plan(tmp_path / "forced-mm-geometry-cm.dxf", 4)
    report = KatPaftasi(source, birim_zorla="mm").temizle(tmp_path / "out-mm.dxf")

    assert report.birim == "mm"
    assert report.birim_durumu == "KULLANICI_SECIMI_GEOMETRI_CELISKILI"
    assert report.birim_geometrik_adayi == "cm"
    assert report.birim_olcum_adedi == 5
    assert report.birim_bagimsiz_kaynak_adedi == 5
    assert any(b.kod == "BIRIM_SECIM_GEO_CELISKISI" for b in report.bulgular)


def test_desteklenmeyen_baslik_acik_birim_secimini_sessizce_gecerli_gostermez(tmp_path):
    source = _plan(tmp_path / "forced-inches.dxf", 1, (16, 24))
    report = KatPaftasi(source, birim_zorla="cm").temizle(tmp_path / "out.dxf")
    data = report.to_dict()

    assert data["birim"] == "cm"
    assert data["birim_insunits_kodu"] == 1
    assert data["birim_baslik"] == "inch"
    assert data["birim_secim_kaynagi"] == "KULLANICI_SECIMI"
    assert data["birim_durumu"] == "KULLANICI_SECIMI_BASLIK_DESTEKLENMIYOR"
    assert any(b.kod == "BIRIM_BASLIK_DESTEKLENMIYOR" for b in report.bulgular)


def test_aks_cli_acik_birim_baslik_uyarisini_gosterir(tmp_path, monkeypatch, capsys):
    source = _plan(tmp_path / "axis-conflict.dxf", 4, axes=True)
    output = tmp_path / "axis-output.dxf"
    monkeypatch.setattr(
        "sys.argv", ["aks.py", str(source), str(output), "--birim", "cm"]
    )

    aks_main()

    stdout = capsys.readouterr().out
    assert output.exists()
    assert "BIRIM_SECIM_BASLIK_CELISKISI" in stdout
    assert "DXF başlığı mm" in stdout


def test_birim_belirsizliginde_analiz_ve_fiziksel_kontrol_baslamaz(tmp_path):
    source = _plan(tmp_path / "uncertain.dxf", 4)
    output = tmp_path / "must-not-exist.dxf"

    result = birim_tahmin(ezdxf.readfile(source), ["KOLON"])
    with pytest.raises(BirimBelirsizHatasi):
        KatPaftasi(source).temizle(output)

    assert result.birim is None
    assert not output.exists()

