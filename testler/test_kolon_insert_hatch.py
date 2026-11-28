import math
import ezdxf
import pytest

from pafta.birim import Ayar
from pafta.kolon import KolonOlcuDurumu, kolonlari_isle


def _sonuc(doc):
    return kolonlari_isle(doc, doc.modelspace(), ["S-COLS"], Ayar.olustur("mm"), duzelt=False)


def _hatch(block, vertices, *, closed=True, layer="S-COLS"):
    hatch = block.add_hatch(dxfattribs={"layer": layer})
    hatch.paths.add_polyline_path(vertices, is_closed=closed)
    return hatch


def test_donusum_olculeri_ve_sembol_katmani():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(0, 0), (100, 0), (100, 200), (0, 200)])
    _hatch(block, [(1000, 0), (1100, 0), (1100, 100), (1000, 100)], layer="OTHER")
    block.add_circle((500, 500), 50, dxfattribs={"layer": "G-SYMB"})
    doc.modelspace().add_blockref("B", (1000, 2000), dxfattribs={"rotation": 90, "xscale": 2, "yscale": 3})
    result = _sonuc(doc)
    assert len(result.kolonlar) == 1
    k = result.kolonlar[0]
    assert k.merkez == pytest.approx((700, 2100))
    assert k.kutu == pytest.approx((400, 2000, 1000, 2200))
    assert (k.kisa_kenar, k.uzun_kenar, k.alan) == pytest.approx((200, 600, 120000))
    assert k.olcu_durumu is KolonOlcuDurumu.KESIN


@pytest.mark.parametrize("vertices,closed", [
    ([(0, 0), (100, 0), (80, 100), (0, 100)], True),
    ([(0, 0, 0.5), (100, 0, 0), (100, 100, 0), (0, 100, 0)], True),
    ([(0, 0), (100, 0), (100, 100), (0, 100)], False),
    ([(0, 0), (100, 0), (100, 100)], True),
])
def test_gecersiz_sinir_kolon_uretmez(vertices, closed):
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, vertices, closed=closed)
    doc.modelspace().add_blockref("B", (0, 0))
    assert _sonuc(doc).kolonlar == []


def test_coklu_sinir_ve_sifir_olcek():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    hatch = _hatch(block, [(0, 0), (100, 0), (100, 100), (0, 100)])
    hatch.paths.add_polyline_path([(10, 10), (20, 10), (20, 20), (10, 20)], is_closed=True)
    doc.modelspace().add_blockref("B", (0, 0))
    ins = doc.modelspace().add_blockref("B", (1000, 0))
    ins.dxf.xscale = 1e-7
    result = _sonuc(doc)
    assert result.kolonlar == []
    assert result.sifir_olcek_sayisi == 1


def test_sentetik_hatch_dugumunde_18_kolon():
    doc = ezdxf.new()
    block = doc.blocks.new("SYNTHETIC_COLUMNS")
    for index in range(18):
        x = index * 500
        _hatch(block, [(x, 0), (x + 300, 0), (x + 300, 300), (x, 300)])
    doc.modelspace().add_blockref("SYNTHETIC_COLUMNS", (0, 0))

    result = _sonuc(doc)
    assert len(result.kolonlar) == 18
    assert all(k.olcu_durumu is KolonOlcuDurumu.KESIN for k in result.kolonlar)
    assert all(math.isclose(k.kisa_kenar, 300, abs_tol=1e-5) and math.isclose(k.uzun_kenar, 300, abs_tol=1e-5) for k in result.kolonlar)


def test_egik_hatch_duzlemi_kesin_kolon_uretmez():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    hatch = _hatch(block, [(0, 0), (100, 0), (100, 200), (0, 200)])
    hatch.dxf.extrusion = (0, 0.6, 0.8)
    doc.modelspace().add_blockref("B", (0, 0))

    assert _sonuc(doc).kolonlar == []


def test_insert_egimi_hatch_duzlemini_egerse_reddedilir():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(0, 0), (100, 0), (100, 200), (0, 200)])
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"extrusion": (0, 0.6, 0.8)})
    assert _sonuc(doc).kolonlar == []


