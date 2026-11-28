import pytest

from pafta.kat import KatPaftasi
from pafta.birim import BirimBelirsizHatasi, birim_tahmin
import pafta.kat as kat_modulu
from pafta.kolon import KolonOlcuDurumu


def _sentetik_hatch_kolon_plani(path):
    import ezdxf

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    block = doc.blocks.new("SYNTHETIC_COLUMNS")
    for index in range(18):
        x = index * 500
        hatch = block.add_hatch(dxfattribs={"layer": "0"})
        hatch.paths.add_polyline_path(
            [(x, 0), (x + 300, 0), (x + 300, 300), (x, 300)],
            is_closed=True,
        )
    doc.modelspace().add_blockref("SYNTHETIC_COLUMNS", (0, 0), dxfattribs={"layer": "S-COLS"})
    doc.saveas(path)


def test_sentetik_hatch_kolonlariyla_otomatik_birim_ve_analiz(tmp_path, monkeypatch):
    source = tmp_path / "synthetic_hatch_columns.dxf"
    _sentetik_hatch_kolon_plani(source)
    with pytest.raises(BirimBelirsizHatasi, match="1 geometrik örnek"):
        KatPaftasi(source)
    pafta = KatPaftasi(source, birim_zorla="mm")
    assert pafta.doc.header["$INSUNITS"] == 4
    assert pafta.kolon_katmanlari == ["S-COLS"]
    tahmin = birim_tahmin(pafta.doc, pafta.kolon_katmanlari)
    assert tahmin.birim is None
    assert tahmin.adet == 18
    assert tahmin.fiziksel_gozlem_adedi == 18
    assert tahmin.bagimsiz_kaynak_adedi == 1
    assert tahmin.medyan == pytest.approx(300)

    bulunan = []
    gercek_islem = kat_modulu.kolonlari_isle

    def izle(*args, **kwargs):
        sonuc = gercek_islem(*args, **kwargs)
        bulunan.extend(sonuc.kolonlar)
        return sonuc

    monkeypatch.setattr(kat_modulu, "kolonlari_isle", izle)
    rapor = pafta.temizle(tmp_path / "sonuc.dxf")
    assert rapor.birim == "mm"
    assert rapor.kolon_sayisi == rapor.blok_kolon_sayisi == 18
    assert len(bulunan) == 18
    assert all(k.olcu_durumu is KolonOlcuDurumu.KESIN for k in bulunan)
    assert all(k.kisa_kenar == pytest.approx(300) and k.uzun_kenar == pytest.approx(300) for k in bulunan)


def _hatch_cizimi(sizes, *, header=4, layer="S-COLS", invalid=None, xscale=1, yscale=1):
    import ezdxf

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = header
    block = doc.blocks.new("B")
    for index, size in enumerate(sizes):
        x = index * 2000
        hatch = block.add_hatch(dxfattribs={"layer": layer})
        points = [(x, 0), (x + size, 0), (x + size, size), (x, size)]
        if invalid == "trapez":
            points[2] = (x + size * 0.8, size)
        hatch.paths.add_polyline_path(points, is_closed=invalid != "acik")
        if invalid == "egik":
            hatch.dxf.extrusion = (0, 0.6, 0.8)
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={
        "layer": "0", "rotation": 30, "xscale": xscale, "yscale": yscale,
    })
    return doc


def test_donusmus_hatch_olculeri_ve_ic_katman_birim_kanitidir():
    from pafta.birim import birim_tahmin

    doc = _hatch_cizimi([150, 155, 160, 165, 170], xscale=-2, yscale=2)
    result = birim_tahmin(doc, ["s-cols"])
    assert result.birim is None
    assert result.adet == 5
    assert result.bagimsiz_kaynak_adedi == 1
    assert result.medyan == pytest.approx(320)
    assert birim_tahmin(doc, ["OTHER"]).birim is None


@pytest.mark.parametrize("invalid", ["trapez", "acik", "egik"])
def test_gecersiz_hatch_ve_baslik_tek_basina_birim_kaniti_degil(invalid):
    from pafta.birim import birim_tahmin

    result = birim_tahmin(_hatch_cizimi([300] * 5, invalid=invalid), ["S-COLS"])
    assert result.baslik == "mm"
    assert result.birim is None
    assert result.adet == 0


def test_yetersiz_hatch_sayisi_basliga_ragmen_belirsiz():
    from pafta.birim import birim_tahmin

    result = birim_tahmin(_hatch_cizimi([300] * 4), ["S-COLS"])
    assert result.birim is None
    assert result.adet == 4


@pytest.mark.parametrize("sizes,header,kod", [
    ([300, 310, 320, 330, 340], 5, "BIRIM_BASLIK_UYUSMUYOR"),
    ([300, 310, 320, 330, 340, 30], 0, "BIRIM_GEO_TUTARSIZ"),
    ([300, 310, 320, 330, 340, 140], 4, "BIRIM_GEO_TUTARSIZ"),
])
def test_celiskili_ve_belirsiz_hatch_olculeri_birim_sectirmez(sizes, header, kod):
    from pafta.birim import birim_tahmin

    doc = _hatch_cizimi(sizes, header=header)
    for i in range(5):
        x = 30000 + i * 1000
        doc.modelspace().add_lwpolyline(
            [(x, 0), (x + 300, 0), (x + 300, 300), (x, 300)],
            close=True, dxfattribs={"layer": "S-COLS"},
        )
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.bulgular[-1].kod == kod


