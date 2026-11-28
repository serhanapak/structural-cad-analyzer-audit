import statistics
import math
import re
from types import SimpleNamespace
from pathlib import Path
import ezdxf
from ezdxf.addons import Importer

from pafta.birim import (
    BirimBelirsizHatasi, birim_tahmin, Ayar, INSUNITS_ADLARI,
    DESTEKLENEN_INSUNITS, _insunits_kodu,
)
from pafta.birim import OlcekModeli
from pafta.kalibrasyon import KalibrasyonSonucu
from pafta.katman import katman_tani
from pafta.blok import blok_tani
from pafta.kolon import KolonOlcuDurumu, kolonlari_isle
from pafta.kiris import kirisleri_isle
from pafta.aks import akslari_isle, kaynak_akslari_oku
from pafta.perde import perdeleri_isle, perde_orani_sinifla, _geometri_ayni
from pafta.kural import tbdy_on_kontrol, hatalari_ciz
from pafta.rapor import AnalizRaporu
from pafta.duzelt import guvenli_kaydet
from pafta.hata import Bulgu
from pafta.bolge import bolge_dogrula, bolge_belgesi_olustur
from pafta.geometri import dikdortgen_kenar_olculeri, ortogonal_poligon_ozellikleri
from pafta.dwg_okuyucu import acadsharp_dxf_hazirla


# TBDY 2018 7.6.1.2'deki geometrik oran koşulu: uzun kenar / kalınlık >= 6.
# Karar ham ölçülerle yapılır; eşiği geçmek için epsilon eklenmez. Bu yalnızca
# PERDE_ADAYI üretir, yönetmelik uygunluğu veya taşıyıcı türü kararı vermez.
PERDE_ADAY_ORANI_MIN = 6.0


def _perde_orani_adayi(kisa, uzun):
    if not all(math.isfinite(v) and v > 0 for v in (kisa, uzun)):
        return False
    return perde_orani_sinifla(kisa, uzun) == 'PERDE_ADAYI'


def _kaynak_handle_coz(value, mapping, isolated):
    """Resolve a working-document handle without presenting it as a source ID."""
    if not value:
        return ""
    if value in mapping:
        return str(mapping.get(value) or "")
    if value in mapping.values():
        return str(value)
    return "" if isolated else str(value)


def _kaynak_insert_coz(value, mapping, isolated):
    if not value:
        return ""
    record = mapping.get(value)
    if record:
        return str(record.get('kaynak_insert_handle') or "")
    known = {x.get('kaynak_insert_handle') for x in mapping.values()}
    if value in known:
        return str(value)
    return "" if isolated else str(value)


def _kaynak_zinciri_coz(chain, insert_mapping, isolated):
    result = []
    known = {x.get('kaynak_insert_handle') for x in insert_mapping.values()}
    for value in chain or ():
        record = insert_mapping.get(value)
        resolved = record.get('kaynak_insert_handle') if record else (
            value if value in known or not isolated else ""
        )
        if resolved and resolved not in result:
            result.append(str(resolved))
    return tuple(result)


def _bolge_boyut_nesneleri(doc, region):
    """Return top-level DIMENSION records relevant to the selected WCS region."""
    try:
        dimensions = list(doc.modelspace().query("DIMENSION"))
    except Exception:
        return []
    if region is None:
        return dimensions
    xmin, ymin, xmax, ymax = region
    selected = []
    for entity in dimensions:
        try:
            points = [entity.dxf.get(name) for name in ("defpoint", "defpoint2", "defpoint3")]
            if any(
                point is not None
                and all(math.isfinite(float(value)) for value in (point.x, point.y))
                and xmin <= float(point.x) <= xmax
                and ymin <= float(point.y) <= ymax
                for point in points
            ):
                selected.append(entity)
        except (AttributeError, TypeError, ValueError):
            continue
    return selected


def _metin_wcs_konumu(entity):
    """Return a TEXT/MTEXT insertion or alignment point in WCS XY."""
    point = entity.dxf.insert
    if entity.dxftype() == 'TEXT' and (entity.dxf.get('halign', 0) or entity.dxf.get('valign', 0)):
        point = entity.dxf.get('align_point', point)
    point = entity.ocs().to_wcs(point)
    if not all(math.isfinite(float(value)) for value in (point.x, point.y)):
        return None
    return float(point.x), float(point.y)


def _dikey_sekil_kodu(kolon):
    """Describe a supported source outline without assigning a physical type."""
    entity = kolon.entity
    if entity is None:
        if kolon.tur == 'CIRCLE':
            return 'DAIRE', 'GEOMETRI_KESIN'
        if kolon.tur == 'LINE_LOOP':
            shape = ortogonal_poligon_ozellikleri(kolon.geometri_noktalari, kapali=True)
            if shape is not None:
                return shape['sekil'], shape['olcu_guveni']
        return 'BELIRSIZ', 'BELIRSIZ'
    if entity.dxftype() != 'LWPOLYLINE' or not entity.closed:
        return 'BELIRSIZ', 'BELIRSIZ'
    normal = entity.dxf.get('extrusion', (0, 0, 1))
    if not all(math.isfinite(float(value)) for value in normal) or abs(normal[0]) > 1e-10 or abs(normal[1]) > 1e-10 or abs(abs(normal[2])-1) > 1e-10:
        return 'BELIRSIZ', 'BELIRSIZ'
    points = list(entity.get_points('xyb'))
    if any(abs(float(point[2])) > 1e-12 for point in points):
        return 'BELIRSIZ', 'BELIRSIZ'
    shape = ortogonal_poligon_ozellikleri([(float(point[0]), float(point[1])) for point in points], kapali=True)
    if shape is None:
        return 'BELIRSIZ', 'BELIRSIZ'
    return shape['sekil'], shape['olcu_guveni']


def _dikey_semantik_haritasi(source_doc):
    """Collect explicit column/wall detail headings keyed by their element code."""
    headings = {}
    if source_doc is None:
        return headings
    code_pattern = re.compile(r'\b([A-Z]{1,5}\s*\d{1,5})\b')
    for entity in source_doc.modelspace().query('TEXT MTEXT'):
        text = entity.dxf.text if entity.dxftype() == 'TEXT' else entity.text
        normalized = ' '.join(str(text).upper().replace('\\P', ' ').split())
        if 'DETAY' not in normalized and 'DETAIL' not in normalized:
            continue
        column = bool(re.search(r'\b(KOLON|COLUMN|SUTUN)\b', normalized))
        wall = bool(re.search(r'\b(PERDE|WALL)\b', normalized))
        if column == wall:
            continue
        point = _metin_wcs_konumu(entity)
        for match in code_pattern.finditer(normalized):
            code = re.sub(r'\s+', '', match.group(1))
            headings.setdefault(code, []).append({
                'metin': normalized, 'handle': str(entity.dxf.get('handle', '')),
                'katman': str(entity.dxf.get('layer', '')),
                'konum_wcs': point,
                'sinif': 'KOLON' if column else 'PERDE_ADAYI',
            })
    return headings


def _dikey_semantik_etiketleri(source_doc, kolonlar, headings, region):
    """Link a local element tag to one geometry only when its anchor is inside one bbox."""
    if source_doc is None:
        return {}
    xmin, ymin, xmax, ymax = region if region is not None else (-math.inf, -math.inf, math.inf, math.inf)
    labels = []
    code_pattern = re.compile(r'([A-Z]{1,5}\s*\d{1,5})')
    for entity in source_doc.modelspace().query('TEXT MTEXT'):
        text = entity.dxf.text if entity.dxftype() == 'TEXT' else entity.text
        normalized = ' '.join(str(text).upper().replace('\\P', ' ').split())
        match = re.fullmatch(r'([A-Z]{1,5}\s*\d{1,5})', normalized)
        if not match:
            continue
        code = re.sub(r'\s+', '', match.group(1))
        point = _metin_wcs_konumu(entity)
        if point is None or not (xmin <= point[0] <= xmax and ymin <= point[1] <= ymax):
            continue
        labels.append({'code': code, 'metin': normalized, 'handle': str(entity.dxf.get('handle', '')),
                       'katman': str(entity.dxf.get('layer', '')), 'konum_wcs': point})

    by_candidate = {}
    for label in labels:
        x, y = label['konum_wcs']
        containing = []
        for index, candidate in enumerate(kolonlar):
            entity = candidate.entity
            if entity is not None and entity.dxftype() == 'LWPOLYLINE':
                normal = entity.dxf.get('extrusion', (0, 0, 1))
                if tuple(float(value) for value in normal) != (0.0, 0.0, 1.0):
                    continue
            x0, y0, x1, y1 = candidate.kutu
            if x0 <= x <= x1 and y0 <= y <= y1:
                containing.append(index)
        if len(containing) == 1:
            by_candidate.setdefault(containing[0], []).append(label)
    # More than one exact element tag in the same geometry is ambiguous; do not
    # choose by proximity or by whichever detail happens to be encountered first.
    return {index: values[0] for index, values in by_candidate.items() if len(values) == 1}


