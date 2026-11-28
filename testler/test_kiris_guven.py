import ezdxf
import pytest
from pafta.birim import Ayar, OlcekModeli
from pafta.kiris import kirisleri_isle


def test_parcali_sinirlar_tek_aday_ve_kaynak_handlelari():
    doc = ezdxf.new(); m = doc.modelspace()
    lines = [m.add_line(a, b, dxfattribs={'layer': 'KIRIS'}) for a, b in [((0,0),(200,0)),((200,0),(400,0)),((0,25),(400,25))]]
    r = kirisleri_isle(doc, m, ['KIRIS'], [], Ayar.olustur('cm'), duzelt=False)
    assert len(r.eksenler) == 1
    assert len(r.belirsiz_adaylar) == 0
    assert set(r.guvenilir_adaylar[0]['kaynak_handle']) == {l.dxf.handle for l in lines}


def test_eslesmeyen_tek_cizgi_belirsiz_ve_kayip_degil():
    doc = ezdxf.new(); m = doc.modelspace(); line = m.add_line((0,0),(400,0),dxfattribs={'layer':'KIRIS'})
    r = kirisleri_isle(doc,m,['KIRIS'],[],Ayar.olustur('cm'),duzelt=False)
    assert not r.guvenilir_adaylar
    assert r.belirsiz_adaylar[0]['kaynak_handle'] == [line.dxf.handle]
    assert any(b.kod == 'KIRIS_TEK_CIZGI_BELIRSIZ' for b in r.bulgular)
    tag = r.belirsiz_adaylar[0]['kanitlar']['kaynak_etiket']
    assert tag['durum'] == 'BELIRSIZ'
    assert tag['ret_nedenleri'][0]['kod'] == 'KAYNAK_BAGLAMI_DOGRULANAMADI'
    assert tag['ret_nedenleri'][0]['alt_neden'] == 'ANALIZ_BOLGESI_YOK'

    invalid_doc = ezdxf.new()
    invalid_msp = invalid_doc.modelspace()
    invalid_msp.add_line((0, 0), (400, float('nan')), dxfattribs={'layer': 'KIRIS'})
    invalid = kirisleri_isle(
        invalid_doc, invalid_msp, ['KIRIS'], [], Ayar.olustur('cm'), duzelt=False,
    )
    assert invalid.cizgiler == []
    assert [b.kod for b in invalid.bulgular] == ['KIRIS_KOORDINAT_GECERSIZ']


def test_tekrarlanan_etiketli_kapali_aks_balonlari_kiris_ciftlerinden_ayrilir():
    import math

    doc = ezdxf.new()
    msp = doc.modelspace()
    bubble_handles = set()
    for cx in (0.0, 40.0):
        radius = 15.0
        vertices = [(cx + radius * math.cos(math.radians(30 + i * 60)),
                     radius * math.sin(math.radians(30 + i * 60))) for i in range(6)]
        lines = [msp.add_line(vertices[i], vertices[(i + 1) % 6], dxfattribs={"layer": "BEAM"})
                 for i in range(6)]
        bubble_handles.update(line.dxf.handle for line in lines)
        msp.add_text("A", dxfattribs={"layer": "AXIS_LABEL", "height": 1.0}).set_placement((cx, 0.0))

    # A separate, short but supported parallel pair remains eligible. It is
    # not removed merely because its length is small.
    real_pair = [
        msp.add_line((100.0, 0.0), (125.0, 0.0), dxfattribs={"layer": "BEAM"}),
        msp.add_line((100.0, 15.0), (125.0, 15.0), dxfattribs={"layer": "BEAM"}),
    ]
    result = kirisleri_isle(doc, msp, ["BEAM"], [], Ayar.olustur("cm"),
                            duzelt=False, kaynak_doc=doc)

    symbol_candidates = result.aks_sembolleri
    assert symbol_candidates
    assert all(set(item["kaynak_topoloji_kaniti"]["kaynak_handlelar"]) >=
               set(item["kaynak_handle"]) for item in symbol_candidates)
    assert all(item["kanitlar"]["geometri"]["durum"] == "KAPALI_AKS_SEMBOLU"
               for item in symbol_candidates)
    assert all(item["kanitlar"]["kaynak_etiket"]["durum"] == "UYGULANMAZ_SEMBOL_CEVRIMI"
               for item in symbol_candidates)
    assert all(not (bubble_handles & set(item["kaynak_handle"]))
               for item in result.guvenilir_adaylar)
    assert any(set(item["kaynak_handle"]) == {line.dxf.handle for line in real_pair}
               for item in result.guvenilir_adaylar)


def test_tek_etiketli_kapali_geometri_otomatik_sembol_diye_elenmez():
    import math

    doc = ezdxf.new()
    msp = doc.modelspace()
    radius = 15.0
    vertices = [(radius * math.cos(math.radians(30 + i * 60)),
                 radius * math.sin(math.radians(30 + i * 60))) for i in range(6)]
    lines = [msp.add_line(vertices[i], vertices[(i + 1) % 6], dxfattribs={"layer": "BEAM"})
             for i in range(6)]
    msp.add_text("A", dxfattribs={"layer": "AXIS_LABEL", "height": 1.0}).set_placement((0.0, 0.0))

    result = kirisleri_isle(doc, msp, ["BEAM"], [], Ayar.olustur("cm"),
                            duzelt=False, kaynak_doc=doc)

    assert not result.aks_sembolleri
    assert any(set(item["kaynak_handle"]) & {line.dxf.handle for line in lines}
               for item in result.guvenilir_adaylar + result.belirsiz_adaylar)


