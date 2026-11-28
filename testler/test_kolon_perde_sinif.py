import ezdxf
import pytest
from pafta.kat import KatPaftasi


def test_uzun_kesitler_kolon_olarak_kesinlestirilmez(tmp_path):
    doc=ezdxf.new(); doc.layers.add('KOLON')
    for x,w,h in [(0,40,60),(200,25,200),(500,30,100)]:
        doc.modelspace().add_lwpolyline([(x,0),(x+w,0),(x+w,h),(x,h)],close=True,dxfattribs={'layer':'KOLON'})
    path=tmp_path/'in.dxf';doc.saveas(path)
    r=KatPaftasi(path,birim_zorla='cm').temizle(tmp_path/'out.dxf')
    assert [x['sinif'] for x in r.dikey_elemanlar] == ['KOLON','PERDE_ADAYI','BELIRSIZ']
    assert r.kolon_sayisi == 3
    assert r.dikey_sinif_sayilari == {'KOLON':1,'PERDE_ADAYI':1,'SINIRDA_BELIRSIZ':0,'BELIRSIZ':1}


def test_ortak_katmandaki_ayni_nesne_iki_kez_siniflandirilmaz(tmp_path):
    from pafta.kat import _dikey_siniflandir
    from pafta.kolon import kolonlari_isle
    from pafta.perde import perdeleri_isle
    from pafta.birim import Ayar
    doc=ezdxf.new();doc.layers.add('ORTAK')
    p=doc.modelspace().add_lwpolyline([(0,0),(30,0),(30,180),(0,180)],close=True,dxfattribs={'layer':'ORTAK'})
    a=Ayar.olustur('cm');m=doc.modelspace()
    cols=kolonlari_isle(doc,m,['ORTAK'],a,duzelt=False).kolonlar
    walls=perdeleri_isle(doc,m,['ORTAK'],a,duzelt=False).perdeler
    result=_dikey_siniflandir(doc,cols,walls,'cm',True,['ORTAK'])
    assert len(result)==1
    assert result[0]['handle']==p.dxf.handle
    assert result[0]['sinif']=='BELIRSIZ'


@pytest.mark.parametrize(('ratio','aday'), [
    (5.999, False),
    (5.9999999999, False),
    (6.0, False),
    (6.001, False),
    (6.002, True),
])
def test_geometrik_inceleme_bandinda_oran_perde_adayi_olarak_kesinlestirilmez(ratio, aday):
    from pafta.kat import _perde_orani_adayi
    assert _perde_orani_adayi(1.0, ratio) is aday


@pytest.mark.parametrize(('ratio','expected'), [
    (5.999999999, 'SINIRDA_BELIRSIZ'),
    (6.000000001, 'SINIRDA_BELIRSIZ'),
    (5.9995, 'SINIRDA_BELIRSIZ'),
    (6.0005, 'SINIRDA_BELIRSIZ'),
    (5.998, None),
    (6.0, 'SINIRDA_BELIRSIZ'),
    (5.999, 'SINIRDA_BELIRSIZ'),
    (6.001, 'SINIRDA_BELIRSIZ'),
    (6.002, 'PERDE_ADAYI'),
])
def test_geometrik_inceleme_bandinin_ici_ve_kapsayici_sinirlari(ratio, expected):
    from pafta.perde import perde_orani_sinifla
    assert perde_orani_sinifla(1.0, ratio) == expected


def test_geometri_orani_sinir_bandinda_belirsiz_kalir(tmp_path):
    doc=ezdxf.new();doc.layers.add('KOLON')
    w,h=25.0005,150.0
    doc.modelspace().add_lwpolyline([(0,0),(w,0),(w,h),(0,h)],close=True,dxfattribs={'layer':'KOLON'})
    path=tmp_path/'in.dxf';doc.saveas(path)
    r=KatPaftasi(path,birim_zorla='cm').temizle(tmp_path/'out.dxf')
    assert r.dikey_elemanlar[0]['sinif']=='SINIRDA_BELIRSIZ'
    assert r.dikey_elemanlar[0]['yonetmelik_uygunlugu']=='DEGERLENDIRILMEDI'
    assert 'manuel geometrik inceleme bandı' in r.dikey_elemanlar[0]['gerekce']
    assert 'CAD koordinat' not in r.dikey_elemanlar[0]['gerekce']
    assert r.dikey_elemanlar[0]['olcu_guveni'] == 'KESIN'
    assert r.dikey_elemanlar[0]['birim_guveni'] == 'KULLANICI_SECIMI'


def test_zorlanan_birim_baslik_celiskisi_gizlenmez(tmp_path):
    doc=ezdxf.new(); doc.header['$INSUNITS']=4; doc.layers.add('KOLON')
    doc.modelspace().add_lwpolyline([(0,0),(40,0),(40,60),(0,60)],close=True,dxfattribs={'layer':'KOLON'})
    path=tmp_path/'in.dxf';doc.saveas(path)
    r=KatPaftasi(path,birim_zorla='cm').temizle(tmp_path/'out.dxf')
    assert r.birim_baslik=='mm'
    assert any(b.kod=='BIRIM_SECIM_BASLIK_CELISKISI' for b in r.bulgular)
    assert r.dikey_elemanlar[0]['birim_guveni']=='KULLANICI_SECIMI'


