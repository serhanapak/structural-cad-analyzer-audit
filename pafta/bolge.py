"""Analiz için kaynak çizime dokunmadan, tam içerilen geometriyi ayır."""
import math
from collections import Counter

import ezdxf
from ezdxf import bbox


DESTEKLENEN = {"LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE", "ARC", "HATCH", "TEXT", "MTEXT"}


def bolge_dogrula(bolge):
    try:
        values = tuple(float(x) for x in bolge)
    except (TypeError, ValueError) as exc:
        raise ValueError("Analiz bölgesi dört sonlu koordinat içermeli") from exc
    if len(values) != 4 or not all(math.isfinite(x) for x in values):
        raise ValueError("Analiz bölgesi dört sonlu koordinat içermeli")
    if values[0] >= values[2] or values[1] >= values[3]:
        raise ValueError("Analiz bölgesinde minimum koordinatlar maksimumlardan küçük olmalı")
    return values


def bolge_belgesi_olustur(doc, bolge, katmanlar=None):
    """Tam içerme: kesişen, hesaplanamayan ve desteklenmeyen nesneler dışlanır."""
    xmin, ymin, xmax, ymax = bolge
    target = ezdxf.new(doc.dxfversion if doc.dxfversion >= "AC1015" else "AC1015")
    target._bolge_kaynak_handle = {}
    # Synthetic INSERT handles in the isolated document are implementation
    # details. Keep their relation to the original INSERT separately.
    target._bolge_kaynak_insert = {}
    target.header["$INSUNITS"] = doc.header.get("$INSUNITS", 0)
    for layer in doc.layers:
        if layer.dxf.name not in target.layers:
            target.layers.add(layer.dxf.name)
    omitted = Counter()
    included = Counter()
    details = Counter()
    warnings = Counter()
    records = []
    record_limit = 1000
    katmanlar = katmanlar or {}
    kolon = {x.upper() for x in (katmanlar.get('KOLON') or ['KOLON'])}
    duz = {x.upper() for x in (katmanlar.get('KIRIS') or ['KIRIS'])}
    duz.update(x.upper() for x in katmanlar.get('PERDE', []))

    def record(entity, reason, parent=None, hedef=None, placement=None):
        if len(records) >= record_limit:
            return
        source = getattr(entity, 'source_of_copy', None) or entity
        placement = placement or {}
        records.append({'tur': entity.dxftype(), 'kaynak_handle': source.dxf.get('handle'),
                        'kaynak_katman': source.dxf.get('layer', '0'),
                        'insert_zinciri': [parent.dxf.handle] if parent is not None else [],
                        'kaynak_insert_handle': parent.dxf.handle if parent is not None else '',
                        'yerlesim_kimligi': placement.get('yerlesim_kimligi', ''),
                        'yerlesim_satir': placement.get('yerlesim_satir'),
                        'yerlesim_sutun': placement.get('yerlesim_sutun'),
                        'neden': reason, 'hedef_handle': hedef})

    def discard(entity, reason, parent=None, placement=None):
        omitted[entity.dxftype()] += 1
        details[reason] += 1
        record(entity, reason, parent, placement=placement)

    def add(entity, layout, source_layer=None, parent=None, placement=None):
        typ = entity.dxftype()
        if typ not in DESTEKLENEN:
            discard(entity, "desteklenmeyen", parent)
            return
        try:
            bounds = bbox.extents([entity], fast=True)
            if not bounds.has_data:
                raise ValueError("sınır yok")
            lo, hi = bounds.extmin, bounds.extmax
            if not all(math.isfinite(v) for v in (lo.x, lo.y, hi.x, hi.y)):
                raise ValueError("sınır sonlu değil")
        except Exception:
            discard(entity, "sinir_hesaplanamadi", parent)
            return
        if lo.x >= xmin and lo.y >= ymin and hi.x <= xmax and hi.y <= ymax:
            try:
                clone = entity.copy()
                if source_layer and clone.dxf.layer == "0":
                    clone.dxf.layer = source_layer
                layout.add_foreign_entity(clone, copy=False)
                source = getattr(entity, 'source_of_copy', None) or entity
                target._bolge_kaynak_handle[clone.dxf.handle] = source.dxf.get('handle')
                if parent is not None:
                    placement = placement or {}
                    target._bolge_kaynak_insert[clone.dxf.handle] = {
                        "kaynak_insert_handle": parent.dxf.handle,
                        "insert_zinciri": (parent.dxf.handle,),
                        "yerlesim_kimligi": placement.get("yerlesim_kimligi", ""),
                        "yerlesim_satir": placement.get("yerlesim_satir"),
                        "yerlesim_sutun": placement.get("yerlesim_sutun"),
                    }
                included[typ] += 1
                record(entity, 'alindi', parent, clone.dxf.handle, placement)
            except Exception:
                discard(entity, "aktarilamadi", parent, placement)
        else:
            if hi.x < xmin or lo.x > xmax or hi.y < ymin or lo.y > ymax:
                discard(entity, "tamamen_disarida", parent)
            else:
                discard(entity, "siniri_kesen", parent)

    for entity in doc.modelspace():
        if entity.dxftype() != "INSERT":
            add(entity, target.modelspace())
            continue
        xs, ys = entity.dxf.get("xscale", 1), entity.dxf.get("yscale", 1)
        if not all(math.isfinite(v) and abs(v) >= 1e-6 for v in (xs, ys)):
            discard(entity, "gecersiz_insert")
            continue
        from ezdxf.xclip import XClip
        if XClip(entity).has_clipping_path:
            discard(entity, "xclip_desteklenmiyor")
            continue
        # ATTRIB konumları INSERT'e bağlıdır; dizi ve dönüşüm durumlarında
        # güvenilir şekilde eşlenemediklerinden sessizce atmak yerine bildir.
        for attrib in entity.attribs:
            discard(attrib, 'attrib_donusumu_desteklenmiyor', entity)
        refs = iter(entity.multi_insert()) if entity.mcount > 1 else iter((entity,))
        seen_offsets = set()
        placements = []
        if entity.mcount > 1:
            for row in range(entity.dxf.row_count):
                for col in range(entity.dxf.column_count):
                    offset = (col * entity.dxf.column_spacing, row * entity.dxf.row_spacing)
                    if offset in seen_offsets:
                        continue
                    seen_offsets.add(offset)
                    try:
                        placements.append((next(refs), row + 1, col + 1))
                    except StopIteration:
                        break
        else:
            placements.append((entity, None, None))
        for ref, row, col in placements:
            placement = {
                "yerlesim_kimligi": f"r{row}:c{col}" if row is not None else "",
                "yerlesim_satir": row,
                "yerlesim_sutun": col,
            }
            block = target.blocks.new_anonymous_block()
            def skipped(e, reason):
                discard(e, "insert_donusumu_desteklenmiyor", entity, placement)
            try:
                non_uniform = not math.isclose(abs(xs), abs(ys), rel_tol=1e-12, abs_tol=1e-12)
                children = list(ref.virtual_entities(skipped_entity_callback=skipped))
                for child in children:
                    # ezdxf, eşit olmayan ölçekli INSERT metinlerinde yanlış
                    # dönüşüm olabileceğini belirtir; etiketi tahmin etme.
                    if non_uniform and child.dxftype() in ("TEXT", "MTEXT", "ATTRIB"):
                        discard(child, "insert_metin_olcegi_belirsiz", entity, placement)
                        continue
                    layer = child.dxf.layer if child.dxf.layer != '0' else entity.dxf.layer
                    # Kolon katmanları blok olarak kalır: HATCH ve eski blok
                    # kolon tespiti ile birim kanıtının kaynak niteliği korunur.
                    layout = target.modelspace() if (child.dxftype() in ('LINE', 'LWPOLYLINE') and layer.upper() in duz and layer.upper() not in kolon) else block
                    if child.dxftype() in ('LINE', 'LWPOLYLINE') and layer.upper() in duz and layer.upper() in kolon:
                        warnings['kolon_kiris_perde_katmani_cakisiyor'] += 1
                        record(child, 'motor_kapsami_katman_cakismasi', entity, placement=placement)
                    add(child, layout, entity.dxf.layer, entity, placement)
            except Exception:
                discard(entity, "insert_donusumu_desteklenmiyor", entity, placement)
                continue
            if len(block):
                try:
                    wrapper = target.modelspace().add_blockref(block.name, (0, 0), dxfattribs={"layer": entity.dxf.layer})
                    target._bolge_kaynak_insert[wrapper.dxf.handle] = {
                        "kaynak_insert_handle": entity.dxf.handle,
                        "insert_zinciri": (entity.dxf.handle,),
                        "yerlesim_kimligi": f"r{row}:c{col}" if row is not None else "",
                        "yerlesim_satir": row,
                        "yerlesim_sutun": col,
                    }
                except Exception:
                    for child in block:
                        included[child.dxftype()] -= 1
                        records[:] = [r for r in records if r['hedef_handle'] != child.dxf.handle]
                        discard(child, 'blok_aktarilamadi', entity, placement)
    return target, {"politika": "tam_icerme", "alinan_turler": dict(included),
                    "dislanan_turler": dict(omitted), "dislanma_nedenleri": dict(details),
                    "motor_uyarilari": dict(warnings), "izlenebilirlik": records,
                    "izlenebilirlik_sinirli": sum(included.values()) + sum(omitted.values()) + sum(warnings.values()) > record_limit}