def test_tekrarlanan_acik_u_topolojisi_kirisi_korumaya_devam_edip_belirsiz_birakir():
    doc = ezdxf.new()
    msp = doc.modelspace()
    motifs = []
    for x in (0.0, 300.0, 600.0, 900.0):
        side_a = msp.add_line((x, 0.0), (x + 40.0, 0.0), dxfattribs={"layer": "BEAM"})
        side_b = msp.add_line((x, 15.0), (x + 40.0, 15.0), dxfattribs={"layer": "BEAM"})
        cap = msp.add_line((x, 0.0), (x, 15.0), dxfattribs={"layer": "BEAM"})
        motifs.append(({side_a.dxf.handle, side_b.dxf.handle}, cap.dxf.handle))
    msp.add_text("K101", dxfattribs={"layer": "BEAM", "height": 2.0}).set_placement((920.0, 7.5))

    # A genuine short pair has no repeated three-edge source topology and
    # remains a geometric candidate; no absolute length threshold is used.
    short_pair = [
        msp.add_line((1200.0, 0.0), (1225.0, 0.0), dxfattribs={"layer": "BEAM"}),
        msp.add_line((1200.0, 15.0), (1225.0, 15.0), dxfattribs={"layer": "BEAM"}),
    ]
    result = kirisleri_isle(doc, msp, ["BEAM"], [], Ayar.olustur("cm"),
                            duzelt=False, kaynak_doc=doc)

    for pair_handles, cap_handle in motifs[:3]:
        candidate = next(item for item in result.belirsiz_adaylar
                         if set(item["kaynak_handle"]) == pair_handles)
        assert candidate["geometri_turu"] == "TEKRAR_EDEN_ACIK_CEVRIM_ADAYI"
        assert candidate["kanitlar"]["geometri"]["durum"] == "TEKRAR_EDEN_ACIK_CEVRIM_TOPOLOJISI"
        assert candidate["kaynak_topoloji_kaniti"]["kapatma_cizgisi_handle"] == cap_handle
    tagged_pair = motifs[3][0]
    tagged = next(item for item in result.guvenilir_adaylar
                  if set(item["kaynak_handle"]) == tagged_pair)
    assert not tagged.get("kaynak_topoloji_kaniti")
    assert any(set(item["kaynak_handle"]) == {line.dxf.handle for line in short_pair}
               for item in result.guvenilir_adaylar)


def test_kapali_dikdortgen_lwpolyline_donuk_geometrik_kiris_adayi_olarak_korunur():
    import math

    doc = ezdxf.new()
    msp = doc.modelspace()
    angle = math.radians(30)
    u = (math.cos(angle), math.sin(angle))
    v = (-u[1], u[0])
    center = (1000.0, 800.0)
    width, length = 20.0, 300.0
    points = [
        (center[0] + a*u[0] + b*v[0], center[1] + a*u[1] + b*v[1])
        for a, b in ((-length/2, -width/2), (length/2, -width/2),
                     (length/2, width/2), (-length/2, width/2))
    ]
    poly = msp.add_lwpolyline(points, close=True, dxfattribs={"layer": "KIRIS"})

    result = kirisleri_isle(doc, msp, ["KIRIS"], [], Ayar.olustur("cm"), duzelt=False)

    assert len(result.belirsiz_adaylar) == 1
    candidate = result.belirsiz_adaylar[0]
    assert candidate["kaynak_handle"] == [poly.dxf.handle]
    assert candidate["geometri_turu"] == "KAPALI_DIKDORTGEN_POLILINE"
    assert candidate["fiziksel_tur"] == "BELIRSIZ"
    assert candidate["kesit_olculeri_ham"] == pytest.approx([width, length])
    axis = candidate["geometri"]
    assert axis[0] == pytest.approx((center[0] - length/2*u[0], center[1] - length/2*u[1]))
    assert axis[1] == pytest.approx((center[0] + length/2*u[0], center[1] + length/2*u[1]))
    assert result.guvenilir_adaylar == []


def test_acik_dortgen_lwpolyline_kiris_geometrisi_olarak_promote_edilmez():
    doc = ezdxf.new()
    msp = doc.modelspace()
    poly = msp.add_lwpolyline(
        [(0, 0), (300, 0), (300, 20), (0, 20)],
        close=False, dxfattribs={"layer": "KIRIS"},
    )
    result = kirisleri_isle(doc, msp, ["KIRIS"], [], Ayar.olustur("cm"), duzelt=False)
    assert all(poly.dxf.handle not in candidate.get("kaynak_handle", [])
               for candidate in result.belirsiz_adaylar + result.guvenilir_adaylar)
    warning = next(item for item in result.bulgular
                   if item.kod == "KIRIS_POLILINE_GEOMETRI_DESTEKLENMIYOR")
    assert warning.handle == poly.dxf.handle


def test_farkli_uzunluklu_ve_coklu_alternatifler_kesin_ciftlenmez():
    doc=ezdxf.new(); m=doc.modelspace()
    for a,b in [((0,0),(400,0)),((0,25),(400,25)),((0,-25),(400,-25)),((0,50),(100,50))]:
        m.add_line(a,b,dxfattribs={'layer':'KIRIS'})
    r=kirisleri_isle(doc,m,['KIRIS'],[],Ayar.olustur('cm'),duzelt=False)
    assert not r.guvenilir_adaylar
    assert len(r.belirsiz_adaylar) == 4


def test_kolon_mesnedinde_birlesen_acikliklar_birlestirilmez():
    doc=ezdxf.new(); m=doc.modelspace()
    for a,b in [((0,0),(200,0)),((200,0),(400,0)),((0,25),(200,25)),((200,25),(400,25))]:
        m.add_line(a,b,dxfattribs={'layer':'KIRIS'})
    r=kirisleri_isle(doc,m,['KIRIS'],[(200,12.5)],Ayar.olustur('cm'),duzelt=False)
    assert len(r.guvenilir_adaylar) == 2


def test_cakisik_cizgilerin_tum_kaynak_handlelari_korunur():
    doc=ezdxf.new(); m=doc.modelspace()
    entities=[m.add_line(a,b,dxfattribs={'layer':'KIRIS'}) for a,b in [((0,0),(400,0)),((0,0),(400,0)),((0,25),(400,25))]]
    r=kirisleri_isle(doc,m,['KIRIS'],[],Ayar.olustur('cm'),duzelt=False)
    assert set(r.guvenilir_adaylar[0]['kaynak_handle']) == {e.dxf.handle for e in entities}