@pytest.mark.parametrize("xscale,yscale", [(-2, 3), (2, -3), (-2, -3)])
def test_yatay_yuksekligi_olan_hatch_negatif_olcek_ve_donusle_olculur(xscale, yscale):
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    hatch = _hatch(block, [(0, 0), (100, 0), (100, 200), (0, 200)])
    hatch.dxf.elevation = (0, 0, 50)
    doc.modelspace().add_blockref(
        "B", (1000, 2000),
        dxfattribs={"rotation": 30, "xscale": xscale, "yscale": yscale},
    )
    result = _sonuc(doc)
    assert len(result.kolonlar) == 1
    kolon = result.kolonlar[0]
    assert (kolon.kisa_kenar, kolon.uzun_kenar, kolon.alan) == pytest.approx((200, 600, 120000))
    assert kolon.olcu_durumu is KolonOlcuDurumu.KESIN


def test_karma_blokta_hatch_ve_eski_kolon_adaylari_birlikte_bulunur():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(0, 0), (100, 0), (100, 100), (0, 100)])
    block.add_lwpolyline([(300, 0), (400, 0), (400, 100), (300, 100)], close=True, dxfattribs={"layer": "S-COLS"})
    block.add_circle((650, 50), 50, dxfattribs={"layer": "S-COLS"})
    block.add_circle((900, 50), 50, dxfattribs={"layer": "G-SYMB"})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"layer": "0"})
    result = _sonuc(doc)
    assert len(result.kolonlar) == 3
    assert {k.merkez for k in result.kolonlar} == {(50, 50), (350, 50), (650, 50)}
    assert sorted(k.olcu_durumu.value for k in result.kolonlar) == ["BELIRSIZ", "BELIRSIZ", "KESIN"]


def test_karma_blokta_ayni_dikdortgen_birlesir_farkli_geometriler_kalir():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(-50, -50), (50, -50), (50, 50), (-50, 50)])
    block.add_lwpolyline([(50, 50), (50, -50), (-50, -50), (-50, 50)], close=True, dxfattribs={"layer": "S-COLS"})
    block.add_lwpolyline([(-100, -50), (100, -50), (100, 50), (-100, 50)], close=True, dxfattribs={"layer": "S-COLS"})
    block.add_circle((0, 0), 50, dxfattribs={"layer": "S-COLS"})
    doc.modelspace().add_blockref("B", (100, 200), dxfattribs={"rotation": 30, "xscale": -2, "yscale": 2})
    result = _sonuc(doc)
    assert len(result.kolonlar) == 3
    assert result.cakisik_blok_sayisi == 1
    assert sum(k.olcu_durumu is KolonOlcuDurumu.KESIN for k in result.kolonlar) == 1
    assert all(k.merkez == pytest.approx((100, 200)) for k in result.kolonlar)


def test_gecersiz_hatch_eski_kolonlari_engellemez_ve_katman_sifir_devralinir():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(0, 0), (100, 0), (100, 100), (0, 100)], closed=False)
    block.add_lwpolyline([(300, 0), (400, 0), (400, 100), (300, 100)], close=True)
    block.add_circle((650, 50), 50, dxfattribs={"layer": "G-SYMB"})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"layer": "S-COLS"})
    result = _sonuc(doc)
    assert len(result.kolonlar) == 1
    assert result.kolonlar[0].merkez == pytest.approx((350, 50))
    assert result.kolonlar[0].olcu_durumu is KolonOlcuDurumu.BELIRSIZ


def test_farkli_insertlerde_ayni_hatch_ve_polyline_kesin_adayla_birlesir():
    doc = ezdxf.new()
    first = doc.blocks.new("POLY")
    first.add_lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)], close=True)
    second = doc.blocks.new("HATCH")
    _hatch(second, [(0, 0), (100, 0), (100, 100), (0, 100)])
    doc.modelspace().add_blockref("POLY", (0, 0), dxfattribs={"layer": "S-COLS"})
    doc.modelspace().add_blockref("HATCH", (0, 0))
    result = _sonuc(doc)
    assert len(result.kolonlar) == 1
    assert result.kolonlar[0].olcu_durumu is KolonOlcuDurumu.KESIN
    assert result.kisa_kenarlar == pytest.approx([100])