def test_bolge_kopya_handlei_kaynak_handlei_gibi_raporlanmaz():
    """İzolasyon handle'ı kaynak DXF'te başka bir nesneyle çakışabilir."""
    from pafta.kat import _dikey_siniflandir
    from pafta.kolon import KolonBilgi, KolonOlcuDurumu

    doc = ezdxf.new()
    doc.layers.add('COLUMN4')
    decoy = doc.modelspace().add_line((0, 0), (10, 0), dxfattribs={'layer': 'TEFRIS'})
    decoy.dxf.handle = '36B'
    doc.entitydb.add(decoy)
    source = doc.modelspace().add_lwpolyline(
        [(100, 200), (140, 200), (140, 140), (100, 140)],
        close=True, dxfattribs={'layer': 'COLUMN4'},
    )
    source.dxf.handle = 'C001'
    doc.entitydb.add(source)

    # The temporary analysis handle collides with a different source entity;
    # the isolation mapping identifies the actual COLUMN4 boundary.
    doc._bolge_kaynak_handle = {'36B': 'C001'}
    candidate = KolonBilgi(
        merkez=(120, 170), alan=2400,
        kutu=(100, 140, 140, 200), tur='POLYLINE',
        handle='36B', katman='COLUMN4', kose_sayisi=4,
        kisa_kenar=40, uzun_kenar=60,
        olcu_durumu=KolonOlcuDurumu.KESIN,
        geometri_noktalari=((100, 200), (140, 200), (140, 140), (100, 140)),
    )

    item = _dikey_siniflandir(doc, [candidate], [], 'cm', True, ['COLUMN4'])[0]

    assert decoy.dxftype() == 'LINE' and decoy.dxf.layer == 'TEFRIS'
    assert source.dxftype() == 'LWPOLYLINE' and source.dxf.layer == 'COLUMN4'
    assert doc.entitydb.get('36B') is decoy
    assert doc.entitydb.get('C001') is source
    assert item['handle'] == 'C001'
    assert item['kaynak_handle'] == 'C001'
    assert item['analiz_handle'] == '36B'
    assert item['kaynak_handle_guveni'] == 'DOGRULANDI'


def test_bolge_eslemesi_olmayan_handle_kaynak_kimligi_yapilmaz(tmp_path):
    import json
    doc=ezdxf.new();doc.layers.add('KOLON')
    doc.modelspace().add_lwpolyline([(0,0),(40,0),(40,60),(0,60)],close=True,dxfattribs={'layer':'KOLON'})
    source=tmp_path/'unknown_region_handle.dxf';doc.saveas(source)
    kp=KatPaftasi(source,secimler={'KOLON':['KOLON']},birim_zorla='cm',analiz_bolgesi=(-1,-1,100,100))
    # Simule a broken/missing provenance relation after isolation, without
    # allowing its temporary target handle to leak into source identity fields.
    kp.doc._bolge_kaynak_handle.clear()
    report=kp.temizle(tmp_path/'unknown_region_handle_out.dxf')
    item=report.dikey_elemanlar[0]
    assert item['handle']=='' and item['kaynak_handle']==''
    assert item['analiz_handle']
    assert item['kaynak_handle_guveni']=='BELIRSIZ'
    assert any(b.kod=='KAYNAK_HANDLE_BELIRSIZ' for b in report.bulgular)
    serialized=json.loads(report.to_json())['dikey_elemanlar'][0]
    assert serialized['handle']=='' and serialized['analiz_handle']==item['analiz_handle']