def test_bolge_belgesinde_kaynak_handlelar_rapora_ulasir(tmp_path):
    from pafta.kat import KatPaftasi
    doc=ezdxf.new(); doc.layers.add('KIRIS'); b=doc.blocks.new('B')
    a=b.add_line((0,0),(400,0),dxfattribs={'layer':'KIRIS'})
    c=b.add_line((0,25),(400,25),dxfattribs={'layer':'KIRIS'})
    doc.modelspace().add_blockref('B',(10,10)); path=tmp_path/'in.dxf'; doc.saveas(path)
    r=KatPaftasi(path,birim_zorla='cm',analiz_bolgesi=(-1,-1,500,500)).temizle(tmp_path/'out.dxf')
    assert set(r.kiris_adaylari[0]['kaynak_handle']) == {a.dxf.handle,c.dxf.handle}
    assert r.kiris_adaylari[0]['kaynak_handle_guveni'] == 'DOGRULANDI'
    assert len(r.kiris_adaylari[0]['analiz_handle']) == 2


def _etiketli_kiris_analizi(lines, labels):
    doc = ezdxf.new()
    msp = doc.modelspace()
    for start, end in lines:
        msp.add_line(start, end, dxfattribs={'layer': 'KIRIS'})
    for label in labels:
        text, point, *rest = label
        attribs = {'layer': 'KIRIS', 'insert': point}
        if rest:
            attribs['rotation'] = rest[0]
        msp.add_text(text, dxfattribs=attribs)
    result = kirisleri_isle(
        doc, msp, ['KIRIS'], [], Ayar.olustur('cm'), duzelt=False,
        kaynak_doc=doc, analiz_bolgesi=(-10, -100, 2000, 500),
    )
    return doc, result


def test_kesit_notu_yazim_hassasiyeti_ayri_kanit_olarak_belirsiz_kalir():
    _, result = _etiketli_kiris_analizi(
        [((0, 0), (400, 0)), ((0, 30.1), (400, 30.1))],
        [('KZ01 (30/60)', (200, 15.05))],
    )
    candidate = result.guvenilir_adaylar[0]
    assert candidate['kanitlar']['kaynak_etiket']['durum'] == 'KAYNAKTA_ESLESTI'
    note = candidate['kanitlar']['kesit_notu']
    assert note['durum'] == 'YAZIM_HASSASIYETINDE_BELIRSIZ'
    assert note['not_genisligi'] == 30
    assert abs(note['geometrik_genislik'] - 30.1) < 1e-9
    assert note['mutlak_fark'] > 0
    assert note['gosterim_yarim_araligi'] == 0.5


def test_kesit_notu_yazim_araligi_disindaki_uyusmazligi_ayri_gosterir():
    _, result = _etiketli_kiris_analizi(
        [((0, 0), (400, 0)), ((0, 31), (400, 31))],
        [('KZ01 (30/60)', (200, 15.5))],
    )
    candidate = result.guvenilir_adaylar[0]
    assert candidate['kanitlar']['kaynak_etiket']['durum'] == 'KAYNAKTA_ESLESTI'
    note = candidate['kanitlar']['kesit_notu']
    assert note['durum'] == 'YAZIM_HASSASIYETINDE_UYUSMAZ'
    assert note['mutlak_fark'] == 1
    assert 'ölçü doğrulandı' not in note['gerekce'].lower()


def test_kesit_notu_genisligi_her_aday_icin_kendi_kaynak_cizgilerinden_hesaplanir():
    _, result = _etiketli_kiris_analizi(
        [
            ((0, 0), (400, 0)), ((0, 30.1), (400, 30.1)),
            ((1000, 100), (1400, 100)), ((1000, 140.2), (1400, 140.2)),
        ],
        [('KZ01 (30/60)', (200, 15.05)), ('KZ02 (40/60)', (1200, 120.1))],
    )
    by_tag = {
        item['kanitlar']['kaynak_etiket']['etiket']: item
        for item in result.guvenilir_adaylar
    }
    assert set(by_tag) == {'KZ01', 'KZ02'}
    assert abs(by_tag['KZ01']['kanitlar']['kesit_notu']['geometrik_genislik'] - 30.1) < 1e-9
    assert abs(by_tag['KZ02']['kanitlar']['kesit_notu']['geometrik_genislik'] - 40.2) < 1e-9
    assert by_tag['KZ01']['kanitlar']['kesit_notu']['mutlak_fark'] != by_tag['KZ02']['kanitlar']['kesit_notu']['mutlak_fark']