def test_dort_kaynak_line_kapali_dikdortgen_kolon_olarak_izlenir():
    doc = ezdxf.new()
    msp = doc.modelspace()
    vertices = [(10.0, 20.0), (10.0, 80.0), (35.0, 80.0), (35.0, 20.0)]
    lines = [msp.add_line(vertices[i], vertices[(i + 1) % 4], dxfattribs={"layer": "S-COLS"})
             for i in (2, 0, 3, 1)]

    result = _sonuc(doc)

    assert len(result.kolonlar) == 1
    column = result.kolonlar[0]
    assert column.tur == "LINE_LOOP"
    assert column.olcu_durumu is KolonOlcuDurumu.KESIN
    assert (column.kisa_kenar, column.uzun_kenar, column.alan) == pytest.approx((25, 60, 1500))
    assert column.kaynak_handleleri == tuple(sorted(line.dxf.handle for line in lines))
    assert column.kaynak_handle == column.handle

    from pafta.kat import _dikey_siniflandir
    report_items = _dikey_siniflandir(
        doc, result.kolonlar, [], "mm", True, ["S-COLS"],
        source_doc=doc, analiz_bolgesi=(0, 0, 50, 100),
    )
    assert report_items[0]["geometri_turu"] == "LINE_LOOP"
    assert set(report_items[0]["kaynak_handleleri"]) == {line.dxf.handle for line in lines}
    for actual, expected in zip(report_items[0]["geometri_noktalari"], vertices):
        assert actual == pytest.approx(expected)


def test_dort_kaynak_line_donuk_kolonun_wcs_konturu_aynen_korunur():
    doc = ezdxf.new()
    msp = doc.modelspace()
    angle = math.radians(31.0)
    u, v = (math.cos(angle), math.sin(angle)), (-math.sin(angle), math.cos(angle))
    center = (250.0, -125.0)
    expected = [
        (center[0] + a*u[0] + b*v[0], center[1] + a*u[1] + b*v[1])
        for a, b in ((-40.0, -15.0), (40.0, -15.0), (40.0, 15.0), (-40.0, 15.0))
    ]
    lines = [msp.add_line(expected[i], expected[(i + 1) % 4], dxfattribs={"layer": "S-COLS"})
             for i in (2, 0, 3, 1)]

    result = _sonuc(doc)

    assert len(result.kolonlar) == 1
    column = result.kolonlar[0]
    assert column.tur == "LINE_LOOP"
    assert column.kaynak_handleleri == tuple(sorted(line.dxf.handle for line in lines))
    assert len(column.geometri_noktalari) == 4
    for actual, expected_point in zip(sorted(column.geometri_noktalari), sorted(expected)):
        assert actual == pytest.approx(expected_point)


@pytest.mark.parametrize("points", [
    [(0, 0), (100, 0), (100, 100)],
    [(0, 0), (100, 0), (100, 100), (0, 100), (0, 0), (100, 100)],
])
def test_acik_veya_fazla_kollu_line_sinir_kolon_uretmez(points):
    doc = ezdxf.new()
    msp = doc.modelspace()
    for a, b in zip(points, points[1:]):
        msp.add_line(a, b, dxfattribs={"layer": "S-COLS"})
    result = _sonuc(doc)
    assert result.kolonlar == []


def test_line_dikdortgeni_ayni_kapali_polyline_ile_cift_sayilmaz_ve_handlelar_korunur():
    doc = ezdxf.new()
    msp = doc.modelspace()
    vertices = [(0, 0), (100, 0), (100, 200), (0, 200)]
    polyline = msp.add_lwpolyline(vertices, close=True, dxfattribs={"layer": "S-COLS"})
    lines = [msp.add_line(vertices[i], vertices[(i + 1) % 4], dxfattribs={"layer": "S-COLS"})
             for i in range(4)]

    result = _sonuc(doc)

    assert len(result.kolonlar) == 1
    column = result.kolonlar[0]
    assert column.tur == "POLYLINE"
    assert set(column.kaynak_handleleri) == {polyline.dxf.handle, *(line.dxf.handle for line in lines)}