def test_minsert_kolon_raporunda_kaynak_cocuk_ve_yerlesimler_ayrilir(tmp_path):
    import json

    doc=ezdxf.new(); doc.layers.add('KOLON')
    block=doc.blocks.new('ARRAY_COLUMN')
    child=block.add_hatch(dxfattribs={'layer':'KOLON'})
    child.paths.add_polyline_path([(0,0),(30,0),(30,30),(0,30)],is_closed=True)
    insert=doc.modelspace().add_blockref('ARRAY_COLUMN',(100,100),dxfattribs={
        'layer':'0','row_count':2,'column_count':3,'row_spacing':100,'column_spacing':200,
    })
    source=tmp_path/'minsert_columns.dxf'; doc.saveas(source)

    report=KatPaftasi(source,secimler={'KOLON':['KOLON']},birim_zorla='cm').temizle(tmp_path/'out.dxf')

    assert report.kolon_sayisi == 6
    items=report.dikey_elemanlar
    assert len(items) == 6
    assert {x['kaynak_handle'] for x in items} == {child.dxf.handle}
    assert {x['kaynak_handle_guveni'] for x in items} == {'DOGRULANDI'}
    assert len({(x['analiz_handle'], x['yerlesim_kimligi']) for x in items}) == 6
    assert {x['kaynak_insert_handle'] for x in items} == {insert.dxf.handle}
    assert {x['yerlesim_kimligi'] for x in items} == {
        'r1:c1','r1:c2','r1:c3','r2:c1','r2:c2','r2:c3',
    }
    data=json.loads(report.to_json())
    assert len({x['yerlesim_kimligi'] for x in data['dikey_elemanlar']}) == 6
    assert data['tekil_dikey_geometri_adedi'] == 6

    isolated=KatPaftasi(source,secimler={'KOLON':['KOLON']},birim_zorla='cm',
                        analiz_bolgesi=(0,0,1000,1000)).temizle(tmp_path/'region_out.dxf')
    assert isolated.kolon_sayisi == 6
    assert isolated.tekil_dikey_geometri_adedi == 6
    assert {x['handle'] for x in isolated.dikey_elemanlar} == {insert.dxf.handle}
    assert {x['kaynak_handle'] for x in isolated.dikey_elemanlar} == {child.dxf.handle}
    assert {x['kaynak_insert_handle'] for x in isolated.dikey_elemanlar} == {insert.dxf.handle}
    assert {x['yerlesim_kimligi'] for x in isolated.dikey_elemanlar} == {
        'r1:c1','r1:c2','r1:c3','r2:c1','r2:c2','r2:c3',
    }
    assert all(x['analiz_handle'] for x in isolated.dikey_elemanlar)
    assert len({(x['analiz_handle'], x['yerlesim_kimligi']) for x in isolated.dikey_elemanlar}) == 6


@pytest.mark.parametrize('angle_deg', [0, 15, 30, 45, 60])
def test_dikdortgen_olcusu_esdogrusal_ara_koselerde_korunur(angle_deg):
    import math
    from pafta.geometri import dikdortgen_kenar_olculeri

    angle = math.radians(angle_deg)
    u = (math.cos(angle), math.sin(angle))
    v = (-math.sin(angle), math.cos(angle))

    def point(a, b):
        return (a * u[0] + b * v[0], a * u[1] + b * v[1])

    # A 40 x 60 rectangle with a harmless midpoint on one long edge.
    vertices = [point(0, 0), point(20, 0), point(40, 0),
                point(40, 60), point(0, 60)]
    doc = ezdxf.new()
    polyline = doc.modelspace().add_lwpolyline(vertices, close=True)

    assert dikdortgen_kenar_olculeri(polyline) == pytest.approx((40, 60))


def test_perde_wcs_dikdortgeni_esdogrusal_ara_koseyi_korur():
    import math
    from pafta.perde import _wcs_polyline_geometry

    angle = math.radians(30)
    u = (math.cos(angle), math.sin(angle))
    v = (-math.sin(angle), math.cos(angle))
    vertices = [
        (a * u[0] + b * v[0], a * u[1] + b * v[1])
        for a, b in [(0, 0), (20, 0), (40, 0), (40, 60), (0, 60)]
    ]
    doc = ezdxf.new()
    polyline = doc.modelspace().add_lwpolyline(vertices, close=True)

    geometry = _wcs_polyline_geometry(polyline)
    assert geometry is not None
    assert geometry[1] == pytest.approx((40, 60))
    assert len(geometry[0]) == 4


def test_dikdortgen_olcusu_art_arada_yinelenen_koselerde_korunur():
    from pafta.geometri import dikdortgen_kenar_olculeri

    doc = ezdxf.new()
    polyline = doc.modelspace().add_lwpolyline(
        [(0, 0), (40, 0), (40, 0), (40, 60), (0, 60)], close=True,
    )

    assert dikdortgen_kenar_olculeri(polyline) == pytest.approx((40, 60))


def test_tekrarlanan_dikdortgen_kosesi_kolon_olcusunu_belirsizlestirmez(tmp_path):
    doc = ezdxf.new()
    doc.layers.add('COLUMN4')
    source = doc.modelspace().add_lwpolyline(
        [(0, 0), (20, 0), (40, 0), (40, 60), (0, 60)],
        close=True, dxfattribs={'layer': 'COLUMN4'},
    )
    input_path = tmp_path / 'redundant_rectangle.dxf'
    doc.saveas(input_path)

    report = KatPaftasi(
        input_path,
        secimler={'KOLON': ['COLUMN4']},
        birim_zorla='cm',
    ).temizle(tmp_path / 'redundant_rectangle_out.dxf')

    item = report.dikey_elemanlar[0]
    assert item['sinif'] == 'KOLON'
    assert item['olcu_guveni'] == 'KESIN'
    assert (item['kisa_kenar'], item['uzun_kenar']) == pytest.approx((40, 60))
    assert item['merkez'] == pytest.approx((20, 30))
    assert item['kaynak_handle'] == source.dxf.handle