def test_coklu_kz_etiketi_tek_geometriye_belirsiz_birakilir():
    _, result = _etiketli_kiris_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [('KZ01 (30/60)', (200, 15)), ('KZ02 (30/60)', (200, 15))],
    )
    assert len(result.guvenilir_adaylar) == 1
    candidate = result.guvenilir_adaylar[0]
    assert candidate['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ'
    assert len(candidate['kanitlar']['kaynak_etiket']['olasi_kaynak_handlelar']) == 2
    reasons = candidate['kanitlar']['kaynak_etiket']['ret_nedenleri']
    assert [reason['kod'] for reason in reasons] == ['BIRDEN_FAZLA_OLASI_ESLESME']
    assert reasons[0]['iliski_dogrulanmadi'] is True
    assert len(reasons[0]['incelenen_text_handlelari']) == 2
    assert candidate['kanitlar']['kesit_notu']['durum'] == 'KONTROL_EDILEMEDI'

    expected = [
        ('KZ01', (200, 35), 'ETIKET_SERIT_DISINDA'),
        ('KZ01', (450, 15), 'ETIKET_BOYLAM_DISINDA'),
        ('KZ01', (200, 15), 'ETIKET_YON_UYUSMAZLIGI', 90),
    ]
    for item in expected:
        label, point, code, *rotation = item
        _, rejected = _etiketli_kiris_analizi(
            [((0, 0), (400, 0)), ((0, 30), (400, 30))],
            [(label, point, *rotation)],
        )
        evidence = rejected.guvenilir_adaylar[0]['kanitlar']['kaynak_etiket']
        assert evidence['durum'] == 'BELIRSIZ'
        assert code in [reason['kod'] for reason in evidence['ret_nedenleri']]
        assert 'ETIKET_ESLESMEDI' in [reason['kod'] for reason in evidence['ret_nedenleri']]
        assert 'ETIKET_BULUNAMADI' not in [reason['kod'] for reason in evidence['ret_nedenleri']]
        record = next(reason for reason in evidence['ret_nedenleri'] if reason['kod'] == code)
        assert record['incelenen_text_handle']
        assert len(record['kaynak_line_handlelari']) == 2
        assert record['iliski_dogrulanmadi'] is True

    _, missing = _etiketli_kiris_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))], [],
    )
    missing_reasons = missing.guvenilir_adaylar[0]['kanitlar']['kaynak_etiket']['ret_nedenleri']
    assert missing_reasons[0]['kod'] == 'ETIKET_BULUNAMADI'

    doc = ezdxf.new(); msp = doc.modelspace()
    msp.add_line((0, 0), (400, 0), dxfattribs={'layer': 'KIRIS'})
    msp.add_line((0, 30), (400, 30), dxfattribs={'layer': 'KIRIS'})
    msp.add_mtext('KZ03 (30/60)', dxfattribs={'layer': 'KIRIS', 'insert': (200, 15)})
    mtext_result = kirisleri_isle(
        doc, msp, ['KIRIS'], [], Ayar.olustur('cm'), duzelt=False,
        kaynak_doc=doc, analiz_bolgesi=(-10, -100, 2000, 500),
    )
    mtext_tag = mtext_result.guvenilir_adaylar[0]['kanitlar']['kaynak_etiket']
    assert mtext_tag['durum'] == 'BELIRSIZ'
    assert mtext_tag['ret_nedenleri'][0]['kod'] == 'KAYNAK_BAGLAMI_DOGRULANAMADI'
    assert mtext_tag['ret_nedenleri'][0]['kaynak_text_handlelari']

    doc = ezdxf.new(); msp = doc.modelspace()
    msp.add_line((0, 0), (400, 0), dxfattribs={'layer': 'KIRIS'})
    msp.add_line((0, 30), (400, 30), dxfattribs={'layer': 'KIRIS'})
    block = doc.blocks.new('NESTED_KZ')
    block.add_text('KZ04 (30/60)', dxfattribs={'layer': 'KIRIS', 'insert': (200, 15)})
    msp.add_blockref('NESTED_KZ', (0, 0))
    nested_result = kirisleri_isle(
        doc, msp, ['KIRIS'], [], Ayar.olustur('cm'), duzelt=False,
        kaynak_doc=doc, analiz_bolgesi=(-10, -100, 2000, 500),
    )
    nested_tag = nested_result.guvenilir_adaylar[0]['kanitlar']['kaynak_etiket']
    assert nested_tag['durum'] == 'BELIRSIZ'
    assert nested_tag['ret_nedenleri'][0]['kod'] == 'ETIKET_BULUNAMADI'
    assert nested_tag['ret_nedenleri'][0]['desteklenen_etiket_kapsami'].endswith('INSERT_ici_etiketler_eslestirilmez')

    _, unresolved_anchor = _etiketli_kiris_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [('KZ05 (30/60)', (float('nan'), 15))],
    )
    unresolved_tag = unresolved_anchor.guvenilir_adaylar[0]['kanitlar']['kaynak_etiket']
    assert unresolved_tag['durum'] == 'BELIRSIZ'
    assert unresolved_tag['ret_nedenleri'][0]['kod'] == 'KAYNAK_BAGLAMI_DOGRULANAMADI'
    assert 'ETIKET_BULUNAMADI' not in [r['kod'] for r in unresolved_tag['ret_nedenleri']]


def test_eksik_ve_gecersiz_kesit_notu_etiket_ve_geometri_eslestirmesini_yukseltmez():
    _, result = _etiketli_kiris_analizi(
        [
            ((0, 0), (400, 0)), ((0, 30), (400, 30)),
            ((1000, 100), (1400, 100)), ((1000, 130), (1400, 130)),
        ],
        [('KZ01', (200, 15)), ('KZ02 (30/abc)', (1200, 115))],
    )
    by_tag = {
        item['kanitlar']['kaynak_etiket']['etiket']: item
        for item in result.guvenilir_adaylar
    }
    assert set(by_tag) == {'KZ01', 'KZ02'}
    assert all(item['kanitlar']['kesit_notu']['durum'] == 'OLCU_NOTU_YOK' for item in by_tag.values())
    assert all(item['kanitlar']['fiziksel_kiris_dogrulandi'] is False for item in by_tag.values())


def test_kesit_notu_kaniti_json_raporunda_geriye_donuk_alanlari_korur():
    import json
    from pafta.rapor import AnalizRaporu

    _, result = _etiketli_kiris_analizi(
        [((0, 0), (400, 0)), ((0, 30.1), (400, 30.1))],
        [('KZ01 (30/60)', (200, 15.05))],
    )
    _, rejected = _etiketli_kiris_analizi(
        [((1000, 0), (1400, 0)), ((1000, 30), (1400, 30))],
        [('KZ02 (30/60)', (1200, 35))],
    )
    report = AnalizRaporu(kiris_sayisi=1, guvenilir_kiris_sayisi=1)
    report.kiris_adaylari = (result.guvenilir_adaylar + result.belirsiz_adaylar
                             + rejected.guvenilir_adaylar + rejected.belirsiz_adaylar)
    encoded = json.loads(report.to_json())
    candidate = encoded['kiris_adaylari'][0]
    assert candidate['kanitlar']['kesit_notu']['durum'] == 'YAZIM_HASSASIYETINDE_BELIRSIZ'
    assert candidate['kanitlar']['kaynak_etiket']['etiket'] == 'KZ01'
    assert candidate['kanitlar']['fiziksel_kiris_dogrulandi'] is False
    assert encoded['kiris_sayisi'] == 1
    assert encoded['guvenilir_kiris_sayisi'] == 1
    rejected_candidate = encoded['kiris_adaylari'][1]
    tag = rejected_candidate['kanitlar']['kaynak_etiket']
    assert tag['durum'] == 'BELIRSIZ'
    assert tag['ret_nedenleri'][0]['kod'] == 'ETIKET_SERIT_DISINDA'
    assert tag['ret_nedenleri'][0]['incelenen_text_handle']
    assert tag['ret_nedenleri'][0]['kaynak_line_handlelari'] == rejected_candidate['kaynak_handle']