def test_insert_dizisi_alti_ayri_kolon_yerlestirir():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(-150, -150), (150, -150), (150, 150), (-150, 150)])
    ins = doc.modelspace().add_blockref("B", (1000, 2000), dxfattribs={
        "row_count": 2, "column_count": 3, "row_spacing": 1000, "column_spacing": 2000,
    })
    result = _sonuc(doc)
    assert len(result.kolonlar) == 6
    assert {k.merkez for k in result.kolonlar} == {
        (1000 + col * 2000, 2000 + row * 1000) for row in range(2) for col in range(3)
    }
    for k in result.kolonlar:
        x, y = k.merkez
        assert k.kutu == pytest.approx((x - 150, y - 150, x + 150, y + 150))
        assert (k.kisa_kenar, k.uzun_kenar, k.alan) == pytest.approx((300, 300, 90000))
        assert k.olcu_durumu is KolonOlcuDurumu.KESIN
        assert k.entity is ins


def test_dizi_donus_negatif_olcek_ve_katman_devralma():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(-50, -100), (50, -100), (50, 100), (-50, 100)])
    block.add_circle((400, 0), 50)
    block.add_circle((800, 0), 50, dxfattribs={"layer": "G-SYMB"})
    ins = doc.modelspace().add_blockref("B", (1000, 2000), dxfattribs={
        "layer": "S-COLS", "rotation": 90, "xscale": -2, "yscale": 3,
        "row_count": 2, "column_count": 3, "row_spacing": 1000, "column_spacing": 2000,
    })
    result = _sonuc(doc)
    kesin = [k for k in result.kolonlar if k.olcu_durumu is KolonOlcuDurumu.KESIN]
    belirsiz = [k for k in result.kolonlar if k.olcu_durumu is KolonOlcuDurumu.BELIRSIZ]
    assert len(kesin) == len(belirsiz) == 6
    expected = [(1000 - row * 1000, 2000 + col * 2000) for row in range(2) for col in range(3)]
    for x, y in expected:
        k = next(k for k in kesin if k.merkez == pytest.approx((x, y)))
        assert k.kutu == pytest.approx((x - 300, y - 100, x + 300, y + 100))
        assert (k.kisa_kenar, k.uzun_kenar, k.alan) == pytest.approx((200, 600, 120000))
        assert k.entity is ins
    assert all(k.katman == "S-COLS" for k in belirsiz)


def test_dizide_cakisan_hatch_ve_polyline_tek_kolon_olur():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    points = [(0, 0), (100, 0), (100, 100), (0, 100)]
    _hatch(block, points)
    block.add_lwpolyline(points, close=True)
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={
        "layer": "S-COLS", "row_count": 2, "column_count": 3,
        "row_spacing": 500, "column_spacing": 500,
    })
    result = _sonuc(doc)
    assert len(result.kolonlar) == 6
    assert result.cakisik_blok_sayisi == 6
    assert all(k.olcu_durumu is KolonOlcuDurumu.KESIN for k in result.kolonlar)


def test_dizide_sifira_yakin_olcek_ve_egik_hatch_reddedilir():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    hatch = _hatch(block, [(0, 0), (100, 0), (100, 100), (0, 100)])
    ins = doc.modelspace().add_blockref("B", (0, 0), dxfattribs={
        "row_count": 2, "column_count": 3, "row_spacing": 500, "column_spacing": 500,
    })
    ins.dxf.xscale = 1e-7
    result = _sonuc(doc)
    assert not result.kolonlar
    assert result.sifir_olcek_sayisi == 1
    ins.dxf.xscale = 1
    hatch.dxf.extrusion = (0, 0.6, 0.8)
    assert not _sonuc(doc).kolonlar


def test_modelspace_polyline_ve_insert_hatch_ayni_kolon_tek_sayilir():
    doc = ezdxf.new()
    points = [(0, 0), (300, 0), (300, 300), (0, 300)]
    doc.modelspace().add_lwpolyline(points, close=True, dxfattribs={"layer": "S-COLS"})
    block = doc.blocks.new("B")
    _hatch(block, points)
    doc.modelspace().add_blockref("B", (0, 0))
    result = _sonuc(doc)
    assert len(result.kolonlar) == 1
    assert result.kolonlar[0].olcu_durumu is KolonOlcuDurumu.KESIN
    assert (result.kolonlar[0].kisa_kenar, result.kolonlar[0].uzun_kenar) == pytest.approx((300, 300))