@pytest.mark.parametrize('vertices', [
    [(0, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)],
    [(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (1, 1), (1, 3), (0, 3)],
    [(0, 0), (1, 0), (1, 2), (2, 2), (2, 0), (3, 0), (3, 3), (0, 3)],
])
def test_l_u_t_sinirlar_dikdortgen_olcusu_olarak_kabul_edilmez(vertices):
    from pafta.geometri import dikdortgen_kenar_olculeri

    doc = ezdxf.new()
    polyline = doc.modelspace().add_lwpolyline(vertices, close=True)

    assert dikdortgen_kenar_olculeri(polyline) is None


@pytest.mark.parametrize('scale', [1e-3, 1.0, 1e3])
def test_dikdortgen_olcusu_koordinat_olcegiyle_orantili_kalir(scale):
    from pafta.geometri import dikdortgen_kenar_olculeri

    doc = ezdxf.new()
    polyline = doc.modelspace().add_lwpolyline(
        [(0, 0), (40 * scale, 0), (40 * scale, 60 * scale), (0, 60 * scale)],
        close=True,
    )

    assert dikdortgen_kenar_olculeri(polyline) == pytest.approx((40 * scale, 60 * scale))


def test_dikdortgen_olcusu_acik_bolge_ve_kendini_kesen_sinirda_uretilmez():
    from pafta.geometri import dikdortgen_kenar_olculeri

    doc = ezdxf.new()
    open_polyline = doc.modelspace().add_lwpolyline(
        [(0, 0), (40, 0), (40, 60), (0, 60)], close=False,
    )
    self_intersecting = doc.modelspace().add_lwpolyline(
        [(0, 0), (40, 60), (0, 60), (40, 0)], close=True,
    )

    assert dikdortgen_kenar_olculeri(open_polyline) is None
    assert dikdortgen_kenar_olculeri(self_intersecting) is None


def test_dikdortgen_olcusu_bulge_ve_gecersiz_geometriyi_reddeder():
    import math
    from pafta.geometri import dikdortgen_kenar_olculeri

    doc = ezdxf.new()
    invalid_bulge = doc.modelspace().add_lwpolyline(
        [(0, 0, math.nan), (40, 0, 0), (40, 60, 0), (0, 60, 0)],
        format='xyb', close=True,
    )
    curved = doc.modelspace().add_lwpolyline(
        [(0, 0, 0.2), (40, 0, 0), (40, 60, 0), (0, 60, 0)],
        format='xyb', close=True,
    )
    invalid_coordinate = doc.modelspace().add_lwpolyline(
        [(0, 0), (40, 0), (40, math.inf), (0, 60)], close=True,
    )
    skewed = doc.modelspace().add_lwpolyline(
        [(0, 0), (40, 0), (40.0001, 60), (0, 60)], close=True,
    )

    assert dikdortgen_kenar_olculeri(invalid_bulge) is None
    assert dikdortgen_kenar_olculeri(curved) is None
    assert dikdortgen_kenar_olculeri(invalid_coordinate) is None
    assert dikdortgen_kenar_olculeri(skewed) is None


@pytest.mark.parametrize("shape, expected, reflex", [
    ([(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)], "L", 1),
    ([(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)], "U", 2),
    ([(0, 0), (10, 0), (10, 3), (6, 3), (6, 10), (4, 10), (4, 3), (0, 3)], "T", 2),
])
@pytest.mark.parametrize("angle", [0, 30, 45, 90])
def test_ortogonal_bilesik_kesit_geometrisini_dondurmeden_bagimsiz_tanimlar(shape, expected, reflex, angle):
    import math
    from pafta.geometri import ortogonal_poligon_ozellikleri

    theta = math.radians(angle)
    rotated = [(x * math.cos(theta) - y * math.sin(theta),
                x * math.sin(theta) + y * math.cos(theta)) for x, y in shape]
    result = ortogonal_poligon_ozellikleri(rotated)

    assert result["sekil"] == expected
    assert result["icbukey_kose_sayisi"] == reflex
    assert result["ic_acilar_derece"].count(270.0) == reflex
    assert result["alan"] == pytest.approx(abs(sum(
        rotated[i][0] * rotated[(i + 1) % len(rotated)][1]
        - rotated[(i + 1) % len(rotated)][0] * rotated[i][1]
        for i in range(len(rotated))
    ) / 2))
    assert result["olcu_guveni"] == "GEOMETRI_KESIN"


@pytest.mark.parametrize("scale", [1e-3, 1.0, 1e3])
def test_bilesik_geometri_olcusu_sadece_ham_koordinat_olcegiyle_orantili(scale):
    from pafta.geometri import ortogonal_poligon_ozellikleri
    points = [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)]
    result = ortogonal_poligon_ozellikleri([(x * scale, y * scale) for x, y in points])
    assert result["sekil"] == "L"
    assert result["alan"] == pytest.approx(175 * scale * scale)
    assert result["kol_kalinliklari"] == pytest.approx((5 * scale, 5 * scale))


def test_l_kesitte_kol_kalinliklari_geometri_kaniti_olarak_ayri_verilir():
    from pafta.geometri import ortogonal_poligon_ozellikleri

    result = ortogonal_poligon_ozellikleri(
        [(0, 0), (8, 0), (8, 32), (20, 32), (20, 40), (0, 40)]
    )
    assert result["sekil"] == "L"
    assert result["kol_kalinliklari"] == pytest.approx((8, 8))


