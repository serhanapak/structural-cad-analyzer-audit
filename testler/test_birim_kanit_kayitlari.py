import ezdxf

from pafta.birim import birim_tahmin


def _doc():
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 0
    return doc


def _poly(doc, x=0):
    doc.modelspace().add_lwpolyline([(x, 0), (x+300, 0), (x+300, 300), (x, 300)], close=True, dxfattribs={"layer": "S-COLS"})


def _block(doc, name, size=300):
    block = doc.blocks.new(name)
    h = block.add_hatch(dxfattribs={"layer": "S-COLS"})
    h.paths.add_polyline_path([(0, 0), (size, 0), (size, size), (0, size)], is_closed=True)
    return block


def _result(doc):
    return birim_tahmin(doc, ["S-COLS"])


def test_cakisan_alti_polyline_tek_fiziksel_kanittir():
    doc = _doc()
    for _ in range(6):
        _poly(doc)
    r = _result(doc)
    assert r.birim is None
    assert (r.adet, r.fiziksel_gozlem_adedi, r.bagimsiz_kaynak_adedi) == (6, 1, 1)


def test_polyline_ve_es_hatch_tek_fiziksel_gozlemdir():
    doc = _doc()
    _poly(doc)
    _block(doc, "B")
    doc.modelspace().add_blockref("B", (0, 0))
    r = _result(doc)
    assert (r.adet, r.fiziksel_gozlem_adedi, r.bagimsiz_kaynak_adedi) == (2, 1, 1)


def test_ayri_alti_es_polyline_bagimsiz_fiziksel_gozlemdir():
    doc = _doc()
    for i in range(6):
        _poly(doc, i * 1000)
    r = _result(doc)
    assert r.birim == "mm"
    assert (r.adet, r.fiziksel_gozlem_adedi, r.bagimsiz_kaynak_adedi) == (6, 6, 6)


def test_bir_bloktan_alti_yerlesim_tek_kaynaktir():
    doc = _doc()
    _block(doc, "B")
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"row_count": 2, "column_count": 3, "row_spacing": 1000, "column_spacing": 1000})
    r = _result(doc)
    assert r.birim is None
    assert (r.adet, r.fiziksel_gozlem_adedi, r.bagimsiz_kaynak_adedi) == (6, 6, 1)


def test_kokeni_bilinmeyen_farkli_bloklar_olculeri_farkli_olsa_da_bagimsiz_sayilmaz():
    doc = _doc()
    for i in range(5):
        _block(doc, f"B{i}", 300 + i * 10)
        doc.modelspace().add_blockref(f"B{i}", (i * 1000, 0))
    r = _result(doc)
    assert r.birim is None
    assert (r.adet, r.fiziksel_gozlem_adedi, r.bagimsiz_kaynak_adedi) == (5, 5, 1)