def test_modelspace_ve_insert_ayni_merkezde_farkli_sekiller_korunur():
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(-50, -50), (50, -50), (50, 50), (-50, 50)], close=True, dxfattribs={"layer": "S-COLS"})
    block = doc.blocks.new("B")
    _hatch(block, [(-100, -50), (100, -50), (100, 50), (-100, 50)])
    block.add_circle((0, 0), 50, dxfattribs={"layer": "S-COLS"})
    doc.modelspace().add_blockref("B", (0, 0))
    result = _sonuc(doc)
    assert len(result.kolonlar) == 3
    assert sum(k.olcu_durumu is KolonOlcuDurumu.KESIN for k in result.kolonlar) == 2
    assert sum(k.olcu_durumu is KolonOlcuDurumu.BELIRSIZ for k in result.kolonlar) == 1


def test_modelspace_daire_ile_insert_dairesi_birlesir_kesin_olcu_korunur():
    doc = ezdxf.new()
    doc.modelspace().add_circle((100, 200), 50, dxfattribs={"layer": "S-COLS"})
    block = doc.blocks.new("B")
    block.add_circle((0, 0), 50, dxfattribs={"layer": "S-COLS"})
    doc.modelspace().add_blockref("B", (100, 200))
    result = _sonuc(doc)
    assert len(result.kolonlar) == 1
    assert result.kolonlar[0].olcu_durumu is KolonOlcuDurumu.KESIN
    assert result.kolonlar[0].kisa_kenar == pytest.approx(100)


def test_dogrulanmamis_ust_uste_poligonlar_silinmez():
    doc = ezdxf.new()
    points = [(0, 0), (100, 0), (80, 100), (0, 100)]
    for _ in range(2):
        doc.modelspace().add_lwpolyline(points, close=True, dxfattribs={"layer": "S-COLS"})
    result = kolonlari_isle(doc, doc.modelspace(), ["S-COLS"], Ayar.olustur("mm"), duzelt=True)
    assert len(result.kolonlar) == 2
    assert len(doc.modelspace().query("LWPOLYLINE")) == 2
    assert all(k.olcu_durumu is KolonOlcuDurumu.YAKLASIK for k in result.kolonlar)


def test_donmus_negatif_olcekli_dizi_modelspace_ile_birlesir():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(-50, -100), (50, -100), (50, 100), (-50, 100)])
    ins = doc.modelspace().add_blockref("B", (1000, 2000), dxfattribs={
        "rotation": 90, "xscale": -2, "yscale": 3,
        "row_count": 2, "column_count": 3, "row_spacing": 1000, "column_spacing": 2000,
    })
    for yerlesim in ins.multi_insert():
        mat = yerlesim.matrix44()
        points = [mat.transform((x, y, 0)) for x, y in [(-50, -100), (50, -100), (50, 100), (-50, 100)]]
        doc.modelspace().add_lwpolyline([(p.x, p.y) for p in points], close=True, dxfattribs={"layer": "S-COLS"})
    result = _sonuc(doc)
    assert len(result.kolonlar) == 6
    assert result.cakisik_blok_sayisi == 6
    assert all(k.olcu_durumu is KolonOlcuDurumu.KESIN for k in result.kolonlar)


def test_secilen_insert_katmani_sifir_hatch_tarafindan_devralinir():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(0, 0), (300, 0), (300, 300), (0, 300)], layer="0")
    doc.modelspace().add_blockref("B", (1000, 2000), dxfattribs={"layer": "S-COLS"})
    result = _sonuc(doc)
    assert len(result.kolonlar) == 1
    k = result.kolonlar[0]
    assert k.katman == "S-COLS"
    assert k.merkez == pytest.approx((1150, 2150))
    assert (k.kisa_kenar, k.uzun_kenar, k.alan) == pytest.approx((300, 300, 90000))
    assert k.olcu_durumu is KolonOlcuDurumu.KESIN


def test_devralinan_katmanda_dizi_cakisma_ve_sembol_filtreleme():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    pts = [(-50, -100), (50, -100), (50, 100), (-50, 100)]
    _hatch(block, pts, layer="0")
    _hatch(block, [(1000, 0), (1100, 0), (1100, 100), (1000, 100)], layer="G-SYMB")
    block.add_lwpolyline(pts, close=True)
    block.add_circle((300, 0), 20, dxfattribs={"layer": "G-SYMB"})
    doc.modelspace().add_blockref("B", (1000, 2000), dxfattribs={
        "layer": "S-COLS", "rotation": 90, "xscale": -2, "yscale": 3,
        "row_count": 2, "column_count": 3, "row_spacing": 1000, "column_spacing": 2000,
    })
    result = _sonuc(doc)
    assert len(result.kolonlar) == 6
    assert result.cakisik_blok_sayisi == 6
    assert all(k.katman == "S-COLS" and k.olcu_durumu is KolonOlcuDurumu.KESIN for k in result.kolonlar)
    assert all((k.kisa_kenar, k.uzun_kenar, k.alan) == pytest.approx((200, 600, 120000)) for k in result.kolonlar)