def _dikey_siniflandir(doc, kolonlar, perdeler, birim, zorla, kolon_katmanlari,
                       source_doc=None, analiz_bolgesi=None, olcek_modeli=None):
    """Kesit boyutu ve katman kanıtını korur; yapı türünü kesinleştirmez."""
    kaynak = getattr(doc, '_bolge_kaynak_handle', {})
    kaynak_insertleri = getattr(doc, '_bolge_kaynak_insert', {})
    isolated = hasattr(doc, '_bolge_kaynak_handle')
    layers = {x.upper() for x in kolon_katmanlari}
    semantic_source = source_doc if source_doc is not None else doc
    headings = _dikey_semantik_haritasi(semantic_source)
    semantic_labels = _dikey_semantik_etiketleri(semantic_source, kolonlar, headings, analiz_bolgesi)
    labels = []
    notes = []
    for e in doc.modelspace().query('TEXT'):
        if e.dxf.layer.upper() not in layers:
            continue
        value=e.dxf.text.strip()
        note = re.fullmatch(r'\(?\s*(\d+(?:[.,]\d+)?)\s*[/xX×]\s*(\d+(?:[.,]\d+)?)\s*\)?', value)
        if note:
            pos=e.ocs().to_wcs(e.dxf.insert)
            notes.append(((pos.x,pos.y), tuple(sorted(float(x.replace(',','.')) for x in note.groups())),
                          _kaynak_handle_coz(e.dxf.handle, kaynak, isolated), e.dxf.handle))
        if re.fullmatch(r'[A-Za-zÇĞİÖŞÜçğıöşü]{1,8}\s*\d{1,5}', value):
            pos=e.ocs().to_wcs(e.dxf.insert)
            labels.append((value, (pos.x,pos.y), _kaynak_handle_coz(e.dxf.handle, kaynak, isolated), e.dxf.handle))
    result=[]; by_entity={}
    for candidate_index, k in enumerate(kolonlar):
        exact = k.olcu_durumu == KolonOlcuDurumu.KESIN and all(math.isfinite(v) and v > 0 for v in (k.kisa_kenar,k.uzun_kenar))
        if k.tur == 'LINE_LOOP':
            exact = exact and len(k.geometri_noktalari) == 4
        if k.entity is not None and k.entity.dxftype() == 'LWPOLYLINE':
            normal=k.entity.dxf.get('extrusion',(0,0,1))
            exact = exact and all(math.isfinite(v) for v in normal) and abs(normal[0]) < 1e-10 and abs(normal[1]) < 1e-10 and abs(abs(normal[2])-1) < 1e-10
        oran = k.uzun_kenar/k.kisa_kenar if exact else None
        if not exact:
            sinif, neden = 'BELIRSIZ', 'Kesit ölçüsü doğrulanamadı'
        elif perde_orani_sinifla(k.kisa_kenar, k.uzun_kenar) == 'SINIRDA_BELIRSIZ':
            sinif, neden = 'SINIRDA_BELIRSIZ', 'Ölçülen oran 6.0 ±0.001 manuel geometrik inceleme bandında; perde adayı otomatik kesinleştirilmedi'
        elif _perde_orani_adayi(k.kisa_kenar, k.uzun_kenar):
            sinif, neden = 'PERDE_ADAYI', 'Doğrulanmış kesit oranı en az 6; yalnız geometrik perde adayı, yapı türü/yönetmelik uygunluğu doğrulanmadı'
        elif oran >= 3:
            sinif, neden = 'BELIRSIZ', 'Uzun kesit: kolon/perde türü için ek kanıt gerekli'
        else:
            sinif, neden = 'KOLON', 'Seçili kolon katmanında doğrulanmış kesit; yapı türü adaydır'
        near=sorted((math.dist(k.merkez,p),v,h,ah) for v,p,h,ah in labels)
        label=None
        if near and exact and near[0][0] <= 1.5*k.uzun_kenar and (len(near)==1 or near[1][0] > 1.5*near[0][0]):
            label={'metin':near[0][1], 'handle':near[0][2], 'analiz_handle':near[0][3],
                   'kaynak_handle_guveni':'DOGRULANDI' if near[0][2] else 'BELIRSIZ',
                   'mesafe':near[0][0], 'guven':'YAKINLIK_ADAYI'}
        note_result=None
        if label:
            label_pos=next(p for v,p,h,ah in labels if ah==label['analiz_handle'])
            nearby=sorted((math.dist(label_pos,p), dims, h, ah) for p,dims,h,ah in notes)
            if nearby and nearby[0][0]<=max(k.kisa_kenar, 1e-9) and (len(nearby)==1 or nearby[1][0]>1.5*nearby[0][0]):
                dims=nearby[0][1]
                physical_sides = (
                    olcek_modeli.uzunluk_hamdan_fiziksele(k.kisa_kenar),
                    olcek_modeli.uzunluk_hamdan_fiziksele(k.uzun_kenar),
                ) if olcek_modeli else (k.kisa_kenar, k.uzun_kenar)
                match=all(math.isclose(a,b,rel_tol=.001,abs_tol=1e-6) for a,b in zip(dims,physical_sides))
                note_result={'handle':nearby[0][2], 'analiz_handle':nearby[0][3],
                             'kaynak_handle_guveni':'DOGRULANDI' if nearby[0][2] else 'BELIRSIZ',
                             'olculer':dims,'geometriyle_uyumlu':match,'guven':'YAKINLIK_ADAYI'}
                if not match:
                    sinif, neden = 'BELIRSIZ', 'Yakın ölçü notu ile doğrulanmış geometri çelişiyor; ilişki doğrulanmadı'
        shape_code, shape_confidence = _dikey_sekil_kodu(k)
        semantic_label = semantic_labels.get(candidate_index)
        semantic_evidence = None
        if semantic_label:
            matching_headings = headings.get(semantic_label['code'], [])
            heading_classes = {item['sinif'] for item in matching_headings}
            semantic_evidence = {
                'etiket': semantic_label['metin'], 'etiket_handle': semantic_label['handle'],
                'etiket_katmani': semantic_label['katman'], 'etiket_konum_wcs': semantic_label['konum_wcs'],
                'eslesme_turu': 'AYNI_KOD_DOKUMAN_REFERANSI',
                'detay_basliklari': matching_headings,
                'durum': ('TEKIL_DOKUMAN_REFERANSI' if len(matching_headings) == 1 else
                          'DETAY_BULUNAMADI' if not heading_classes else
                          'CELISKILI_DETAY_REFERANSI' if len(heading_classes) > 1 else
                          'BIRDEN_FAZLA_DETAY_REFERANSI'),
            }
            if len(matching_headings) == 1 and len(heading_classes) == 1:
                semantic_class = next(iter(heading_classes))
                geometry_class = sinif if sinif in ('KOLON', 'PERDE_ADAYI') else None
                if geometry_class and geometry_class != semantic_class:
                    sinif, neden = 'BELIRSIZ', 'Geometrik sınıf adayı ile aynı kodlu kaynak detay başlığı çelişiyor'
                    semantic_evidence['durum'] = 'GEOMETRI_VE_KAYNAK_CELISKISI'
                else:
                    sinif = semantic_class
                    neden = 'Bölge içindeki tekil eleman etiketi, aynı kodlu kolon/perde detay başlığıyla eşleşiyor; sınıf pafta içi adaydır'
            elif heading_classes:
                sinif, neden = 'BELIRSIZ', 'Aynı eleman kodu için kaynak detay başlıkları çelişkili'
        analysis_handle = k.handle or ''
        region_insert = kaynak_insertleri.get(analysis_handle, {})
        if not region_insert and k.kaynak_insert_handle:
            region_insert = kaynak_insertleri.get(k.kaynak_insert_handle, {})
        parent_handle = _kaynak_insert_coz(
            region_insert.get('kaynak_insert_handle') or k.kaynak_insert_handle,
            kaynak_insertleri, isolated,
        )
        source_child_handle = _kaynak_handle_coz(k.kaynak_handle, kaynak, isolated)
        if not source_child_handle and k.tur != 'INSERT':
            source_child_handle = _kaynak_handle_coz(analysis_handle, kaynak, isolated)
        if not source_child_handle:
            source_child_handle = next((
                resolved for relation in k.kaynak_iliskileri
                if (resolved := _kaynak_handle_coz(relation.get('cocuk_handle'), kaynak, isolated))
            ), '')
        source_handles = []
        for raw_handle in (k.kaynak_handleleri or (k.kaynak_handle or analysis_handle,)):
            resolved = _kaynak_handle_coz(raw_handle, kaynak, isolated)
            if resolved and resolved not in source_handles:
                source_handles.append(resolved)
        source_chain = _kaynak_zinciri_coz(
            region_insert.get('insert_zinciri') or k.insert_zinciri,
            kaynak_insertleri, isolated,
        )
        if not source_chain and parent_handle:
            source_chain = (parent_handle,)
        source_links=[]
        links_complete = True
        for relation in k.kaynak_iliskileri:
            child = relation.get('cocuk_handle')
            original_child = _kaynak_handle_coz(child, kaynak, isolated)
            raw_parent = relation.get('ebeveyn_insert_handle') or parent_handle
            relation_parent = _kaynak_insert_coz(raw_parent, kaynak_insertleri, isolated)
            mapped_parent = kaynak_insertleri.get(relation.get('ebeveyn_insert_handle'), {})
            relation_chain = _kaynak_zinciri_coz(
                mapped_parent.get('insert_zinciri') or relation.get('insert_zinciri', ()),
                kaynak_insertleri, isolated,
            )
            links_complete &= bool(original_child) and (not raw_parent or bool(relation_parent))
            source_links.append({**relation, 'cocuk_handle':original_child,
                                 'ebeveyn_insert_handle':relation_parent,
                                 'insert_zinciri':list(relation_chain)})
        source_identity_ok = bool(source_child_handle) and (
            not (k.kaynak_insert_handle or region_insert) or bool(parent_handle)
        ) and links_complete and len(source_handles) == len(tuple(dict.fromkeys(
            handle for handle in (k.kaynak_handleleri or (k.kaynak_handle or analysis_handle,)) if handle
        )))
        # ``analiz_handle`` belongs to the active analysis document. A MINSERT
        # reuses its INSERT handle; placement fields distinguish its instances.
        # Keep the legacy ``handle`` convention: INSERT-backed columns expose
        # their parent; direct columns expose the source child.
        item={'handle':parent_handle or source_child_handle,
              'analiz_handle':analysis_handle,
              'kaynak_handle':source_child_handle,
              'kaynak_handleleri':source_handles,
              'kaynak_handle_guveni':'DOGRULANDI' if source_identity_ok else 'BELIRSIZ',
              'kaynak_insert_handle':parent_handle,
              'insert_zinciri':list(source_chain),
              'yerlesim_kimligi':k.yerlesim_kimligi or region_insert.get('yerlesim_kimligi', ''),
              'yerlesim_satir':k.yerlesim_satir if k.yerlesim_satir is not None else region_insert.get('yerlesim_satir'),
              'yerlesim_sutun':k.yerlesim_sutun if k.yerlesim_sutun is not None else region_insert.get('yerlesim_sutun'),
              'kaynak_iliskileri':source_links,
              'katman':k.katman, 'merkez':k.merkez,
              'geometri_turu':k.tur,
              # LINE_LOOP dimensions are derived from an exact four-LINE
              # source cycle. Keep its WCS vertices so consumers can render
              # the real outline instead of drawing the representative first
              # LINE handle or inventing a bounding rectangle.
              'geometri_noktalari':([list(point) for point in k.geometri_noktalari]
                                    if k.tur == 'LINE_LOOP' and k.geometri_noktalari else []),
              'kisa_kenar':k.kisa_kenar if exact else None, 'uzun_kenar':k.uzun_kenar if exact else None,
              'olcu_birimi':'HAM_CAD_BIRIMI',
              'fiziksel_olculer':({
                  'kisa_kenar':olcek_modeli.uzunluk_hamdan_fiziksele(k.kisa_kenar),
                  'uzun_kenar':olcek_modeli.uzunluk_hamdan_fiziksele(k.uzun_kenar),
                  'birim':birim,
              } if exact and olcek_modeli else None),
              'olcu_guveni':('BELIRSIZ' if not exact and k.olcu_durumu == KolonOlcuDurumu.KESIN else k.olcu_durumu.value), 'birim':birim, 'birim_guveni':'KULLANICI_SECIMI' if zorla else 'OTOMATIK',
              'sinif':sinif, 'sinif_guveni':'ADAY' if sinif == 'PERDE_ADAYI' else 'SINIRDA_BELIRSIZ' if sinif == 'SINIRDA_BELIRSIZ' else 'BELIRSIZ',
              'yonetmelik_uygunlugu':'DEGERLENDIRILMEDI',
              'gerekce':neden, 'geometrik_sekil':shape_code, 'geometrik_sekil_guveni':shape_confidence,
              'kaynak_semantik_kaniti':semantic_evidence,
              'etiket_adayi':label, 'olcu_notu_adayi':note_result, 'olcu_notu_guveni':'YAKINLIK_ADAYI' if note_result else 'DOGRULANMADI'}
        if semantic_evidence and semantic_evidence['durum'] == 'TEKIL_DOKUMAN_REFERANSI':
            item['sinif_guveni'] = 'KAYNAK_PAFTA_ADAYI'
        result.append(item)
        if k.tur != 'INSERT': by_entity[k.handle]=item
    for p in perdeler:
        if p.handle in by_entity:
            item=by_entity[p.handle]; item.update(sinif='BELIRSIZ',sinif_guveni='BELIRSIZ',gerekce='Aynı kaynak nesne kolon ve perde katmanı olarak seçilmiş')
            continue
        # A single physical rectangular boundary may be visible to both the
        # column and wall paths (including an INSERT HATCH + modelspace copy).
        # Require the entire measured box and area to agree; a shared center is
        # not sufficient to merge different cross-sections.
        duplicate = False
        if p.geometri_dogrulandi and p.geometri_noktalari:
            duplicate = any(
                bool(k.geometri_noktalari) and _geometri_ayni(p.geometri_noktalari, k.geometri_noktalari)
                for k in kolonlar
            )
        if duplicate:
            continue
        sides=(p.kalinlik,p.uzunluk) if p.geometri_dogrulandi else None
        if sides and not all(math.isfinite(v) and v > 0 for v in sides):
            sides=None
        wall_class = perde_orani_sinifla(*sides) if p.geometri_dogrulandi and sides else None
        candidate=wall_class == 'PERDE_ADAYI'
        boundary_unknown=wall_class == 'SINIRDA_BELIRSIZ'
        analysis_handle = p.handle or ''
        source_child_handle = _kaynak_handle_coz(p.kaynak_handle or p.handle, kaynak, isolated)
        source_parent_handle = _kaynak_insert_coz(p.kaynak_insert_handle, kaynak_insertleri, isolated)
        source_chain = _kaynak_zinciri_coz(p.insert_zinciri, kaynak_insertleri, isolated)
        if not source_chain and source_parent_handle:
            source_chain = (source_parent_handle,)
        wall_links=[]
        links_complete=True
        for relation in p.kaynak_iliskileri:
            child = _kaynak_handle_coz(relation.get('cocuk_handle'), kaynak, isolated)
            raw_parent = relation.get('ebeveyn_insert_handle') or source_parent_handle
            parent = _kaynak_insert_coz(raw_parent, kaynak_insertleri, isolated)
            chain = _kaynak_zinciri_coz(relation.get('insert_zinciri', ()), kaynak_insertleri, isolated)
            links_complete &= bool(child) and (not raw_parent or bool(parent))
            wall_links.append({**relation, 'cocuk_handle':child,
                               'ebeveyn_insert_handle':parent, 'insert_zinciri':list(chain)})
        identity_ok = bool(source_child_handle) and (
            not p.kaynak_insert_handle or bool(source_parent_handle)
        ) and links_complete
        # PerdeBilgi.handle historically identifies the child geometry, so
        # keep that meaning while exposing analysis_handle separately.
        result.append({'handle':source_child_handle,
                       'analiz_handle':analysis_handle,
                       'katman':p.katman,'merkez':p.merkez,
                       'kisa_kenar':sides[0] if sides else None,'uzun_kenar':sides[1] if sides else None,
                       'olcu_birimi':'HAM_CAD_BIRIMI',
                       'fiziksel_olculer':({'kisa_kenar':olcek_modeli.uzunluk_hamdan_fiziksele(sides[0]),
                                           'uzun_kenar':olcek_modeli.uzunluk_hamdan_fiziksele(sides[1]),
                                           'birim':birim} if sides and olcek_modeli else None),
                       'olcu_guveni':'KESIN' if sides else 'BELIRSIZ','birim':birim,
                       'birim_guveni':'KULLANICI_SECIMI' if zorla else 'OTOMATIK','sinif':'PERDE_ADAYI' if candidate else 'SINIRDA_BELIRSIZ' if boundary_unknown else 'BELIRSIZ',
                       'yonetmelik_uygunlugu':'DEGERLENDIRILMEDI',
                       'sinif_guveni':'ADAY' if candidate else 'SINIRDA_BELIRSIZ' if boundary_unknown else 'BELIRSIZ','gerekce':p.sinif_gerekcesi if p.geometri_dogrulandi else p.sinif_gerekcesi or 'Sınır doğrulanmadı; perde türü belirlenmedi',
                       'etiket_adayi':None,'olcu_notu_guveni':'DOGRULANMADI','insert_zinciri':list(source_chain),
                       'kaynak_handle':source_child_handle,
                       'kaynak_handle_guveni':'DOGRULANDI' if identity_ok else 'BELIRSIZ',
                       'kaynak_insert_handle':source_parent_handle,
                       'yerlesim_kimligi':p.yerlesim_kimligi,
                       'yerlesim_satir':p.yerlesim_satir,
                       'yerlesim_sutun':p.yerlesim_sutun,
                       'kaynak_iliskileri':wall_links})
    return result