def _ikinci_asama_analizi(lines, labels, *, birim='cm', scale=1.0, insunits=0, merkezler=None, region=None):
    """Build paired source lines and TEXT labels for the non-authoritative review pass."""
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new()
    doc.header['$INSUNITS'] = insunits
    msp = doc.modelspace()
    for start, end in lines:
        msp.add_line((start[0] * scale, start[1] * scale),
                     (end[0] * scale, end[1] * scale),
                     dxfattribs={'layer': 'KIRIS'})
    for spec in labels:
        text = msp.add_text(spec['text'], dxfattribs={
            'layer': spec.get('layer', 'KIRIS'),
            'insert': (spec['point'][0] * scale, spec['point'][1] * scale),
            'height': spec.get('height', 10.0) * scale,
            'rotation': spec.get('rotation', 0.0),
            'width': spec.get('width_factor', 1.0),
        })
        if spec.get('alignment') == 'MIDDLE_CENTER':
            text.set_placement(
                (spec['point'][0] * scale, spec['point'][1] * scale),
                align=TextEntityAlignment.MIDDLE_CENTER,
            )
    if region is None:
        region = (-100, -200, 2000, 1000)
    region = tuple(value * scale for value in region)
    result = kirisleri_isle(
        doc, msp, ['KIRIS'], [tuple(v * scale for v in c) for c in (merkezler or [])],
        Ayar.olustur(birim), duzelt=False, kaynak_doc=doc, analiz_bolgesi=region,
    )
    return doc, result


def _tum_kiris_adaylari(result):
    return result.guvenilir_adaylar + result.belirsiz_adaylar


def _etiket_ikinci_asama(candidate):
    return candidate['kanitlar']['kaynak_etiket']['ikinci_asama']


def test_ikinci_asama_ic_serit_etiketini_kesin_karardan_ayri_tutar():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, 15), 'height': 10}],
    )
    candidate = _tum_kiris_adaylari(result)[0]
    evidence = candidate['kanitlar']['kaynak_etiket']
    assert evidence['durum'] == 'KAYNAKTA_ESLESTI'
    assert evidence['etiket'].strip() == 'KZ01'
    assert evidence['ikinci_asama']['oneriler'] == []


def test_ikinci_asama_serit_disindaki_yatay_text_govdesini_oneri_yapar():
    import json
    from pafta.rapor import AnalizRaporu

    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, -5), 'height': 10}],
    )
    candidate = _tum_kiris_adaylari(result)[0]
    assert candidate['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ'
    second = _etiket_ikinci_asama(candidate)
    assert second['durum'] == 'ONERI_BELIRSIZ'
    assert second['oneriler'][0]['text_govdesi_seritle_kesisiyor'] is True
    assert second['oneriler'][0]['text_ankraji_serit_disinda'] is True
    assert second['oneriler'][0]['iliski_dogrulanmadi'] is True
    report = AnalizRaporu(kiris_sayisi=1)
    report.kiris_adaylari = [candidate]
    serialized = json.loads(report.to_json())['kiris_adaylari'][0]['kanitlar']['kaynak_etiket']
    assert serialized['durum'] == 'BELIRSIZ'
    assert serialized['ikinci_asama']['oneriler'][0]['fiziksel_kiris_dogrulandi'] is False
    diagnostic = serialized['ikinci_asama']['yakinlik_diagnostigi'][0]
    assert diagnostic['durum'] == 'DENEYSEL_YAKINLIK_DIAGNOSTIGI'
    assert diagnostic['esik_uygulandi'] is False
    assert diagnostic['bosluk_yukseklige_orani'] is not None


def test_ikinci_asama_serit_disindaki_dusuk_text_donusunu_ve_hizalamayi_kullanir():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (0, 400)), ((30, 0), (30, 400))],
        [{'text': 'KZ01 (30/60)', 'point': (35, 200), 'height': 10, 'rotation': 90}],
    )
    candidate = _tum_kiris_adaylari(result)[0]
    suggestion = _etiket_ikinci_asama(candidate)['oneriler'][0]
    assert suggestion['metin_donus_acisi'] == 90
    assert suggestion['metin_yuksekligi_ham'] == 10
    assert suggestion['metin_hizalama'] == {'yatay': 0, 'dusey': 0}
    assert suggestion['yon_farki_derece'] == 0


def test_ikinci_asama_boyuna_siniri_asan_ankraji_metin_govdesiyle_degerlendirir():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (405, 15), 'height': 10, 'rotation': 180}],
    )
    candidate = _tum_kiris_adaylari(result)[0]
    suggestion = _etiket_ikinci_asama(candidate)['oneriler'][0]
    assert suggestion['boyuna_ankraj_farki_ham'] == 5
    assert suggestion['text_govdesi_boyuna_araligi_ham'][0] < suggestion['aday_boyuna_araligi_ham'][1]
    assert suggestion['text_govdesi_seritle_kesisiyor'] is True


def test_ikinci_asama_text_govdesi_kesisimini_ankrajdan_ayri_kaydeder():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, -5), 'height': 10, 'rotation': 0}],
    )
    candidate = _tum_kiris_adaylari(result)[0]
    suggestion = _etiket_ikinci_asama(candidate)['oneriler'][0]
    assert suggestion['ankraj_dik_farki_ham'] > suggestion['serit_yari_genisligi_ham']
    assert suggestion['ankraj_serit_farki_ham'] > 0
    assert suggestion['text_govdesi_aabb_wcs'] is not None
    assert suggestion['text_govdesi_kontrol_zarfi_aabb_wcs'] is not None
    assert suggestion['text_bbox_yontemi'] == 'EZDXF_TEXTPATH_KONTROL_ZARFI_YAKLASIK'
    assert suggestion['metin_yuksekligi_ham'] == 10
    assert suggestion['metin_genislik_carpani'] == 1


