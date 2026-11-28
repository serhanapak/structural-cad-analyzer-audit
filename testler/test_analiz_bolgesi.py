import ezdxf
import pytest

from pafta.birim import BirimBelirsizHatasi
from pafta.kat import KatPaftasi
from pafta.kolon import kolonlari_isle


def test_bolge_kolon_kiris_perde_aks_ve_siniri_kesen_nesneleri_ayirir(tmp_path):
    doc = ezdxf.new()
    m = doc.modelspace()
    for x in (50, 1050):
        m.add_lwpolyline([(x-20,30),(x+20,30),(x+20,70),(x-20,70)], close=True, dxfattribs={"layer":"KOLON"})
        m.add_line((x-20,100),(x+20,100), dxfattribs={"layer":"KIRIS"})
        m.add_line((x-20,150),(x+20,150), dxfattribs={"layer":"PERDE"})
        m.add_line((x,0),(x,200), dxfattribs={"layer":"AKS"})
    m.add_line((190,100),(210,100), dxfattribs={"layer":"KIRIS"})
    source = tmp_path / 'girdi.dxf'; output = tmp_path / 'sonuc.dxf'; doc.saveas(source)
    before = source.read_bytes()
    kp = KatPaftasi(source, birim_zorla='mm', analiz_bolgesi=(0,0,200,200))
    report = kp.temizle(output)
    assert report.kolon_sayisi == 1
    assert report.kiris_sayisi == 1
    assert report.perde_sayisi == 1
    assert report.analiz_bolgesi == (0,0,200,200)
    assert report.bolge_politikasi == 'tam_icerme'
    assert report.bolge_nesneleri['dislanma_nedenleri']['siniri_kesen'] == 1
    axis = kp.aks_uret(tmp_path/'aks.dxf')
    assert axis.dusey_aks_sayisi == 1
    assert axis.aks_kaynagi == 'kaynak'
    assert source.read_bytes() == before
    with pytest.raises(ValueError, match='farklı bir çıktı'):
        kp.temizle()


def test_insert_dizi_donus_ve_katman_dunyada_tam_icerme(tmp_path):
    doc = ezdxf.new()
    b = doc.blocks.new('B')
    h = b.add_hatch(dxfattribs={'layer':'0'})
    h.paths.add_polyline_path([(-10,-20),(10,-20),(10,20),(-10,20)],is_closed=True)
    ins = doc.modelspace().add_blockref('B',(100,100),dxfattribs={'layer':'S-COLS','rotation':90,'xscale':-2,'yscale':2,'column_count':2,'column_spacing':200})
    source = tmp_path/'insert.dxf'; doc.saveas(source)
    kp = KatPaftasi(source, birim_zorla='mm', analiz_bolgesi=(50,50,150,150))
    r = kolonlari_isle(kp.doc,kp.msp,['S-COLS'],kp.ayar,duzelt=False)
    assert len(r.kolonlar) == 1
    assert r.kolonlar[0].merkez == pytest.approx((100,100))
    assert (r.kolonlar[0].kisa_kenar,r.kolonlar[0].uzun_kenar) == pytest.approx((40,80))
    assert kp.bolge_bilgisi['dislanan_turler']['HATCH'] == 1
    assert len(doc.blocks.get('B')) == 1 and ins.dxf.column_count == 2


def test_bolge_birim_kaniti_degil_ve_sinirlari_dogrulanir(tmp_path):
    doc = ezdxf.new(); doc.header['$INSUNITS'] = 4
    for i in range(5):
        x = i*1000
        doc.modelspace().add_lwpolyline([(x,0),(x+300,0),(x+300,300),(x,300)],close=True,dxfattribs={'layer':'KOLON'})
    source=tmp_path/'birim.dxf';doc.saveas(source)
    with pytest.raises(BirimBelirsizHatasi):
        KatPaftasi(source, analiz_bolgesi=(-1,-1,400,400))
    with pytest.raises(ValueError):
        KatPaftasi(source,birim_zorla='mm',analiz_bolgesi=(10,0,0,10))
    assert KatPaftasi(source).ayar.birim == 'mm'