def test_insert_dizisinin_benzersiz_yerlesimleri_birim_ornegidir():
    from pafta.birim import birim_tahmin

    doc = _hatch_cizimi([300])
    ins = next(iter(doc.modelspace().query("INSERT")))
    ins.dxf.row_count = 2
    ins.dxf.column_count = 3
    ins.dxf.row_spacing = 1000
    ins.dxf.column_spacing = 1000
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.adet == 6
    assert result.medyan == pytest.approx(300)
    assert "1 geometrik örnek" in result.bulgular[-1].mesaj
    ins.dxf.row_spacing = 0
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.adet == 3


def test_dizi_gecersiz_geometri_ve_baslik_celiskisini_gidermez():
    from pafta.birim import birim_tahmin

    for invalid in ("egik", "trapez", "acik"):
        doc = _hatch_cizimi([300], invalid=invalid)
        ins = next(iter(doc.modelspace().query("INSERT")))
        ins.dxf.column_count = 6
        ins.dxf.column_spacing = 1000
        result = birim_tahmin(doc, ["S-COLS"])
        assert result.birim is None
        assert result.adet == 0
    doc = _hatch_cizimi([300], header=5)
    ins = next(iter(doc.modelspace().query("INSERT")))
    ins.dxf.column_count = 6
    ins.dxf.column_spacing = 1000
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.bulgular[-1].kod == "BIRIM_BELIRSIZ"


def test_tek_hatch_kaynaginin_alti_dizi_yerlesimi_bagimsiz_kanit_degil():
    from pafta.birim import birim_tahmin

    doc = _hatch_cizimi([300], header=0)
    ins = next(iter(doc.modelspace().query("INSERT")))
    ins.dxf.row_count, ins.dxf.column_count = 2, 3
    ins.dxf.row_spacing = ins.dxf.column_spacing = 1000
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.bulgular[-1].kod == "BIRIM_BELIRSIZ"


def test_ayni_yerdeki_bes_insert_bagimsiz_kanit_degil():
    from pafta.birim import birim_tahmin

    doc = _hatch_cizimi([300], header=0)
    for _ in range(4):
        doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"rotation": 30})
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.bulgular[-1].kod == "BIRIM_BELIRSIZ"


def test_farkli_blok_adlarindaki_ayni_kesit_bagimsiz_degil():
    import ezdxf

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 0
    for i in range(5):
        block = doc.blocks.new(f"B{i}")
        hatch = block.add_hatch(dxfattribs={"layer": "S-COLS"})
        hatch.paths.add_polyline_path([(0, 0), (300, 0), (300, 300), (0, 300)], is_closed=True)
        doc.modelspace().add_blockref(block.name, (i * 1000, 0))
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.adet == 5
    assert "1 geometrik örnek" in result.bulgular[-1].mesaj


def test_farkli_bes_hatch_kesiti_kokeni_belirsiz_tek_gruptur():
    result = birim_tahmin(_hatch_cizimi([300, 310, 320, 330, 340], header=0), ["S-COLS"])
    assert result.birim is None
    assert result.adet == 5
    assert result.fiziksel_gozlem_adedi == 5
    assert result.bagimsiz_kaynak_adedi == 1


def test_ayni_hatch_farkli_olceklerle_cogaltilsa_bir_kaynaktir():
    doc = _hatch_cizimi([300], header=0)
    for i in range(1, 5):
        scale = 1 + i * 0.05
        doc.modelspace().add_blockref("B", (i * 2000, 0), dxfattribs={"xscale": scale, "yscale": scale})
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert result.adet == 5
    assert "1 geometrik örnek" in result.bulgular[-1].mesaj


def test_farkli_kesitli_esmerkezli_bloklar_bes_bagimsiz_kolon_degil():
    import ezdxf

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 0
    for i, size in enumerate((300, 310, 320, 330, 340)):
        block = doc.blocks.new(f"B{i}")
        h = block.add_hatch(dxfattribs={"layer": "S-COLS"})
        h.paths.add_polyline_path([(-size, -size), (size, -size), (size, size), (-size, size)], is_closed=True)
        doc.modelspace().add_blockref(block.name, (0, 0))
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.birim is None
    assert "1 geometrik örnek" in result.bulgular[-1].mesaj


def test_insert_katmanini_devralan_hatch_birim_kanitidir():
    doc = _hatch_cizimi([300], layer="0")
    next(iter(doc.modelspace().query("INSERT"))).dxf.layer = "S-COLS"
    result = birim_tahmin(doc, ["S-COLS"])
    assert result.adet == 1
    assert result.medyan == pytest.approx(300)
    assert result.birim is None


def test_birim_kanitinda_devralma_ve_acik_sembol_katmani_ayristirilir():
    import ezdxf

    doc = ezdxf.new()
    block = doc.blocks.new("B")
    for layer, x in (("0", 0), ("G-SYMB", 1000)):
        hatch = block.add_hatch(dxfattribs={"layer": layer})
        hatch.paths.add_polyline_path([(x, 0), (x+300, 0), (x+300, 300), (x, 300)], is_closed=True)
    ins = doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"layer": "S-COLS", "column_count": 3, "column_spacing": 2000})
    assert birim_tahmin(doc, ["s-cols"]).adet == 3
    assert birim_tahmin(doc, ["G-SYMB"]).adet == 3
    assert birim_tahmin(doc, ["0"]).adet == 0
    ins.dxf.layer = "G-SYMB"
    assert birim_tahmin(doc, ["S-COLS"]).adet == 0
    assert birim_tahmin(doc, ["0"]).adet == 0