def test_ikinci_asama_iki_yakin_paralel_kiriste_etiketi_belirsiz_birakir():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30)),
         ((0, 130), (400, 130)), ((0, 160), (400, 160))],
        [{'text': 'KZ01 (30/60)', 'point': (200, 80), 'height': 150, 'alignment': 'MIDDLE_CENTER'}],
    )
    candidates = _tum_kiris_adaylari(result)
    proposals = [p for c in candidates for p in _etiket_ikinci_asama(c)['oneriler']]
    assert len(candidates) == 2
    assert len(proposals) == 2
    assert {p['aday_eslesme_sayisi'] for p in proposals} == {2}
    assert all(p['durum'] == 'BIRDEN_COK_ADAY_BELIRSIZ' for p in proposals)
    assert all(c['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ' for c in candidates)


def test_ikinci_asama_birlesim_noktasindaki_etiketi_iki_kiris_adayina_kesin_baglamaz():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (200, 0)), ((0, 30), (200, 30)),
         ((200, 0), (400, 0)), ((200, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, 65), 'height': 120, 'alignment': 'MIDDLE_CENTER'}],
        merkezler=[(200, 15)],
    )
    candidates = _tum_kiris_adaylari(result)
    proposals = [p for c in candidates for p in _etiket_ikinci_asama(c)['oneriler']]
    assert len(candidates) == 2
    assert len(proposals) == 2
    assert all(p['durum'] == 'BIRDEN_COK_ADAY_BELIRSIZ' for p in proposals)
    assert all(c['kanitlar']['kaynak_etiket']['durum'] != 'KAYNAKTA_ESLESTI' for c in candidates)


def test_ikinci_asama_yanlis_yonlu_etiketi_oneriye_almaz():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, -5), 'height': 10, 'rotation': 90}],
    )
    candidate = _tum_kiris_adaylari(result)[0]
    assert candidate['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ'
    assert _etiket_ikinci_asama(candidate)['oneriler'] == []


def test_ikinci_asama_uzak_etiket_icin_oneri_uretmez():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (1600, 700), 'height': 10}],
    )
    assert _etiket_ikinci_asama(_tum_kiris_adaylari(result)[0])['oneriler'] == []


def test_ikinci_asama_tek_textin_alternatif_adaylarini_kesin_eslesme_saymaz():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30)),
         ((0, 130), (400, 130)), ((0, 160), (400, 160))],
        [{'text': 'KZ01 (30/60)', 'point': (200, 80), 'height': 150, 'alignment': 'MIDDLE_CENTER'}],
    )
    candidates = _tum_kiris_adaylari(result)
    handles = {p['etiket_kaynak_handle'] for c in candidates for p in _etiket_ikinci_asama(c)['oneriler']}
    assert len(handles) == 1
    assert all(c['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ' for c in candidates)
    assert all(c['kanitlar']['fiziksel_kiris_dogrulandi'] is False for c in candidates)


def test_ikinci_asama_mm_cm_m_olceklerinde_ayni_geometrik_karari_verir():
    cases = [('cm', 1.0, 5), ('mm', 10.0, 4), ('m', 0.01, 6)]
    normalized = []
    for unit, scale, code in cases:
        _, result = _ikinci_asama_analizi(
            [((0, 0), (400, 0)), ((0, 30), (400, 30))],
            [{'text': 'KZ01 (30/60)', 'point': (200, -5), 'height': 10}],
            birim=unit, scale=scale, insunits=code,
        )
        candidate = _tum_kiris_adaylari(result)[0]
        item = _etiket_ikinci_asama(candidate)['oneriler'][0]
        normalized.append((item['durum'], item['ankraj_serit_farki_ham'] / scale,
                           item['text_govdesi_seritle_kesisiyor']))
    assert all(x[0] == 'ONERI_BELIRSIZ' and x[2] for x in normalized)
    assert max(x[1] for x in normalized) - min(x[1] for x in normalized) < 1e-9


def test_ikinci_asama_birim_celiskisinde_yalniz_ham_birim_onerisi_verir():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, -5), 'height': 10}],
        birim='cm', insunits=4,
    )
    candidate = _tum_kiris_adaylari(result)[0]
    evidence = candidate['kanitlar']['kaynak_etiket']
    suggestion = _etiket_ikinci_asama(candidate)['oneriler'][0]
    assert evidence['durum'] == 'BELIRSIZ'
    assert suggestion['birim_baglam']['baslik_birim_celiskisi'] is True
    assert suggestion['birim_baglam']['fiziksel_yorum'] == 'YAPILMADI'
    assert suggestion['birim_baglam']['koordinat_bazisi'] == 'HAM_DXF_BIRIMI'
    assert candidate['kanitlar']['fiziksel_kiris_dogrulandi'] is False


def test_ikinci_asama_otomatik_birim_belirsizligi_varsayimiyla_kesinlik_uretmez():
    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, -5), 'height': 10}],
        birim='cm', insunits=0,
    )
    candidate = _tum_kiris_adaylari(result)[0]
    suggestion = _etiket_ikinci_asama(candidate)['oneriler'][0]
    assert suggestion['durum'] == 'ONERI_BELIRSIZ'
    assert suggestion['birim_baglam']['baslik_birim_celiskisi'] is None
    assert suggestion['birim_baglam']['fiziksel_yorum'] == 'YAPILMADI'
    assert candidate['kanitlar']['kaynak_etiket']['durum'] != 'KAYNAKTA_ESLESTI'