@pytest.mark.parametrize(("vertices", "shape", "thicknesses"), [
    ([(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)], "U", (3, 3, 3)),
    ([(0, 0), (10, 0), (10, 3), (6, 3), (6, 10), (4, 10), (4, 3), (0, 3)], "T", (2, 3)),
])
def test_u_ve_t_kesitte_yerel_kol_kalinliklari_geometrik_ozellik_olarak_verilir(vertices, shape, thicknesses):
    from pafta.geometri import ortogonal_poligon_ozellikleri
    result = ortogonal_poligon_ozellikleri(vertices)
    assert result["sekil"] == shape
    assert result["kol_kalinliklari"] == pytest.approx(thicknesses)
    assert result["kol_kalinlik_guveni"] == "KESIN_GEOMETRI"


@pytest.mark.parametrize("vertices, closed, expected", [
    ([(0, 0), (3, 3), (0, 3), (2, 0)], True, None),  # self-intersection
    ([(0, 0), (10, 0), (5, 0), (5, 10), (0, 10)], True, None),  # reversed overlapping edge
    ([(0, 0), (5, 0), (5, 5), (0, 5)], False, None),
    ([(0, 0), (5, 0), (5, 5), (0, 5)], True, "DIKDORTGEN"),
])
def test_ortogonal_poligon_tanimlayici_gecersiz_ve_bilesik_olmayan_geometriyi_aday_yapmaz(vertices, closed, expected):
    from pafta.geometri import ortogonal_poligon_ozellikleri
    result = ortogonal_poligon_ozellikleri(vertices, kapali=closed)
    if expected is not None:
        assert result is not None and result["sekil"] == expected
    else:
        assert result is None


def test_ortak_kolon_katmanindaki_bilesik_poligon_perde_sayaclarini_artirmadan_aday_raporlanir():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle
    from pafta.kolon import kolonlari_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    source = doc.modelspace().add_lwpolyline(
        [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    cols = kolonlari_isle(doc, doc.modelspace(), ["COLUMN4"], Ayar.olustur("cm"), duzelt=False)
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )

    assert len(cols.kolonlar) == 1
    assert result.perdeler == []
    assert len(result.geometrik_adaylar) == 1
    assert result.geometrik_adaylar[0]["sekil"] == "L"
    assert result.geometrik_adaylar[0]["kaynak_handle"] == source.dxf.handle
    assert result.geometrik_adaylar[0]["sinif"] == "FIZIKSEL_TUR_BELIRSIZ"


def test_ortak_katmandaki_uzun_dikdortgen_perde_geometrik_adaydir_fiziksel_sayac_degismez():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    wall_like = doc.modelspace().add_lwpolyline(
        [(0, 0), (20, 0), (20, 160), (0, 160)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    column_like = doc.modelspace().add_lwpolyline(
        [(100, 0), (140, 0), (140, 60), (100, 60)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )

    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )

    assert result.perdeler == []
    assert len(result.geometrik_adaylar) == 1
    candidate = result.geometrik_adaylar[0]
    assert candidate["kaynak_handle"] == wall_like.dxf.handle
    assert candidate["kaynak_handle"] != column_like.dxf.handle
    assert candidate["sekil"] == "DIKDORTGEN"
    assert candidate["en_boy_orani"] == pytest.approx(8.0)
    assert candidate["geometrik_sinif"] == "PERDE_ADAYI"
    assert candidate["sinif"] == "FIZIKSEL_TUR_BELIRSIZ"
    assert candidate["fiziksel_tur"] == "BELIRSIZ"


def test_ortak_katmandaki_oran_sinirinda_dikdortgen_belirsiz_aday_olarak_korunur():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    poly = doc.modelspace().add_lwpolyline(
        [(0, 0), (20, 0), (20, 120), (0, 120)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )

    assert len(result.geometrik_adaylar) == 1
    candidate = result.geometrik_adaylar[0]
    assert candidate["kaynak_handle"] == poly.dxf.handle
    assert candidate["geometrik_sinif"] == "SINIRDA_BELIRSIZ"
    assert candidate["fiziksel_tur"] == "BELIRSIZ"


def test_ortak_katman_dikdortgen_hatch_polyline_siniriyla_tek_adayda_izlenir():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    points = [(0, 0), (20, 0), (20, 160), (0, 160)]
    poly = doc.modelspace().add_lwpolyline(points, close=True, dxfattribs={"layer": "COLUMN4"})
    hatch = doc.modelspace().add_hatch(dxfattribs={"layer": "0"})
    hatch.paths.add_polyline_path(points, is_closed=True)

    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )

    assert len(result.geometrik_adaylar) == 1
    relations = result.geometrik_adaylar[0]["kaynak_iliskileri"]
    assert {relation["kaynak_handle"] for relation in relations} == {
        poly.dxf.handle, hatch.dxf.handle,
    }


def test_hatch_bilesik_polyline_siniri_ortak_katman_adayina_eklenir_ve_tekrar_sayilmaz():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    points = [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)]
    poly = doc.modelspace().add_lwpolyline(points, close=True, dxfattribs={"layer": "COLUMN4"})
    hatch = doc.modelspace().add_hatch(dxfattribs={"layer": "0"})
    hatch.paths.add_polyline_path(points, is_closed=True)
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )
    assert len(result.geometrik_adaylar) == 1
    assert {x["kaynak_handle"] for x in result.geometrik_adaylar[0]["kaynak_iliskileri"]} == {
        poly.dxf.handle, hatch.dxf.handle,
    }


def test_hatch_coklu_sinir_bilesik_kesit_olarak_kabul_edilmez_ve_bulgu_verir():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    hatch = doc.modelspace().add_hatch(dxfattribs={"layer": "COLUMN4"})
    hatch.paths.add_polyline_path([(0, 0), (10, 0), (10, 5), (0, 5)], is_closed=True)
    hatch.paths.add_polyline_path([(2, 1), (8, 1), (8, 4), (2, 4)], is_closed=True)
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )
    assert result.geometrik_adaylar == []
    assert any(b.kod == "PERDE_HATCH_COKLU_SINIR_DESTEKLENMIYOR" for b in result.bulgular)