@pytest.mark.parametrize("case", ["acik", "egik", "trapez"])
def test_devralinan_katmanda_gecersiz_hatch_reddedilir(case):
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    pts = [(0, 0), (100, 0), (80 if case == "trapez" else 100, 100), (0, 100)]
    hatch = _hatch(block, pts, closed=case != "acik", layer="0")
    if case == "egik":
        hatch.dxf.extrusion = (0, 0.6, 0.8)
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"layer": "S-COLS"})
    assert _sonuc(doc).kolonlar == []


def test_dis_katman_devralininca_sifir_secimi_sembolu_secmez():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    _hatch(block, [(0, 0), (300, 0), (300, 300), (0, 300)], layer="0")
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"layer": "G-SYMB"})
    result = kolonlari_isle(doc, doc.modelspace(), ["0"], Ayar.olustur("mm"), duzelt=False)
    assert result.kolonlar == []


def test_egik_insert_icinde_zli_daire_merkezi_dogru_donusur():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    block.add_circle((100, 0, 50), 20, dxfattribs={"layer": "S-COLS"})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"extrusion": (0, 0.6, 0.8)})
    k = _sonuc(doc).kolonlar[0]
    assert k.merkez == pytest.approx((-100, 30))
    assert k.olcu_durumu is KolonOlcuDurumu.BELIRSIZ


def test_egik_insert_icinde_elevationli_polyline_merkezi_dogru_donusur():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    block.add_lwpolyline([(50, -50), (150, -50), (150, 50), (50, 50)], close=True,
                         dxfattribs={"layer": "S-COLS", "elevation": 50})
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"extrusion": (0, 0.6, 0.8)})
    k = _sonuc(doc).kolonlar[0]
    assert k.merkez == pytest.approx((-100, 30))
    assert k.olcu_durumu is KolonOlcuDurumu.BELIRSIZ


@pytest.mark.parametrize("tur", ["CIRCLE", "LWPOLYLINE"])
def test_blok_ici_nesne_ocs_merkezi_insert_oncesi_donusur(tur):
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    attr = {"layer": "S-COLS", "extrusion": (0, 0.6, 0.8)}
    if tur == "CIRCLE":
        block.add_circle((100, 0, 50), 20, dxfattribs=attr)
    else:
        attr["elevation"] = 50
        block.add_lwpolyline([(50, -50), (150, -50), (150, 50), (50, 50)], close=True, dxfattribs=attr)
    doc.modelspace().add_blockref("B", (0, 0))
    k = _sonuc(doc).kolonlar[0]
    assert k.merkez == pytest.approx((-100, 30))
    assert k.olcu_durumu is KolonOlcuDurumu.BELIRSIZ


def test_egik_dizi_yukseklikli_merkezler_ve_cakismalar():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    for _ in range(2):
        block.add_circle((100, 0, 50), 20)
    block.add_circle((400, 0, 50), 20, dxfattribs={"layer": "G-SYMB"})
    ins = doc.modelspace().add_blockref("B", (0, 0), dxfattribs={
        "layer": "S-COLS", "extrusion": (0, 0.6, 0.8), "rotation": 90,
        "xscale": -2, "yscale": 3, "row_count": 2, "column_count": 3,
        "row_spacing": 500, "column_spacing": 500,
    })
    result = _sonuc(doc)
    expected = [yerlesim.matrix44().transform((100, 0, 50)) for yerlesim in ins.multi_insert()]
    assert len(result.kolonlar) == 6
    assert result.cakisik_blok_sayisi == 6
    for p in expected:
        assert any(k.merkez == pytest.approx((p.x, p.y)) for k in result.kolonlar)
    assert all(k.olcu_durumu is KolonOlcuDurumu.BELIRSIZ for k in result.kolonlar)
    assert all(k.entity is ins and k.katman == "S-COLS" for k in result.kolonlar)