def test_ikinci_asama_mevcut_kesin_eslesmeleri_ve_json_sozlesmesini_korur():
    import json
    from pafta.rapor import AnalizRaporu

    _, result = _ikinci_asama_analizi(
        [((0, 0), (400, 0)), ((0, 30), (400, 30)),
         ((1000, 0), (1400, 0)), ((1000, 30), (1400, 30))],
        [{'text': 'KZ01 (30/60)', 'point': (200, 15), 'height': 10},
         {'text': 'KZ02 (30/60)', 'point': (1200, 15), 'height': 10}],
    )
    candidates = _tum_kiris_adaylari(result)
    assert {c['kanitlar']['kaynak_etiket']['durum'] for c in candidates} == {'KAYNAKTA_ESLESTI'}
    report = AnalizRaporu(kiris_sayisi=2, guvenilir_kiris_sayisi=2)
    report.kiris_adaylari = candidates
    payload = json.loads(report.to_json())
    assert payload['kiris_sayisi'] == 2
    assert payload['guvenilir_kiris_sayisi'] == 2
    assert len(payload['kiris_adaylari']) == 2
    for item in payload['kiris_adaylari']:
        tag = item['kanitlar']['kaynak_etiket']
        assert tag['durum'] == 'KAYNAKTA_ESLESTI'
        assert 'etiket' in tag and 'kaynak_handle' in tag
        assert 'ikinci_asama' in tag
        assert item['kanitlar']['fiziksel_kiris_dogrulandi'] is False


def _ikinci_asama_kontrollu_frame(*, angle=0, station=200, offset=7, height=10,
                                 width=1, text_rotation=None, alignment=None,
                                 oblique=0, generation=0, extrusion=(0, 0, 1),
                                 scale=1, second_frame=None):
    import math
    from pafta.kiris import _ikinci_asama_etiket_kaniti, _text_aabb_wcs, _text_kontrol_zarfi_wcs

    doc = ezdxf.new()
    doc.header['$INSUNITS'] = {1: 4, 10: 4, 0.1: 6}.get(scale, 0)
    msp = doc.modelspace()
    radians = math.radians(angle)
    u = (math.cos(radians), math.sin(radians))
    n = (-u[1], u[0])
    point = (station * u[0] + offset * n[0], station * u[1] + offset * n[1])
    text = msp.add_text('KZ01 (30/60)', dxfattribs={
        'layer': 'KIRIS', 'insert': (point[0] * scale, point[1] * scale),
        'height': height * scale, 'width': width,
        'rotation': angle if text_rotation is None else text_rotation,
        'oblique': oblique, 'text_generation_flag': generation,
        'extrusion': extrusion,
    })
    if alignment == 'MIDDLE_CENTER':
        from ezdxf.enums import TextEntityAlignment
        text.set_placement(text.dxf.insert, align=TextEntityAlignment.MIDDLE_CENTER)
    elif alignment == 'ALIGNED':
        from ezdxf.enums import TextEntityAlignment
        p2 = (text.dxf.insert.x + 100 * scale * u[0], text.dxf.insert.y + 100 * scale * u[1])
        text.set_placement(text.dxf.insert, p2, TextEntityAlignment.ALIGNED)
    text_geometry = _text_kontrol_zarfi_wcs(text)
    label = {
        'etiket': 'KZ01', 'metin': text.dxf.text, 'kaynak_handle': text.dxf.handle,
        'katman': 'KIRIS', 'koordinat': tuple(text.ocs().to_wcs(text.dxf.insert))[:2],
        'aci': angle if text_rotation is None else text_rotation,
        'entity_type': 'TEXT', 'text_aabb_wcs': _text_aabb_wcs(text),
        'text_kontrol_zarfi_wcs': text_geometry,
        'yukseklik': height * scale, 'genislik_carpani': width,
        'hizalama': {'yatay': text.dxf.get('halign', 0), 'dusey': text.dxf.get('valign', 0)},
        'kesit_notu': (30.0, 60.0),
    }
    candidate = {
        'geometri': ((0.0, 0.0), (400.0 * scale * u[0], 400.0 * scale * u[1])),
        'kaynak_handle': ['L1', 'L2'],
        'kanitlar': {'kaynak_etiket': {'durum': 'BELIRSIZ'}},
    }
    frames = {0: ((0.0, 0.0), u, n, 0.0, 400.0 * scale, 15.0 * scale, 'KIRIS')}
    candidates = [candidate]
    if second_frame is not None:
        p2 = (0.0, second_frame * scale)
        candidates.append({
            'geometri': (p2, (400.0 * scale, p2[1])), 'kaynak_handle': ['L3', 'L4'],
            'kanitlar': {'kaynak_etiket': {'durum': 'BELIRSIZ'}},
        })
        frames[1] = (p2, (1.0, 0.0), (0.0, 1.0), 0.0, 400.0 * scale, 15.0 * scale, 'KIRIS')
    _ikinci_asama_etiket_kaniti(candidates, [label], frames, {},
                               (-1000 * scale, -1000 * scale, 2000 * scale, 2000 * scale),
                               doc, 'cm')
    return candidates, label


@pytest.mark.parametrize('angle', [15, 30, 45, 60])
def test_ikinci_asama_oblik_kiris_ve_donuk_text_yerel_zarfi_kullanir(angle):
    candidates, _ = _ikinci_asama_kontrollu_frame(angle=angle)
    tag = candidates[0]['kanitlar']['kaynak_etiket']
    assert tag['durum'] == 'BELIRSIZ'
    assert tag['ikinci_asama']['oneriler'][0]['durum'] == 'ONERI_BELIRSIZ'
    assert tag['ikinci_asama']['oneriler'][0]['text_bbox_yontemi'] == 'EZDXF_TEXTPATH_KONTROL_ZARFI_YAKLASIK'
    assert tag['ikinci_asama']['oneriler'][0]['fiziksel_kiris_dogrulandi'] is False


def test_ikinci_asama_oblik_textte_wcs_aabb_yapay_kesisimi_onermez():
    candidates, label = _ikinci_asama_kontrollu_frame(angle=45, offset=25)
    candidate = candidates[0]
    tag = candidate['kanitlar']['kaynak_etiket']
    # The old world-axis AABB expands across the beam strip, but the transformed
    # text control envelope remains outside it; no geometric recommendation is made.
    xmin, ymin, xmax, ymax = label['text_aabb_wcs']
    p, u, n, *_ = (0.0, 0.0), (2**-0.5, 2**-0.5), (-2**-0.5, 2**-0.5)
    old_offsets = [(x-p[0])*n[0] + (y-p[1])*n[1] for x, y in ((xmin,ymin),(xmin,ymax),(xmax,ymin),(xmax,ymax))]
    assert min(old_offsets) <= 15 and max(old_offsets) >= -15
    assert tag['ikinci_asama']['oneriler'] == []
    diagnostic = tag['ikinci_asama']['yakinlik_diagnostigi'][0]
    assert diagnostic['koridora_en_kisa_bosluk_ham'] > 0
    assert diagnostic['esik_uygulandi'] is False