def test_hatch_edgepath_duz_kapali_l_siniri_guvenle_cozulur():
    from pafta.perde import _duz_kapali_noktalari
    doc = ezdxf.new()
    hatch = doc.modelspace().add_hatch()
    path = hatch.paths.add_edge_path()
    vertices = [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)]
    for index, start in enumerate(vertices):
        path.add_line(start, vertices[(index + 1) % len(vertices)])
    result = _duz_kapali_noktalari(hatch)
    assert result is not None
    assert [coordinate for point in result for coordinate in point] == pytest.approx(
        [coordinate for point in vertices for coordinate in point]
    )


def test_hatch_egrili_ve_egik_ocs_sinirlari_aday_olmaz_ve_uyarilir():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle
    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    curved = doc.modelspace().add_hatch(dxfattribs={"layer": "COLUMN4"})
    edge_path = curved.paths.add_edge_path()
    edge_path.add_line((0, 0), (5, 0))
    edge_path.add_line((5, 0), (5, 15))
    edge_path.add_arc((10, 15), radius=5, start_angle=180, end_angle=0, ccw=False)
    edge_path.add_line((15, 15), (15, 20))
    tilted = doc.modelspace().add_hatch(dxfattribs={"layer": "COLUMN4", "extrusion": (0, 0.6, 0.8)})
    tilted.paths.add_polyline_path([(30, 0), (35, 0), (35, 15), (50, 15), (50, 20), (30, 20)], is_closed=True)
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )
    assert result.geometrik_adaylar == []
    assert sum(b.kod == "PERDE_HATCH_SINIRI_DESTEKLENMIYOR" for b in result.bulgular) == 2


def test_secili_olmayan_coklu_hatch_sessizce_yapisal_aday_sayilmaz():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle
    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    hatch = doc.modelspace().add_hatch(dxfattribs={"layer": "P"})
    hatch.paths.add_polyline_path([(0, 0), (10, 0), (10, 5), (0, 5)], is_closed=True)
    hatch.paths.add_polyline_path([(2, 1), (8, 1), (8, 4), (2, 4)], is_closed=True)
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )
    assert result.geometrik_adaylar == []
    warning = next(b for b in result.bulgular if b.kod == "PERDE_HATCH_KATMANI_SECILMEDI")
    assert warning.handle == hatch.dxf.handle
    assert warning.detay["katman"] == "P"


def test_insert_ortak_katman_bilesik_geometrisi_wcs_ve_kaynak_zincirini_korur():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    block = doc.blocks.new("L_SHAPE")
    child = block.add_lwpolyline(
        [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)],
        close=True, dxfattribs={"layer": "0"},
    )
    insert = doc.modelspace().add_blockref(
        "L_SHAPE", (100, 200), dxfattribs={"layer": "COLUMN4", "rotation": 30, "xscale": -2, "yscale": 2},
    )
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )
    assert len(result.geometrik_adaylar) == 1
    candidate = result.geometrik_adaylar[0]
    relation = candidate["kaynak_iliskileri"][0]
    assert candidate["sekil"] == "L"
    assert relation["kaynak_handle"] == child.dxf.handle
    assert relation["kaynak_insert_handle"] == insert.dxf.handle
    assert relation["insert_zinciri"] == [insert.dxf.handle]
    assert candidate["alan"] == pytest.approx(175 * 4)