class KatPaftasi:
    """
    Statik kat planı DXF çizimini temsil eden ve analiz, temizleme ve
    aks üretimini yöneten ana servis sınıfı.
    """

    def __init__(self, dosya_yolu: str | Path, secimler: dict | None = None, birim_zorla: str | None = None, analiz_bolgesi=None, dwg_okuyucu: str | None = None, kalibrasyon_sonucu: KalibrasyonSonucu | None = None):
        self.dosya_yolu = Path(dosya_yolu)
        self.secimler = secimler or {}
        self.birim_zorla = birim_zorla
        self.kalibrasyon_sonucu = kalibrasyon_sonucu
        self.olcek_modeli: OlcekModeli | None = None
        if kalibrasyon_sonucu is not None:
            if birim_zorla is not None:
                raise ValueError("Açık birim seçimi ile kalibrasyon aynı anda kullanılamaz")
            if not isinstance(kalibrasyon_sonucu, KalibrasyonSonucu):
                raise ValueError("kalibrasyon_sonucu KalibrasyonSonucu olmalıdır")
            if kalibrasyon_sonucu.durum not in {"TEK_REFERANS", "COKLU_REFERANS_TUTARLI"} or not isinstance(kalibrasyon_sonucu.olcek_modeli, OlcekModeli):
                raise BirimBelirsizHatasi(
                    f"Kalibrasyon geçersiz veya çelişkili ({kalibrasyon_sonucu.durum}); analiz yapılmadı. "
                    "Referansları gözden geçirip kalibrasyonu yeniden hesaplayın."
                )
            self.olcek_modeli = kalibrasyon_sonucu.olcek_modeli
        self.dwg_okuyucu = None
        self.dwg_okuyucu_ozeti = None
        self._dwg_tempdir = None
        self.son_rapor: AnalizRaporu | None = None
        self.analiz_bolgesi = bolge_dogrula(analiz_bolgesi) if analiz_bolgesi is not None else None
        self.bolge_bilgisi = None

        okuma_yolu = self.dosya_yolu
        if self.dosya_yolu.suffix.lower() == ".dwg":
            if dwg_okuyucu != "acadsharp":
                raise ValueError(
                    "DWG girdisi için okuyucuyu açıkça seçin: dwg_okuyucu='acadsharp'. "
                    "LibreDWG ile önceden DXF'e dönüştürülen dosyalar mevcut DXF akışında açılabilir."
                )
            self.dwg_okuyucu = dwg_okuyucu
            self._dwg_tempdir, okuma_yolu, self.dwg_okuyucu_ozeti = acadsharp_dxf_hazirla(self.dosya_yolu)
        elif dwg_okuyucu is not None:
            raise ValueError("dwg_okuyucu yalnızca .dwg girdisi için kullanılabilir")

        ham_doc = ezdxf.readfile(str(okuma_yolu))
        if getattr(ham_doc, "dxfversion", "AC1015") < "AC1015" or not getattr(ham_doc.layers._head.dxf, "handle", None):
            yeni_doc = ezdxf.new("AC1015")
            yeni_doc.header["$INSUNITS"] = ham_doc.header.get("$INSUNITS", 0)
            importer = Importer(ham_doc, yeni_doc)
            importer.import_modelspace()
            importer.finalize()
            self.doc = yeni_doc
        else:
            self.doc = ham_doc
        # Keep source annotations available when a region document omits
        # off-region axis bubbles and labels under the full-containment policy.
        self.kaynak_doc = self.doc
        if self.analiz_bolgesi is not None:
            katmanlar = katman_tani(self.doc, self.secimler).katmanlar
            self.doc, self.bolge_bilgisi = bolge_belgesi_olustur(
                self.doc, self.analiz_bolgesi, katmanlar
            )
        self.msp = self.doc.modelspace()

        self.katman_sonucu = katman_tani(self.doc, self.secimler)
        self.kolon_katmanlari = self.katman_sonucu.katmanlar.get("KOLON", []) or ["KOLON"]
        self.kiris_katmanlari = self.katman_sonucu.katmanlar.get("KIRIS", []) or ["KIRIS"]
        self.aks_katmanlari = self.katman_sonucu.katmanlar.get("AKS", []) or ["AKS"]
        self.perde_katmanlari = self.katman_sonucu.katmanlar.get("PERDE", [])

        if self.kalibrasyon_sonucu is not None:
            self.birim_sonucu = birim_tahmin(self.doc, self.kolon_katmanlari)
            self.ayar = Ayar.olustur(self.olcek_modeli.birim, self.olcek_modeli)
        elif self.birim_zorla:
            self.ayar = Ayar.olustur(self.birim_zorla)
            # Keep user choice authoritative, while retaining auto-unit
            # diagnostics so a header-matching override cannot hide a
            # contradictory geometric hypothesis.
            self.birim_sonucu = birim_tahmin(self.doc, self.kolon_katmanlari)
        else:
            self.birim_sonucu = birim_tahmin(self.doc, self.kolon_katmanlari)
            secilen_birim = self.birim_sonucu.birim
            if secilen_birim is None:
                hata_bulgusu = next(
                    (b for b in self.birim_sonucu.bulgular if b.siddet == "HATA"), None
                )
                neden = (
                    hata_bulgusu.mesaj if hata_bulgusu
                    else "Birim için yeterli ve tutarlı kanıt bulunamadı"
                )
                kod = f" [{hata_bulgusu.kod}]" if hata_bulgusu else ""
                raise BirimBelirsizHatasi(
                    f"Çizim birimi güvenilir biçimde belirlenemedi: {neden.rstrip('.')}{kod}. Analiz yapılmadı. "
                    "DXF $INSUNITS başlığını doğrulayın veya birimi açıkça seçin "
                    "(Python: birim_zorla='mm'/'cm'/'m', CLI: --birim mm|cm|m)."
                )
            self.ayar = Ayar.olustur(secilen_birim)

    def close(self):
        """Release the private temporary DXF created for a DWG input."""
        if getattr(self, "_dwg_tempdir", None) is not None:
            self._dwg_tempdir.cleanup()
            self._dwg_tempdir = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def __del__(self):
        self.close()

    def _cikis_yolu(self, cikis_yolu):
        if cikis_yolu is None:
            if self.dwg_okuyucu:
                raise ValueError("DWG analizi için kaynak DWG'den ayrı bir DXF çıkış yolu belirtin")
            return self.dosya_yolu
        cikis = Path(cikis_yolu)
        if self.dwg_okuyucu and cikis.suffix.lower() != ".dxf":
            raise ValueError("DWG analiz çıktısı .dxf olmalıdır; kaynak DWG üzerine yazılmaz")
        if self.dwg_okuyucu and cikis.resolve() == self.dosya_yolu.resolve():
            raise ValueError("DWG analiz çıktısı kaynak DWG ile aynı dosyaya çözümlenemez")
        return cikis

    def _dwg_rapora_ekle(self, rapor):
        if not self.dwg_okuyucu_ozeti:
            return
        rapor.dwg_okuyucu_ozeti = self.dwg_okuyucu_ozeti
        if any(b.kod == "DWG_DONUSTURULDU" for b in rapor.bulgular):
            return
        rapor.bulgular.append(Bulgu(
            "DWG_DONUSTURULDU", "BILGI",
            "DWG, isteğe bağlı ACadSharp yan süreciyle geçici DXF'e dönüştürüldü; birim başlığı ve analiz güvenliği ayrıca değerlendirilir.",
            detay=self.dwg_okuyucu_ozeti,
        ))
        for tur, adet in sorted(self.dwg_okuyucu_ozeti.get("warning_counts", {}).items()):
            rapor.bulgular.append(Bulgu(
                "DWG_OKUYUCU_UYARISI", "UYARI",
                f"ACadSharp {tur} türünde {adet} bildirim üretti; örnek: {self.dwg_okuyucu_ozeti.get('warning_samples', {}).get(tur, '')}",
                detay={"okuyucu": "ACadSharp", "bildirim_turu": tur, "adet": adet},
            ))

    def _bolge_rapora_ekle(self, rapor):
        if self.analiz_bolgesi is not None:
            rapor.analiz_bolgesi = self.analiz_bolgesi
            rapor.bolge_politikasi = "tam_icerme"
            rapor.bolge_nesneleri = self.bolge_bilgisi
            if self.bolge_bilgisi["dislanan_turler"]:
                rapor.bulgular.append(Bulgu("BOLGE_DISLANAN", "UYARI", "Bölge dışında, sınırı kesen veya güvenle aktarılamayan nesneler analiz edilmedi.", detay=self.bolge_bilgisi))
            if self.bolge_bilgisi["motor_uyarilari"]:
                rapor.bulgular.append(Bulgu("BOLGE_KATMAN_CAKISMASI", "UYARI", "Kolon ile kiriş veya perde katmanları çakışıyor; blok içindeki bazı adaylar kiriş/perde motoruna aktarılmadı.", detay=self.bolge_bilgisi["motor_uyarilari"]))

    def _birim_rapora_ekle(self, rapor):
        """Attach the same unit provenance and warnings to every analysis report."""
        kod = _insunits_kodu(self.doc)
        baslik = INSUNITS_ADLARI.get(kod)
        rapor.birim = self.ayar.birim
        rapor.birim_insunits_kodu = kod
        rapor.birim_baslik = baslik

        rapor.geometrik_olcu_birimi = "HAM_CAD_BIRIMI"
        rapor.olcek_ham_birim_per_birim = self.ayar.olcek_modeli.ham_birim_per_birim
        rapor.olcek_kaynagi = self.ayar.olcek_modeli.kaynak

        if self.kalibrasyon_sonucu is not None:
            calibration = self.kalibrasyon_sonucu
            diagnostic = self.birim_sonucu
            rapor.birim_secim_kaynagi = "KULLANICI_KALIBRASYONU"
            rapor.birim_medyan = diagnostic.medyan
            rapor.birim_olcum_adedi = diagnostic.adet
            rapor.birim_fiziksel_gozlem_adedi = diagnostic.fiziksel_gozlem_adedi
            rapor.birim_bagimsiz_kaynak_adedi = diagnostic.bagimsiz_kaynak_adedi
            rapor.birim_geometrik_adayi = diagnostic.geometrik_birim_adayi or diagnostic.birim
            rapor.kalibrasyon_durumu = calibration.durum
            rapor.kalibrasyon_referans_adedi = len(calibration.referanslar)
            rapor.kalibrasyon_bagimsiz_referans_adedi = calibration.bagimsiz_referans_adedi
            rapor.kalibrasyon_tekrar_adedi = calibration.tekrar_adedi
            rapor.kalibrasyon_katsayilari = list(calibration.katsayilar_ham_birim_per_birim)
            rapor.kalibrasyon_tutarlilik_toleransi = calibration.tutarlilik_toleransi
            rapor.kalibrasyon_tolerans_gerekcesi = calibration.tolerans_gerekcesi
            rapor.kalibrasyon_referanslari = [
                {"nokta_a_wcs_ham": ref.nokta_a, "nokta_b_wcs_ham": ref.nokta_b,
                 "ham_mesafe": math.dist(ref.nokta_a, ref.nokta_b),
                 "fiziksel_mesafe": ref.fiziksel_mesafe, "fiziksel_birim": ref.birim,
                 "kaynak": ref.kaynak, "belirsizlik": ref.belirsizlik,
                 "referans_kimligi": ref.referans_kimligi}
                for ref in calibration.referanslar
            ]
            header_conflict = bool(baslik and baslik != self.ayar.birim)
            geometry_conflict = bool(rapor.birim_geometrik_adayi and rapor.birim_geometrik_adayi != self.ayar.birim)
            rapor.birim_durumu = "KALIBRASYON_TEK_REFERANS" if calibration.durum == "TEK_REFERANS" else "KALIBRASYON_COKLU_REFERANS_TUTARLI"
            rapor.birim_guven_aciklamasi = (
                f"Kullanıcı kalibrasyonu: 1 {self.ayar.birim} = "
                f"{self.ayar.olcek_modeli.ham_birim_per_birim:.12g} ham CAD birimi. "
                f"{calibration.bagimsiz_referans_adedi} farklı WCS referans aralığı; "
                "aralıkların kaynakça bağımsızlığı ayrıca doğrulanmadı. Koordinatlar ve motor geometrileri ham WCS biriminde kalır."
            )
            rapor.bulgular.append(Bulgu(
                "BIRIM_KULLANICI_KALIBRASYONU", "UYARI",
                "Analiz ölçeği kullanıcı tarafından verilen fiziksel referanslardan kuruldu; bu, çizimin mühendislik doğrulaması değildir.",
                detay={"durum": calibration.durum, "ham_birim_per_birim": self.ayar.olcek_modeli.ham_birim_per_birim,
                       "referans_adedi": len(calibration.referanslar),
                       "farkli_wcs_referans_araligi_adedi": calibration.bagimsiz_referans_adedi},
            ))
            if calibration.durum == "TEK_REFERANS":
                rapor.bulgular.append(Bulgu(
                    "BIRIM_TEK_REFERANS", "UYARI",
                    "Özel ölçek tek fiziksel referansa dayanıyor; bağımsız ikinci referansla tutarlılık kontrolü yok.",
                ))
            if header_conflict or geometry_conflict:
                rapor.birim_durumu += "_BASLIK_VEYA_GEOMETRI_FARKLI"
                rapor.bulgular.append(Bulgu(
                    "BIRIM_KALIBRASYON_METADATA_CELISKISI", "UYARI",
                    f"Kalibrasyon birimi {self.ayar.birim}; başlık birimi {baslik or 'tanınmıyor'}, "
                    f"geometrik hipotez {rapor.birim_geometrik_adayi or 'belirsiz'}. Kullanıcı kalibrasyonu açıkça seçildi; metadata çelişkisi gizlenmedi.",
                ))
            return

        if self.birim_zorla:
            rapor.birim_secim_kaynagi = "KULLANICI_SECIMI"
            sonuc = self.birim_sonucu
            rapor.birim_medyan = sonuc.medyan
            rapor.birim_olcum_adedi = sonuc.adet
            rapor.birim_fiziksel_gozlem_adedi = sonuc.fiziksel_gozlem_adedi
            rapor.birim_bagimsiz_kaynak_adedi = sonuc.bagimsiz_kaynak_adedi
            geometrik_aday = sonuc.geometrik_birim_adayi or sonuc.birim
            rapor.birim_geometrik_adayi = geometrik_aday
            baslik_celiskili = bool(baslik and baslik != self.ayar.birim)
            geometri_celiskili = bool(geometrik_aday and geometrik_aday != self.ayar.birim)
            if kod not in (None, 0, *DESTEKLENEN_INSUNITS):
                rapor.birim_durumu = "KULLANICI_SECIMI_BASLIK_DESTEKLENMIYOR"
                rapor.birim_guven_aciklamasi = (
                    "Analiz birimi kullanıcı tarafından seçildi; sıfır olmayan DXF birim başlığı desteklenmediği için "
                    "başlıkla fiziksel uyum doğrulanamadı."
                )
                rapor.bulgular.append(Bulgu(
                    "BIRIM_BASLIK_DESTEKLENMIYOR", "UYARI",
                    f"DXF $INSUNITS={kod} desteklenmiyor; açık kullanıcı birimi {self.ayar.birim} ile analiz sürdürüldü, fiziksel birim doğrulanmadı.",
                ))
            else:
                if baslik_celiskili and geometri_celiskili:
                    rapor.birim_durumu = "KULLANICI_SECIMI_BASLIK_VE_GEOMETRI_CELISKILI"
                elif baslik_celiskili:
                    rapor.birim_durumu = "KULLANICI_SECIMI_BASLIK_CELISKILI"
                elif geometri_celiskili:
                    rapor.birim_durumu = "KULLANICI_SECIMI_GEOMETRI_CELISKILI"
                elif baslik:
                    rapor.birim_durumu = "KULLANICI_SECIMI_BASLIK_UYUMLU"
                else:
                    rapor.birim_durumu = "KULLANICI_SECIMI_BASLIK_BELIRSIZ"
                rapor.birim_guven_aciklamasi = (
                    f"Analiz birimi kullanıcı tarafından seçildi; geometrik aday {geometrik_aday or 'belirsiz'}, "
                    f"DXF başlık birimi {baslik or 'tanınmıyor'}. Bu kanıtlar fiziksel birimi bağımsız doğrulamaz."
                )
                if baslik_celiskili:
                    rapor.bulgular.append(Bulgu(
                        "BIRIM_SECIM_BASLIK_CELISKISI", "UYARI",
                        f"Açık birim seçimi {self.ayar.birim}, DXF başlığı {baslik}; fiziksel birim doğrulanmadı.",
                    ))
                if geometri_celiskili:
                    rapor.bulgular.append(Bulgu(
                        "BIRIM_SECIM_GEO_CELISKISI", "UYARI",
                        f"Açık birim seçimi {self.ayar.birim}, doğrulanmış geometri {geometrik_aday} hipotezini destekliyor; analiz seçilen birimle sürdürüldü, fiziksel birim doğrulanmadı.",
                    ))
            if kod in (None, 0, *DESTEKLENEN_INSUNITS) and baslik and geometrik_aday and baslik != geometrik_aday:
                # Preserve the existing finding as a warning in an explicitly
                # selected run; the automatic path still blocks this conflict.
                rapor.bulgular.append(Bulgu(
                    "BIRIM_BASLIK_UYUSMUYOR", "UYARI",
                    f"DXF başlığı {baslik}, geometrik aday {geometrik_aday}; kullanıcı seçimi bu çelişkiyi otomatik çözmez.",
                ))
            return

        sonuc = self.birim_sonucu
        rapor.birim_secim_kaynagi = "OTOMATIK_GEOMETRI"
        rapor.birim_medyan = sonuc.medyan
        rapor.birim_olcum_adedi = sonuc.adet
        rapor.birim_fiziksel_gozlem_adedi = sonuc.fiziksel_gozlem_adedi
        rapor.birim_bagimsiz_kaynak_adedi = sonuc.bagimsiz_kaynak_adedi
        rapor.birim_geometrik_adayi = sonuc.geometrik_birim_adayi or sonuc.birim
        rapor.birim_durumu = (
            "OTOMATIK_GEOMETRI_BASLIK_UYUMLU" if baslik
            else "OTOMATIK_GEOMETRI_BASLIK_YOK"
        )
        rapor.birim_guven_aciklamasi = (
            "Birim, doğrulanmış kesit geometrilerinin boyut aralığı sezgisiyle seçildi; "
            "fiziksel birim bağımsız ölçüyle doğrulanmış değildir."
        )
        rapor.bulgular.extend(sonuc.bulgular)

    def _bolge_cikis_kontrol(self, cikis):
        if self.analiz_bolgesi is not None and Path(cikis).resolve() == self.dosya_yolu.resolve():
            raise ValueError("Bölge analizi için kaynak dosyadan farklı bir çıktı yolu gerekli")

    @property
    def rapor(self) -> AnalizRaporu | None:
        return self.son_rapor

    def temizle(self, cikis_yolu: str | Path | None = None, gorsel_hata: bool = False) -> AnalizRaporu:
        cikis = self._cikis_yolu(cikis_yolu)
        self._bolge_cikis_kontrol(cikis)
        rapor = AnalizRaporu(
            dosya_adi=str(self.dosya_yolu),
            cikis_dosyasi=str(cikis),
            birim=self.ayar.birim,
            katmanlar=self.katman_sonucu.katmanlar,
        )

        self._bolge_rapora_ekle(rapor)
        self._dwg_rapora_ekle(rapor)
        rapor.bulgular.extend(self.katman_sonucu.bulgular)
        self._birim_rapora_ekle(rapor)

        # Blok ölçek / dönüş açısı kontrolleri
        blok_sonuc = blok_tani(self.doc)
        for b in blok_sonuc.bulgular:
            if b.kod != "BLOK_SIFIR_OLCEK":
                rapor.bulgular.append(b)

        # 1. Kolonları işle
        kolon_sonuc = kolonlari_isle(
            self.doc, self.msp, self.kolon_katmanlari, self.ayar, duzelt=True
        )
        rapor.kolon_sayisi = len(kolon_sonuc.merkezler)
        rapor.poly_kolon_sayisi = sum(1 for k in kolon_sonuc.kolonlar if k.tur in ("POLYLINE", "CIRCLE", "LINE_LOOP"))
        rapor.blok_kolon_sayisi = sum(1 for k in kolon_sonuc.kolonlar if k.tur == "INSERT")
        rapor.acik_kolon_kapatilan = kolon_sonuc.acik_kapatilan
        rapor.cakisik_kolon_silinen = kolon_sonuc.cakisik_kolon_sayisi
        rapor.gecersiz_kolon_silinen = kolon_sonuc.gecersiz_sayisi
        rapor.cakisik_blok_sayisi = kolon_sonuc.cakisik_blok_sayisi
        rapor.sifir_olcek_blok_sayisi = kolon_sonuc.sifir_olcek_sayisi
        rapor.bulgular.extend(kolon_sonuc.bulgular)

        # 2. Kirişleri işle
        kiris_sonuc = kirisleri_isle(
            self.doc,
            self.msp,
            self.kiris_katmanlari,
            kolon_sonuc.merkezler,
            self.ayar,
            duzelt=True,
            eksen_uret=True,
            perde_katmanlari=self.perde_katmanlari,
            kaynak_doc=self.kaynak_doc,
            analiz_bolgesi=self.analiz_bolgesi,
        )
        rapor.kiris_sayisi = len(kiris_sonuc.nihai_kirisler)
        rapor.guvenilir_kiris_sayisi = len(kiris_sonuc.guvenilir_adaylar)
        rapor.belirsiz_kiris_sayisi = len(kiris_sonuc.belirsiz_adaylar)
        rapor.kiris_adaylari = kiris_sonuc.guvenilir_adaylar + kiris_sonuc.belirsiz_adaylar
        rapor.kiris_sembolleri = kiris_sonuc.aks_sembolleri
        rapor.kiris_kanit_ozeti = {
            "geometrik_cift_adedi": sum(a.get("kanitlar", {}).get("geometri", {}).get("durum") == "GEOMETRIK_CIFT" for a in rapor.kiris_adaylari),
            "kaynakta_eslesen_etiket_adedi": sum(a.get("kanitlar", {}).get("kaynak_etiket", {}).get("durum") == "KAYNAKTA_ESLESTI" for a in rapor.kiris_adaylari),
            "etiket_belirsiz_adedi": sum(a.get("kanitlar", {}).get("kaynak_etiket", {}).get("durum") != "KAYNAKTA_ESLESTI" for a in rapor.kiris_adaylari),
            "uc_destegi_belirsiz_adedi": sum(a.get("kanitlar", {}).get("uc_destegi", {}).get("durum") == "BELIRSIZ" for a in rapor.kiris_adaylari),
            "fiziksel_kiris_dogrulanan_adedi": 0,
            "aciklama": "Geometri eşleşmesi aday kanıtıdır; KZ etiketi kaynak pafta ilişkisi, uç desteği ise fiziksel mesnet doğrulaması değildir.",
        }
        rapor.cift_cizgi_eksen_sayisi = len(kiris_sonuc.eksenler)
        rapor.tek_cizgi_sayisi = len(kiris_sonuc.tek_cizgiler)
        rapor.uc_yakalanan_kiris = kiris_sonuc.yakalanan_uc_sayisi
        rapor.cakisik_kiris_silinen = kiris_sonuc.cakisik_silinen_sayisi
        rapor.sifir_boy_kiris_silinen = kiris_sonuc.sifir_boy_silinen_sayisi
        rapor.kolon_disi_uc_sayisi = kiris_sonuc.kolon_disi_uc_sayisi
        rapor.bulgular.extend(kiris_sonuc.bulgular)

        # 2b. Perde duvarları işle
        perde_sonuc = perdeleri_isle(
            self.doc, self.msp, self.perde_katmanlari, self.ayar, duzelt=True,
            ortak_katmanlar=self.kolon_katmanlari,
        )
        rapor.perde_sayisi = len(perde_sonuc.perdeler)
        rapor.perde_eksen_sayisi = len(perde_sonuc.eksenler)
        rapor.geometrik_perde_adaylari = perde_sonuc.geometrik_adaylar
        rapor.bulgular.extend(perde_sonuc.bulgular)

        rapor.dikey_elemanlar = _dikey_siniflandir(self.doc, kolon_sonuc.kolonlar, perde_sonuc.perdeler, self.ayar.birim, bool(self.birim_zorla), self.kolon_katmanlari,
                                                   source_doc=self.kaynak_doc, analiz_bolgesi=self.analiz_bolgesi,
                                                   olcek_modeli=self.ayar.olcek_modeli)
        rapor.tekil_dikey_geometri_adedi = len(rapor.dikey_elemanlar)
        rapor.dikey_sinif_sayilari = {name:sum(e['sinif']==name for e in rapor.dikey_elemanlar) for name in ('KOLON','PERDE_ADAYI','SINIRDA_BELIRSIZ','BELIRSIZ')}
        for e in rapor.dikey_elemanlar:
            if e['sinif'] != 'KOLON':
                rapor.bulgular.append(Bulgu('DIKEY_ELEMAN_SINIFI_BELIRSIZ', 'UYARI', e['gerekce'], konum=e['merkez'], handle=e['handle'], detay={'sinif':e['sinif']}))
            if e.get('kaynak_handle_guveni') != 'DOGRULANDI':
                rapor.bulgular.append(Bulgu(
                    'KAYNAK_HANDLE_BELIRSIZ', 'UYARI',
                    'Dikey elemanın özgün kaynak handle ilişkisi doğrulanamadı; analiz handle kaynak kimliği olarak kullanılmadı.',
                    konum=e['merkez'], handle=e.get('handle', ''),
                    detay={'analiz_handle':e.get('analiz_handle', ''), 'sinif':e['sinif']},
                ))
            for label_key in ('etiket_adayi', 'olcu_notu_adayi'):
                label = e.get(label_key)
                if label and label.get('kaynak_handle_guveni') != 'DOGRULANDI':
                    rapor.bulgular.append(Bulgu(
                        'KAYNAK_HANDLE_BELIRSIZ', 'UYARI',
                        'Yakın etiket/ölçü notunun özgün kaynak handle ilişkisi doğrulanamadı.',
                        konum=e['merkez'], handle='',
                        detay={'analiz_handle':label.get('analiz_handle', ''), 'alan':label_key},
                    ))

        # 2c. Enkesit ön kontrolleri
        kontrol_kolonlari = [k for k,e in zip(kolon_sonuc.kolonlar, rapor.dikey_elemanlar)
                             if e['sinif'] == 'KOLON' or k.olcu_durumu != KolonOlcuDurumu.KESIN]
        rapor.bulgular.extend(tbdy_on_kontrol(SimpleNamespace(kolonlar=kontrol_kolonlari), self.ayar))

        if gorsel_hata:
            hatalari_ciz(self.doc, self.msp, rapor.bulgular, self.ayar)

        # 3. Kısa kenar uyarısı
        kesin_kisa_kenarlar = [
            self.ayar.olcek_modeli.uzunluk_hamdan_fiziksele(kolon.kisa_kenar)
            for kolon in kolon_sonuc.kolonlar
            if kolon.olcu_durumu == KolonOlcuDurumu.KESIN and kolon.kisa_kenar > 0
        ]
        if kesin_kisa_kenarlar:
            med = statistics.median(kesin_kisa_kenarlar)
            if self.ayar.birim == "cm" and (med < 5 or med > 150):
                rapor.bulgular.append(
                    Bulgu(
                        "BIRIM_OLCEK_UYARISI",
                        "UYARI",
                        f"Kolon kısa kenar medyanı {med:.1f}, çizim cm değil (m/mm) olabilir.",
                    )
                )

        guvenli_kaydet(self.doc, cikis, giris_yolu=self.dosya_yolu)
        self.son_rapor = rapor
        return rapor

    def aks_uret(self, cikis_yolu: str | Path | None = None, gorsel_hata: bool = False) -> AnalizRaporu:
        cikis = self._cikis_yolu(cikis_yolu)
        self._bolge_cikis_kontrol(cikis)
        yeni_rapor = self.son_rapor is None
        rapor = self.son_rapor or AnalizRaporu(
            dosya_adi=str(self.dosya_yolu),
            cikis_dosyasi=str(cikis),
            birim=self.ayar.birim,
            katmanlar=self.katman_sonucu.katmanlar,
        )
        rapor.cikis_dosyasi = str(cikis)
        if yeni_rapor:
            self._birim_rapora_ekle(rapor)
            self._bolge_rapora_ekle(rapor)
        self._dwg_rapora_ekle(rapor)

        kolon_sonuc = kolonlari_isle(
            self.doc, self.msp, self.kolon_katmanlari, self.ayar, duzelt=False
        )
        rapor.kolon_sayisi = len(kolon_sonuc.merkezler)
        # Region-isolated polylines carry temporary analysis handles. Resolve
        # their original identities before recording axis-estimate provenance.
        source_handles = getattr(self.doc, "_bolge_kaynak_handle", {})
        source_insert_map = getattr(self.doc, "_bolge_kaynak_insert", {})
        isolated = hasattr(self.doc, "_bolge_kaynak_handle")
        for column in kolon_sonuc.kolonlar:
            if not column.kaynak_handle:
                column.kaynak_handle = _kaynak_handle_coz(column.handle, source_handles, isolated)
            if not column.kaynak_insert_handle:
                column.kaynak_insert_handle = _kaynak_insert_coz(column.handle, source_insert_map, isolated)
                if column.kaynak_insert_handle:
                    column.insert_zinciri = _kaynak_zinciri_coz(
                        column.insert_zinciri, source_insert_map, isolated
                    )

        aks_doc = self.kaynak_doc if self.analiz_bolgesi is not None else self.doc
        kaynak_aks_sonuc = kaynak_akslari_oku(
            aks_doc, aks_doc.modelspace(), self.aks_katmanlari, self.ayar,
            bolge=self.analiz_bolgesi,
        )
        ortak_rol_katmanlari = sorted(
            set(self.aks_katmanlari)
            & (set(self.kolon_katmanlari) | set(self.kiris_katmanlari) | set(self.perde_katmanlari))
        )
        ortak_rol_katman_seti = {name.upper() for name in ortak_rol_katmanlari}
        if kaynak_aks_sonuc is not None and ortak_rol_katmanlari:
            kept = []
            demoted = []
            for axis in kaynak_aks_sonuc.kaynak_akslar:
                if str(axis.get("katman", "")).upper() not in ortak_rol_katman_seti:
                    kept.append(axis)
                    continue
                demoted.append(axis)
                coordinate = float(axis["koordinat"])
                start, end = float(axis["baslangic"]), float(axis["bitis"])
                geometry = ([coordinate, start], [coordinate, end]) if axis["yon"] == "D" else (
                    [start, coordinate], [end, coordinate]
                )
                handles = list(axis.get("kaynak_handlelar", []))
                kaynak_aks_sonuc.kaynak_aks_adaylari.append({
                    "durum": "AKS_KATMANI_ROL_CAKISMASI_BELIRSIZ",
                    "kaynak_tur": "LINE_GROUP",
                    "kaynak_handle": handles[0] if len(handles) == 1 else "",
                    "kaynak_handlelar": handles,
                    "kaynak_katman": axis.get("katman", ""),
                    "yon": axis.get("yon"),
                    "koordinat": coordinate,
                    "baslangic": start,
                    "bitis": end,
                    "geometri": geometry,
                    "insert_zinciri": list(axis.get("insert_zinciri", [])),
                    "yerlesim_kimligi": axis.get("yerlesim_kimligi", ""),
                    "etiket_aday_handlelari": list(axis.get("etiket_aday_handlelar", [])),
                    "etiket_kaynak_iliskileri": list(axis.get("etiket_kaynak_iliskileri", [])),
                    "balon_kaynak_iliskileri": list(axis.get("balon_kaynak_iliskileri", [])),
                    "gerekce": "Aynı kaynak katmanı başka bir analiz rolüne de verildi; çizgi grubu bu nedenle kaynak aks olarak sayılmadı ve inceleme adayı olarak korundu.",
                })
            if demoted:
                kaynak_aks_sonuc.kaynak_akslar = kept
                kaynak_aks_sonuc.xs = sorted(axis["koordinat"] for axis in kept if axis["yon"] == "D")
                kaynak_aks_sonuc.ys = sorted(axis["koordinat"] for axis in kept if axis["yon"] == "Y")
                kaynak_aks_sonuc.dusey_aks_sayisi = len(kaynak_aks_sonuc.xs)
                kaynak_aks_sonuc.yatay_aks_sayisi = len(kaynak_aks_sonuc.ys)
                kaynak_aks_sonuc.aciklik_x = [round(b-a, 1) for a, b in zip(kaynak_aks_sonuc.xs, kaynak_aks_sonuc.xs[1:])]
                kaynak_aks_sonuc.aciklik_y = [round(b-a, 1) for a, b in zip(kaynak_aks_sonuc.ys, kaynak_aks_sonuc.ys[1:])]
                kaynak_aks_sonuc.bulgular.append(Bulgu(
                    "AKS_KATMANI_ROL_CAKISMASI", "UYARI",
                    "Aks için seçilen kaynak katmanı kolon, kiriş veya perde analizinde de kullanılıyor; bu katmandaki çizgi grupları kaynak aks sayılmadı.",
                    detay={"katmanlar": ortak_rol_katmanlari,
                           "inceleme_adayina_donusturulen_aks_grubu": len(demoted)},
                ))
        if kaynak_aks_sonuc is None or not kaynak_aks_sonuc.kaynak_akslar:
            if kaynak_aks_sonuc is not None:
                rapor.kaynak_aks_adaylari = kaynak_aks_sonuc.kaynak_aks_adaylari
            if not kolon_sonuc.merkezler:
                if kaynak_aks_sonuc is not None:
                    rapor.bulgular.extend(kaynak_aks_sonuc.bulgular)
                rapor.bulgular.append(
                    Bulgu("KOLON_BULUNAMADI", "HATA", "Kaynak aks ve aks tahmini için kolon bulunamadı")
                )
                self.son_rapor = rapor
                return rapor
            aks_sonuc = akslari_isle(
                self.doc, self.msp, kolon_sonuc.merkezler, self.ayar,
                duzelt=self.analiz_bolgesi is None, aks_katman=self.aks_katmanlari[0] if self.aks_katmanlari else "AKS",
                kolonlar=kolon_sonuc.kolonlar,
                kiris_adaylari=getattr(rapor, "kiris_adaylari", []),
                kaynak_aks_adaylari=(kaynak_aks_sonuc.kaynak_aks_adaylari if kaynak_aks_sonuc else []),
                boyut_nesneleri=_bolge_boyut_nesneleri(aks_doc, self.analiz_bolgesi),
            )
            aks_sonuc.bulgular.append(Bulgu("AKS_TAHMIN", "BILGI", "Kaynak aks bulunamadı; akslar kolon merkezlerinden tahmin edildi."))
            if kaynak_aks_sonuc is not None:
                aks_sonuc.kaynak_aks_adaylari = kaynak_aks_sonuc.kaynak_aks_adaylari
                aks_sonuc.bulgular.extend(kaynak_aks_sonuc.bulgular)
        else:
            aks_sonuc = kaynak_aks_sonuc
        rapor.aks_kaynagi = aks_sonuc.kaynak
        rapor.kaynak_akslar = aks_sonuc.kaynak_akslar
        rapor.kaynak_aks_adaylari = aks_sonuc.kaynak_aks_adaylari
        rapor.tahmini_akslar = aks_sonuc.tahmini_akslar
        rapor.dusey_aks_sayisi = aks_sonuc.dusey_aks_sayisi
        rapor.yatay_aks_sayisi = aks_sonuc.yatay_aks_sayisi
        rapor.aciklik_x = aks_sonuc.aciklik_x
        rapor.aciklik_y = aks_sonuc.aciklik_y
        rapor.bos_aks_kesisimi = aks_sonuc.bos_kesisim
        rapor.bulgular.extend(aks_sonuc.bulgular)

        if gorsel_hata:
            hatalari_ciz(self.doc, self.msp, rapor.bulgular, self.ayar)

        guvenli_kaydet(self.doc, cikis, giris_yolu=self.dosya_yolu)
        self.son_rapor = rapor
        return rapor

    def hatalari_isaretle(self, cikis_yolu: str | Path | None = None) -> int:
        cikis = self._cikis_yolu(cikis_yolu)
        self._bolge_cikis_kontrol(cikis)
        if self.son_rapor is None:
            self.temizle(cikis, gorsel_hata=False)
        adet = hatalari_ciz(self.doc, self.msp, self.son_rapor.bulgular, self.ayar)
        guvenli_kaydet(self.doc, cikis, giris_yolu=self.dosya_yolu)
        return adet