def test_ikinci_asama_yakin_paralel_kirislerde_esiksiz_alternatifleri_gosterir():
    candidates, _ = _ikinci_asama_kontrollu_frame(
        angle=0, offset=21, height=20, alignment='MIDDLE_CENTER', second_frame=42,
    )
    proposals = [c['kanitlar']['kaynak_etiket']['ikinci_asama']['oneriler'] for c in candidates]
    assert len(candidates) == 2
    assert all(len(items) == 1 for items in proposals)
    assert all(item[0]['durum'] == 'BIRDEN_COK_ADAY_BELIRSIZ' for item in proposals)
    assert all(item[0]['aday_eslesme_sayisi'] == 2 for item in proposals)
    assert all(c['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ' for c in candidates)


def test_ikinci_asama_yakinlik_orani_olcekten_bagimsiz_tanisal_veridir():
    values = []
    for scale in (0.1, 1.0, 10.0):
        candidates, _ = _ikinci_asama_kontrollu_frame(scale=scale, offset=20, height=10)
        diagnostic = candidates[0]['kanitlar']['kaynak_etiket']['ikinci_asama']['yakinlik_diagnostigi'][0]
        values.append(diagnostic['bosluk_yukseklige_orani'])
        assert diagnostic['esik_uygulandi'] is False
        assert diagnostic['durum'] == 'DENEYSEL_YAKINLIK_DIAGNOSTIGI'
        assert diagnostic['birim_baglam']['koordinat_bazisi'] == 'HAM_DXF_BIRIMI'
        assert diagnostic['birim_baglam']['fiziksel_yorum'] == 'YAPILMADI'
        assert candidates[0]['kanitlar']['kaynak_etiket']['ikinci_asama']['oneriler'] == []
    assert max(values) - min(values) < 1e-9


def test_ikinci_asama_width_oblique_mirror_ve_alignment_metni_geometriye_katar():
    plain, _ = _ikinci_asama_kontrollu_frame(width=1, offset=7)
    styled, _ = _ikinci_asama_kontrollu_frame(
        width=1.8, offset=7, oblique=12, generation=2, alignment='MIDDLE_CENTER',
    )
    a = plain[0]['kanitlar']['kaynak_etiket']['ikinci_asama']['oneriler'][0]
    b = styled[0]['kanitlar']['kaynak_etiket']['ikinci_asama']['oneriler'][0]
    assert a['text_govdesi_boyuna_araligi_ham'] != b['text_govdesi_boyuna_araligi_ham']
    assert a['text_govdesi_dik_araligi_ham'] != b['text_govdesi_dik_araligi_ham']


def test_ikinci_asama_align_pointli_aligned_text_donusumu_kullanir():
    candidates, _ = _ikinci_asama_kontrollu_frame(alignment='ALIGNED')
    tag = candidates[0]['kanitlar']['kaynak_etiket']
    assert tag['ikinci_asama']['oneriler']
    assert tag['ikinci_asama']['oneriler'][0]['metin_hizalama']['yatay'] == 3


def test_ikinci_asama_egrik_ocs_texti_guvenle_cozulemeyince_atlar():
    candidates, label = _ikinci_asama_kontrollu_frame(extrusion=(0.1, 0, 0.995))
    assert label['text_kontrol_zarfi_wcs'] is None
    assert candidates[0]['kanitlar']['kaynak_etiket']['ikinci_asama']['oneriler'] == []


def test_ikinci_asama_kz17_gibi_bir_aday_onerisi_diger_adayi_silmez():
    candidates, _ = _ikinci_asama_kontrollu_frame(offset=7, second_frame=80)
    first, second = [c['kanitlar']['kaynak_etiket']['ikinci_asama'] for c in candidates]
    assert len(first['oneriler']) == 1
    assert second['oneriler'] == []
    first_diag = first['yakinlik_diagnostigi'][0]
    second_diag = second['yakinlik_diagnostigi'][0]
    assert first_diag['govde_zarfi_kesisen_aday_sayisi'] == 1
    assert second_diag['govde_zarfi_kesisen_aday_sayisi'] == 1
    assert first_diag['diger_degerlendirilen_adaylar'][0]['kaynak_line_handlelari'] == ['L3', 'L4']
    assert first_diag['diger_degerlendirilen_adaylar'][0]['koridora_en_kisa_bosluk_ham'] > 0
    assert second_diag['diger_degerlendirilen_adaylar'][0]['kaynak_line_handlelari'] == ['L1', 'L2']
    assert candidates[0]['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ'
    assert candidates[1]['kanitlar']['kaynak_etiket']['durum'] == 'BELIRSIZ'


def test_kiris_cakisma_esigi_olcek_modeliyle_fiziksel_geometriyi_korur():
    def analyze(scale, width, length):
        doc = ezdxf.new()
        msp = doc.modelspace()
        first = msp.add_line((0, 0), (length, 0), dxfattribs={"layer": "KIRIS"})
        second = msp.add_line((0, width), (length, width), dxfattribs={"layer": "KIRIS"})
        result = kirisleri_isle(
            doc, msp, ["KIRIS"], [], Ayar.olustur("cm", scale), duzelt=False
        )
        return result, {first.dxf.handle, second.dxf.handle}

    physical = analyze(OlcekModeli.standart("cm"), 25.0, 100.0)
    scaled = analyze(OlcekModeli.acik_kalibrasyon("cm", 0.0002), 0.005, 0.02)

    for result, handles in (physical, scaled):
        assert result.cakisik_silinen_sayisi == 0
        assert len(result.guvenilir_adaylar) == 1
        assert set(result.guvenilir_adaylar[0]["kaynak_handle"]) == handles