def test_ortak_katman_minsert_yerlesimleri_ayri_geometrik_kayitlar_olarak_korunur():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    block = doc.blocks.new("L_SHAPE_ARRAY")
    block.add_lwpolyline(
        [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    doc.modelspace().add_blockref("L_SHAPE_ARRAY", (0, 0), dxfattribs={
        "layer": "COLUMN4", "row_count": 2, "column_count": 2,
        "row_spacing": 100, "column_spacing": 200,
    })
    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )
    assert len(result.geometrik_adaylar) == 4
    placements = [candidate["kaynak_iliskileri"][0]["yerlesim_kimligi"] for candidate in result.geometrik_adaylar]
    assert set(placements) == {"r1:c1", "r1:c2", "r2:c1", "r2:c2"}


def test_bolge_izolasyonu_sonrasi_insert_bilesik_kesit_orijinal_handlelarini_korur(tmp_path):
    from pafta.kat import KatPaftasi

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    block = doc.blocks.new("REGION_L")
    child = block.add_lwpolyline(
        [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    insert = doc.modelspace().add_blockref("REGION_L", (10, 10), dxfattribs={"layer": "0"})
    source_path = tmp_path / "shared_layer_insert.dxf"
    doc.saveas(source_path)

    report = KatPaftasi(
        source_path, secimler={"KOLON": ["COLUMN4"]}, birim_zorla="cm",
        analiz_bolgesi=(0, 0, 100, 100),
    ).temizle(tmp_path / "shared_layer_insert_region.dxf")
    assert len(report.geometrik_perde_adaylari) == 1
    relation = report.geometrik_perde_adaylari[0]["kaynak_iliskileri"][0]
    assert relation["kaynak_handle"] == child.dxf.handle
    assert relation["kaynak_insert_handle"] == insert.dxf.handle


def test_ortak_katman_nested_insert_sessizce_aday_yapilmaz_ve_uyarilir():
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    inner = doc.blocks.new("INNER_L")
    inner.add_lwpolyline(
        [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    outer = doc.blocks.new("OUTER_L")
    outer.add_blockref("INNER_L", (0, 0), dxfattribs={"layer": "0"})
    doc.modelspace().add_blockref("OUTER_L", (0, 0), dxfattribs={"layer": "0"})

    result = perdeleri_isle(
        doc, doc.modelspace(), [], Ayar.olustur("cm"), duzelt=False,
        ortak_katmanlar=["COLUMN4"],
    )
    assert result.geometrik_adaylar == []
    assert any(b.kod == "PERDE_IC_ICE_INSERT_DESTEKLENMIYOR" for b in result.bulgular)


def test_ortak_katman_adayi_tekrar_analizde_cogalmaz_ve_jsona_serilestirilir():
    import json
    from pafta.birim import Ayar
    from pafta.perde import perdeleri_isle
    from pafta.rapor import AnalizRaporu

    doc = ezdxf.new()
    doc.layers.add("COLUMN4")
    doc.modelspace().add_lwpolyline(
        [(0, 0), (5, 0), (5, 15), (20, 15), (20, 20), (0, 20)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    first = perdeleri_isle(doc, doc.modelspace(), [], Ayar.olustur("cm"), False, ["COLUMN4"])
    second = perdeleri_isle(doc, doc.modelspace(), [], Ayar.olustur("cm"), False, ["COLUMN4"])
    report = AnalizRaporu()
    report.geometrik_perde_adaylari = first.geometrik_adaylar
    serialized = json.loads(report.to_json())
    assert len(first.geometrik_adaylar) == len(second.geometrik_adaylar) == 1
    assert serialized["geometrik_perde_adaylari"][0]["sinif"] == "FIZIKSEL_TUR_BELIRSIZ"


def test_dikey_semantik_kapali_l_geometrisini_detay_basligina_baglar_bolgeyi_korur(tmp_path):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    for layer in ("COLUMN4", "COLUMN3", "DETAIL3"):
        doc.layers.add(layer)
    contour = doc.modelspace().add_lwpolyline(
        [(0, 0), (30, 0), (30, 255), (125, 255), (125, 285), (0, 285)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    label = doc.modelspace().add_text("SZ19", dxfattribs={"layer": "COLUMN3", "height": 10})
    label.dxf.insert = (80, 200)
    # A same-name plan label on another floor is outside the selected WCS region.
    other_floor = doc.modelspace().add_text("SZ19", dxfattribs={"layer": "COLUMN3", "height": 10})
    other_floor.dxf.insert = (5000, 5200)
    heading = doc.modelspace().add_text("SZ19 PERDE DETAYI", dxfattribs={"layer": "DETAIL3", "height": 10})
    heading.dxf.insert = (1000, 1000)
    source = tmp_path / "semantic_l_source.dxf"
    doc.saveas(source)

    report = KatPaftasi(
        source, secimler={"KOLON": ["COLUMN4"]}, birim_zorla="cm",
        analiz_bolgesi=(-10, -10, 400, 400),
    ).temizle(tmp_path / "semantic_l_result.dxf")
    item = next(x for x in report.dikey_elemanlar if x["kaynak_handle"] == contour.dxf.handle)

    assert item["geometrik_sekil"] == "L"
    assert item["sinif"] == "PERDE_ADAYI"
    assert item["sinif_guveni"] == "KAYNAK_PAFTA_ADAYI"
    assert item["kaynak_semantik_kaniti"]["etiket_handle"] == label.dxf.handle
    assert item["kaynak_semantik_kaniti"]["detay_basliklari"][0]["handle"] == heading.dxf.handle
    assert item["kaynak_semantik_kaniti"]["etiket_handle"] != other_floor.dxf.handle
    assert item["yonetmelik_uygunlugu"] == "DEGERLENDIRILMEDI"
    import json
    exported = json.loads(report.to_json())["dikey_elemanlar"]
    serialized = next(x for x in exported if x["kaynak_handle"] == contour.dxf.handle)
    assert serialized["geometrik_sekil"] == "L"
    assert serialized["kaynak_semantik_kaniti"]["detay_basliklari"][0]["handle"] == heading.dxf.handle


def test_ayni_eleman_kodu_icin_farkli_kat_detaylari_celiskirse_belirsiz_kalir(tmp_path):
    doc = ezdxf.new()
    for layer in ("COLUMN4", "COLUMN3", "DETAIL3"):
        doc.layers.add(layer)
    contour = doc.modelspace().add_lwpolyline(
        [(0, 0), (30, 0), (30, 255), (125, 255), (125, 285), (0, 285)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    label = doc.modelspace().add_text("SZ19", dxfattribs={"layer": "COLUMN3", "height": 10})
    label.dxf.insert = (80, 200)
    wall_heading = doc.modelspace().add_text("SZ19 PERDE DETAYI", dxfattribs={"layer": "DETAIL3", "height": 10})
    wall_heading.dxf.insert = (1000, 1000)
    column_heading = doc.modelspace().add_text("SZ19 KOLON DETAYI", dxfattribs={"layer": "DETAIL3", "height": 10})
    column_heading.dxf.insert = (5000, 5000)
    source = tmp_path / "semantic_conflict_source.dxf"
    doc.saveas(source)

    report = KatPaftasi(
        source, secimler={"KOLON": ["COLUMN4"]}, birim_zorla="cm",
        analiz_bolgesi=(-10, -10, 400, 400),
    ).temizle(tmp_path / "semantic_conflict_result.dxf")
    item = next(x for x in report.dikey_elemanlar if x["kaynak_handle"] == contour.dxf.handle)

    assert item["geometrik_sekil"] == "L"
    assert item["sinif"] == "BELIRSIZ"
    assert item["kaynak_semantik_kaniti"]["durum"] == "CELISKILI_DETAY_REFERANSI"
    assert {x["handle"] for x in item["kaynak_semantik_kaniti"]["detay_basliklari"]} == {
        wall_heading.dxf.handle, column_heading.dxf.handle,
    }


def test_ayni_kodun_birden_fazla_detay_kopyasi_katlar_arasinda_birlestirilmez(tmp_path):
    doc = ezdxf.new()
    for layer in ("COLUMN4", "COLUMN3", "DETAIL3"):
        doc.layers.add(layer)
    contour = doc.modelspace().add_lwpolyline(
        [(0, 0), (30, 0), (30, 255), (125, 255), (125, 285), (0, 285)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    label = doc.modelspace().add_text("SZ19", dxfattribs={"layer": "COLUMN3", "height": 10})
    label.dxf.insert = (80, 200)
    for point in ((1000, 1000), (5000, 5000)):
        heading = doc.modelspace().add_text("SZ19 PERDE DETAYI", dxfattribs={"layer": "DETAIL3", "height": 10})
        heading.dxf.insert = point
    source = tmp_path / "semantic_duplicate_details.dxf"
    doc.saveas(source)

    report = KatPaftasi(
        source, secimler={"KOLON": ["COLUMN4"]}, birim_zorla="cm",
        analiz_bolgesi=(-10, -10, 400, 400),
    ).temizle(tmp_path / "semantic_duplicate_details_result.dxf")
    item = next(x for x in report.dikey_elemanlar if x["kaynak_handle"] == contour.dxf.handle)

    assert item["sinif"] == "BELIRSIZ"
    assert item["kaynak_semantik_kaniti"]["durum"] == "BIRDEN_FAZLA_DETAY_REFERANSI"


def test_detay_basligi_olmayan_bolge_etiketi_kaydedilir_sinif_belirsiz_kalir(tmp_path):
    doc = ezdxf.new()
    for layer in ("COLUMN4", "COLUMN3"):
        doc.layers.add(layer)
    contour = doc.modelspace().add_lwpolyline(
        [(0, 0), (30, 0), (30, 255), (125, 255), (125, 285), (0, 285)],
        close=True, dxfattribs={"layer": "COLUMN4"},
    )
    label = doc.modelspace().add_text("SZ21", dxfattribs={"layer": "COLUMN3", "height": 10})
    label.dxf.insert = (80, 200)
    source = tmp_path / "semantic_unresolved_source.dxf"
    doc.saveas(source)

    report = KatPaftasi(
        source, secimler={"KOLON": ["COLUMN4"]}, birim_zorla="cm",
        analiz_bolgesi=(-10, -10, 400, 400),
    ).temizle(tmp_path / "semantic_unresolved_result.dxf")
    item = next(x for x in report.dikey_elemanlar if x["kaynak_handle"] == contour.dxf.handle)

    assert item["geometrik_sekil"] == "L"
    assert item["sinif"] == "BELIRSIZ"
    assert item["kaynak_semantik_kaniti"]["etiket_handle"] == label.dxf.handle
    assert item["kaynak_semantik_kaniti"]["durum"] == "DETAY_BULUNAMADI"