def test_insert_kiris_perde_ve_attrib_raporu(tmp_path):
    doc = ezdxf.new(); b = doc.blocks.new('B')
    doc.layers.add('KIRIS'); doc.layers.add('PERDE')
    b.add_line((10, 10), (1010, 10), dxfattribs={'layer': 'KIRIS'})
    b.add_lwpolyline([(10, 20), (1010, 20), (1010, 220), (10, 220)], close=True, dxfattribs={'layer': 'PERDE'})
    ins = doc.modelspace().add_blockref('B', (2000, 2000), dxfattribs={'rotation': 90, 'xscale': -1})
    ins.add_attrib('ID', 'A', (2000, 2000))
    path = tmp_path / 'blok.dxf'; doc.saveas(path)
    kp = KatPaftasi(path, birim_zorla='mm', analiz_bolgesi=(0, 0, 3000, 3000))
    report = kp.temizle(tmp_path / 'out.dxf')
    assert report.kiris_sayisi == 1 and report.perde_sayisi == 1
    assert kp.bolge_bilgisi['dislanan_turler']['ATTRIB'] == 1
    assert any(x['tur'] == 'ATTRIB' and x['insert_zinciri'] == [ins.dxf.handle] for x in kp.bolge_bilgisi['izlenebilirlik'])


def test_ic_ice_insert_ve_xclip_raporlanir():
    from ezdxf.xclip import XClip
    from pafta.bolge import bolge_belgesi_olustur
    doc = ezdxf.new(); inner = doc.blocks.new('inner'); inner.add_line((0, 0), (10, 0))
    outer = doc.blocks.new('outer'); outer.add_blockref('inner', (0, 0))
    doc.modelspace().add_blockref('outer', (0, 0))
    clipped = doc.modelspace().add_blockref('inner', (20, 20))
    XClip(clipped).set_block_clipping_path([(0, 0), (5, 0), (5, 5), (0, 5)])
    result, info = bolge_belgesi_olustur(doc, (-100, -100, 100, 100))
    assert len(result.modelspace()) == 0
    assert info['dislanma_nedenleri']['desteklenmeyen'] == 1
    assert info['dislanma_nedenleri']['xclip_desteklenmiyor'] == 1


def test_aks_cli_kolonsuz_kaynak_aks_ve_bolge_ozeti(tmp_path, capsys, monkeypatch):
    import sys
    import aks
    doc = ezdxf.new(); doc.layers.add('AKS')
    doc.modelspace().add_line((20, 0), (20, 100), dxfattribs={'layer': 'AKS'})
    path = tmp_path / 'aks.dxf'; doc.saveas(path)
    monkeypatch.setattr(sys, 'argv', ['aks', str(path), str(tmp_path / 'out.dxf'), '--birim', 'mm', '--bolge', '0', '0', '200', '200'])
    aks.main()
    output = capsys.readouterr().out
    assert 'analiz bölgesi' in output and 'dışlanan nesneler' in output


def test_insert_kiris_katman_sifir_devralinir(tmp_path):
    doc = ezdxf.new(); doc.layers.add('KIRIS')
    b = doc.blocks.new('B'); b.add_line((0, 0), (500, 0))
    doc.modelspace().add_blockref('B', (1000, 1000), dxfattribs={'layer': 'KIRIS', 'rotation': 90, 'xscale': -1})
    path = tmp_path / 'devral.dxf'; doc.saveas(path)
    kp = KatPaftasi(path, birim_zorla='mm', analiz_bolgesi=(0, 0, 2000, 2000))
    line = list(kp.msp.query('LINE'))[0]
    assert line.dxf.layer == 'KIRIS'
    assert tuple(line.dxf.start)[:2] == pytest.approx((1000, 1000))
    assert tuple(line.dxf.end)[:2] == pytest.approx((1000, 500))
    assert kp.temizle(tmp_path / 'out.dxf').kiris_sayisi == 1
