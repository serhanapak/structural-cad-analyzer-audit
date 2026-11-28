import math
from dataclasses import dataclass, field

from ezdxf.math import Matrix44

from pafta.hata import Bulgu
from pafta.isaret import (
    appid_tanimla,
    isaretle,
    isaretli_mi,
    uretilenleri_temizle,
    ISARET_PERDE_EKSEN,
)
from pafta.kolon import _hatch_kolon_olculeri
from pafta.geometri import (
    dikdortgen_kenar_olculeri,
    dikdortgen_koselerini_normalize_et,
    ortogonal_poligon_ozellikleri,
)
from ortak import katmandakiler, merkez

PERDE_EKSEN_KATMAN = "PERDE_EKSEN"
# Eşik çevresindeki bu bant yalnız manuel geometrik inceleme içindir; CAD
# koordinat hassasiyeti, ölçüm belirsizliği veya yönetmelik toleransı değildir.
PERDE_ORAN_BELIRSIZLIK_BANDI = 0.001


def perde_orani_sinifla(kisa, uzun):
    """Return a geometric candidate outside the inclusive manual-review band.

    The band is a review policy, not a claim about coordinate or measurement
    accuracy and not a regulatory tolerance.
    """
    if not all(math.isfinite(v) and v > 0 for v in (kisa, uzun)):
        return None
    ratio = uzun / kisa
    if not math.isfinite(ratio):
        return None
    alt_sinir = 6.0 - PERDE_ORAN_BELIRSIZLIK_BANDI
    ust_sinir = 6.0 + PERDE_ORAN_BELIRSIZLIK_BANDI
    # Compare against the same computed endpoints used by callers/tests so
    # decimal endpoint values are included consistently despite binary floats.
    if alt_sinir <= ratio <= ust_sinir:
        return "SINIRDA_BELIRSIZ"
    return "PERDE_ADAYI" if ratio > ust_sinir else None


@dataclass
class PerdeBilgi:
    merkez: tuple[float, float]
    uzunluk: float
    kalinlik: float
    oran: float
    eksen: tuple[tuple[float, float], tuple[float, float]]
    tur: str = "POLYLINE"
    handle: str = ""
    katman: str = ""
    # New traceability/geometry fields are additive; legacy attributes retain
    # their meaning for callers that consume ``perdeler``.
    kaynak_handle: str = ""
    insert_zinciri: tuple[str, ...] = ()
    geometri_dogrulandi: bool = False
    geometri_noktalari: tuple[tuple[float, float], ...] = ()
    kutu: tuple[float, float, float, float] | None = None
    alan: float | None = None
    sinif: str = "BELIRSIZ"
    sinif_gerekcesi: str = ""
    # Additive provenance fields. ``handle``/``kaynak_handle`` retain their
    # historic child-entity meaning; placement identity belongs to the parent.
    kaynak_insert_handle: str = ""
    yerlesim_kimligi: str = ""
    yerlesim_satir: int | None = None
    yerlesim_sutun: int | None = None
    kaynak_iliskileri: tuple[dict, ...] = ()


@dataclass
class PerdeAnalizSonucu:
    perdeler: list[PerdeBilgi] = field(default_factory=list)
    eksenler: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    bulgular: list[Bulgu] = field(default_factory=list)
    # Shared column/wall layer findings are geometric review candidates, not
    # additional physical elements and do not affect legacy counters. Kept
    # last so existing positional construction remains compatible.
    geometrik_adaylar: list[dict] = field(default_factory=list)


def _duz_kapali_noktalari(entity):
    """Resolve one flat, straight closed boundary to WCS XY points."""
    try:
        kind = entity.dxftype()
        elevation = entity.dxf.get("elevation", 0.0)
        elevation = float(elevation.z if hasattr(elevation, "z") else elevation)
        if kind == "LWPOLYLINE":
            if not entity.closed:
                return None
            vertices = list(entity.get_points("xyb"))
            if len(vertices) < 4 or any(
                not all(math.isfinite(float(value)) for value in point[:3])
                or abs(float(point[2])) > 1e-12 for point in vertices
            ):
                return None
            local = [(float(point[0]), float(point[1])) for point in vertices]
        elif kind == "HATCH":
            if len(entity.paths) != 1:
                return None
            path = entity.paths[0]
            if hasattr(path, "vertices"):
                if not path.is_closed:
                    return None
                vertices = list(path.vertices)
                if len(vertices) < 4 or any(
                    len(point) > 2 and (not math.isfinite(float(point[2])) or abs(float(point[2])) > 1e-12)
                    for point in vertices
                ):
                    return None
                local = [(float(point[0]), float(point[1])) for point in vertices]
            else:
                # EdgePath is accepted only when it is a closed chain of line
                # segments. Arc/spline/ellipse boundaries are not linearized.
                edges = list(path.edges)
                if len(edges) < 4 or any(type(edge).__name__ != "LineEdge" for edge in edges):
                    return None
                starts = [(float(edge.start.x), float(edge.start.y)) for edge in edges]
                ends = [(float(edge.end.x), float(edge.end.y)) for edge in edges]
                extent = max(1.0, *(abs(value) for point in starts + ends for value in point))
                tol = extent * 1e-10
                if any(math.dist(ends[i], starts[(i + 1) % len(edges)]) > tol for i in range(len(edges))):
                    return None
                local = starts
        else:
            return None
        if not all(math.isfinite(value) for point in local for value in point):
            return None
        ocs = entity.ocs()
        wcs = [ocs.to_wcs((x, y, elevation)) for x, y in local]
        if not all(math.isfinite(value) for point in wcs for value in point):
            return None
        extent = max(1.0, *(math.dist(wcs[0], point) for point in wcs))
        tol = extent * 1e-10
        if max(point.z for point in wcs) - min(point.z for point in wcs) > tol:
            return None
        return [(float(point.x), float(point.y)) for point in wcs]
    except (ArithmeticError, TypeError, ValueError, AttributeError, IndexError):
        return None


def _sinir_ayni(a, b):
    if len(a) != len(b):
        return False
    extent = max(1.0, *(math.dist(a[0], point) for point in a), *(math.dist(b[0], point) for point in b))
    tol = extent * 1e-9
    return all(any(math.dist(p, q) <= tol for q in b) for p in a) and all(
        any(math.dist(q, p) <= tol for p in a) for q in b
    )


def _ortak_katman_adaylarini_ekle(doc, msp, katmanlar, sonuc, perde_katmanlari=()):
    selected = {str(layer).upper() for layer in katmanlar or ()}
    if not selected:
        return
    selected_wall_layers = {str(layer).upper() for layer in perde_katmanlari or ()}
    source_handles = getattr(doc, "_bolge_kaynak_handle", {})
    region_insert = getattr(doc, "_bolge_kaynak_insert", {})
    isolated = hasattr(doc, "_bolge_kaynak_handle")
    candidates = []

    def block_relevant(name, inherited_layer, visited=frozenset()):
        if name in visited:
            return False
        try:
            block = doc.blocks.get(name)
        except (AttributeError, KeyError, TypeError):
            return False
        visited = visited | {name}
        for source in block:
            child_layer = inherited_layer if str(source.dxf.get("layer", "0")) == "0" else source.dxf.layer
            if source.dxftype() in ("LWPOLYLINE", "HATCH") and str(child_layer).upper() in selected:
                return True
            if source.dxftype() == "INSERT" and (
                str(child_layer).upper() in selected
                or block_relevant(source.dxf.name, child_layer, visited)
            ):
                return True
        return False

    def relation(entity, layer, context=None):
        source = getattr(entity, "source_of_copy", None) or entity
        working_handle = source.dxf.get("handle", "") or ""
        source_handle = source_handles.get(working_handle, working_handle if not isolated else "")
        context = dict(context or region_insert.get(getattr(entity.dxf, "handle", ""), {}))
        chain = tuple(context.get("insert_zinciri", ()))
        parent = context.get("kaynak_insert_handle", chain[-1] if chain else "")
        return {
            "kaynak_handle": str(source_handle or ""),
            "analiz_handle": str(getattr(entity.dxf, "handle", "") or ""),
            "kaynak_insert_handle": str(parent or ""),
            "insert_zinciri": list(chain),
            "yerlesim_kimligi": str(context.get("yerlesim_kimligi", "") or ""),
            "katman": str(layer),
            "entity_turu": entity.dxftype(),
        }

    def add(entity, layer, context=None):
        points = _duz_kapali_noktalari(entity)
        shape = ortogonal_poligon_ozellikleri(points) if points is not None else None
        rectangle_class = None
        if shape is not None and shape["sekil"] == "DIKDORTGEN":
            side_a, side_b = shape["yerel_boyutlar"]
            short, long = min(side_a, side_b), max(side_a, side_b)
            rectangle_class = perde_orani_sinifla(short, long)
            if rectangle_class is not None:
                rel = relation(entity, layer, context)
                for existing in candidates:
                    if _sinir_ayni(existing["geometri"]["koseler"], shape["koseler"]):
                        key = (rel["kaynak_handle"], rel["kaynak_insert_handle"], rel["yerlesim_kimligi"], rel["entity_turu"])
                        known = {(r["kaynak_handle"], r["kaynak_insert_handle"], r["yerlesim_kimligi"], r["entity_turu"]) for r in existing["kaynak_iliskileri"]}
                        if key not in known:
                            existing["kaynak_iliskileri"].append(rel)
                        return
                reason = (
                    "Kapalı dikdörtgenin doğrulanmış ham geometri oranı 6 eşiğini aşıyor; fiziksel eleman türü belirlenmedi"
                    if rectangle_class == "PERDE_ADAYI" else
                    f"Kapalı dikdörtgenin oranı 6.0 ±{PERDE_ORAN_BELIRSIZLIK_BANDI:g} manuel geometrik inceleme bandında"
                )
                record = {key: value for key, value in shape.items() if key != "koseler"}
                record.update({
                    "koseler": [list(point) for point in shape["koseler"]],
                    "aday_turu": "ORTAK_DUSEY_KATMAN_DIKDORTGEN_PERDE_GEOMETRISI",
                    "geometrik_sinif": rectangle_class,
                    "fiziksel_tur": "BELIRSIZ",
                    "sinif": "FIZIKSEL_TUR_BELIRSIZ",
                    "gerekce": reason,
                    "kalinlik_ham": short,
                    "uzunluk_ham": long,
                    "en_boy_orani": long / short,
                    "kaynak_handle": rel["kaynak_handle"],
                    "analiz_handle": rel["analiz_handle"],
                    "katman": rel["katman"],
                    "entity_turu": rel["entity_turu"],
                    "kaynak_iliskileri": [rel],
                    "olcu_birimi": "HAM_CAD_BIRIMI",
                })
                candidates.append({"geometri": shape, "kaynak_iliskileri": [rel], "record": record})
                return
        if shape is None or shape["sekil"] not in ("L", "U", "T", "BILESIK"):
            if entity.dxftype() == "HATCH" and str(layer).upper() in selected:
                code = "PERDE_HATCH_COKLU_SINIR_DESTEKLENMIYOR" if len(entity.paths) != 1 else "PERDE_HATCH_SINIRI_DESTEKLENMIYOR"
                message = "HATCH çoklu path/iç boşluk içeriyor; birleşik kesit sınırı olarak yorumlanmadı" if len(entity.paths) != 1 else "HATCH sınırı tek kapalı, düzlemsel ve düz kenarlı ortogonal kontur olarak çözülemedi"
                sonuc.bulgular.append(Bulgu(code, "UYARI", message, handle=entity.dxf.get("handle", "")))
            elif entity.dxftype() == "LWPOLYLINE" and str(layer).upper() in selected and shape is None:
                sonuc.bulgular.append(Bulgu(
                    "PERDE_BILESIK_SINIR_DESTEKLENMIYOR", "UYARI",
                    "Ortak düşey katmandaki sınır açık, eğri, kendini kesen veya düzlemsel ortogonal olmayan geometri olarak çözülemedi",
                    handle=entity.dxf.get("handle", ""),
                ))
            return
        rel = relation(entity, layer, context)
        for existing in candidates:
            if _sinir_ayni(existing["geometri"]["koseler"], shape["koseler"]):
                key = (rel["kaynak_handle"], rel["kaynak_insert_handle"], rel["yerlesim_kimligi"], rel["entity_turu"])
                known = {(r["kaynak_handle"], r["kaynak_insert_handle"], r["yerlesim_kimligi"], r["entity_turu"]) for r in existing["kaynak_iliskileri"]}
                if key not in known:
                    existing["kaynak_iliskileri"].append(rel)
                return
        # Store the source boundary as an independent geometric review record.
        record = {key: value for key, value in shape.items() if key != "koseler"}
        record.update({
            "koseler": [list(point) for point in shape["koseler"]],
            "aday_turu": "ORTAK_DUSEY_KATMAN_BILESIK_KESIT",
            "sinif": "FIZIKSEL_TUR_BELIRSIZ",
            "gerekce": "Kapalı ortogonal birleşik kesit geometrisi doğrulandı; COLUMN/PERDE fiziksel türü belirlenmedi",
            "kaynak_handle": rel["kaynak_handle"],
            "analiz_handle": rel["analiz_handle"],
            "katman": rel["katman"],
            "entity_turu": rel["entity_turu"],
            "kaynak_iliskileri": [rel],
            "olcu_birimi": "HAM_CAD_BIRIMI",
        })
        candidates.append({"geometri": shape, "kaynak_iliskileri": [rel], "record": record})

    for entity in msp:
        layer = str(entity.dxf.get("layer", "0"))
        if layer.upper() in selected and entity.dxftype() == "LWPOLYLINE":
            add(entity, layer, region_insert.get(entity.dxf.handle))

    from ezdxf.xclip import XClip
    for insert in msp.query("INSERT"):
        try:
            if not block_relevant(insert.dxf.name, insert.dxf.layer):
                continue
        except (AttributeError, KeyError, TypeError):
            continue
        scale = (float(insert.dxf.get("xscale", 1.0)), float(insert.dxf.get("yscale", 1.0)), float(insert.dxf.get("zscale", 1.0)))
        if not all(math.isfinite(value) and abs(value) >= 1e-12 for value in scale):
            sonuc.bulgular.append(Bulgu("PERDE_INSERT_GECERSIZ", "UYARI", "Ortak katman geometrisi geçersiz INSERT ölçeği nedeniyle değerlendirilmedi", handle=insert.dxf.handle))
            continue
        if XClip(insert).has_clipping_path:
            sonuc.bulgular.append(Bulgu("PERDE_INSERT_XCLIP_DESTEKLENMIYOR", "UYARI", "XCLIP içeren ortak katman INSERT geometrisi değerlendirilmedi", handle=insert.dxf.handle))
            continue
        base_context = region_insert.get(insert.dxf.handle) or {
            "kaynak_insert_handle": insert.dxf.handle,
            "insert_zinciri": (insert.dxf.handle,),
        }
        for ref, row, col in _insert_placements(insert):
            context = dict(base_context)
            if row is not None:
                context.update(yerlesim_kimligi=f"r{row}:c{col}", yerlesim_satir=row, yerlesim_sutun=col)
            skipped = []
            try:
                children = list(ref.virtual_entities(skipped_entity_callback=lambda entity, reason: skipped.append((entity, reason))))
            except Exception as exc:
                sonuc.bulgular.append(Bulgu("PERDE_INSERT_DONUSUMU_BASARISIZ", "UYARI", f"Ortak katman INSERT geometrisi dönüştürülemedi: {exc}", handle=insert.dxf.handle))
                continue
            if skipped:
                for entity, _reason in skipped:
                    inherited = insert.dxf.layer if str(entity.dxf.get("layer", "0")) == "0" else entity.dxf.layer
                    if str(inherited).upper() in selected:
                        source = getattr(entity, "source_of_copy", None) or entity
                        sonuc.bulgular.append(Bulgu("PERDE_INSERT_COCUGU_DESTEKLENMIYOR", "UYARI", "Ortak katman INSERT içindeki geometri güvenle dönüştürülemedi", handle=source.dxf.get("handle") or insert.dxf.handle, detay={"insert_handle": insert.dxf.handle}))
            for child in children:
                child_layer = insert.dxf.layer if str(child.dxf.get("layer", "0")) == "0" else child.dxf.layer
                if child.dxftype() == "INSERT":
                    if str(child_layer).upper() in selected or block_relevant(child.dxf.name, child_layer):
                        source = getattr(child, "source_of_copy", None) or child
                        sonuc.bulgular.append(Bulgu("PERDE_IC_ICE_INSERT_DESTEKLENMIYOR", "UYARI", "Ortak katman iç içe INSERT geometrisi değerlendirilmedi", handle=source.dxf.get("handle") or insert.dxf.handle, detay={"insert_handle": insert.dxf.handle}))
                    continue
                if str(child_layer).upper() in selected and child.dxftype() in ("LWPOLYLINE", "HATCH"):
                    add(child, child_layer, context)

    # HATCH boundaries on layer 0 can duplicate a selected COLUMN layer
    # contour. Attach only exact geometric duplicates; unrelated hatch fill
    # patterns never become structural candidates.
    hatch_entities = list(msp.query("HATCH"))
    for hatch in hatch_entities:
        layer = str(hatch.dxf.get("layer", "0"))
        if layer.upper() in selected:
            add(hatch, layer, region_insert.get(hatch.dxf.handle))
            continue
        points = _duz_kapali_noktalari(hatch)
        shape = ortogonal_poligon_ozellikleri(points) if points is not None else None
        is_rectangle_wall_candidate = False
        if shape is not None and shape["sekil"] == "DIKDORTGEN":
            a, b = shape["yerel_boyutlar"]
            is_rectangle_wall_candidate = perde_orani_sinifla(min(a, b), max(a, b)) is not None
        if shape is None or (shape["sekil"] not in ("L", "U", "T", "BILESIK") and not is_rectangle_wall_candidate):
            if layer.upper() not in selected_wall_layers and (len(hatch.paths) != 1 or points is None):
                sonuc.bulgular.append(Bulgu(
                    "PERDE_HATCH_KATMANI_SECILMEDI", "UYARI",
                    "HATCH sınırı seçili kolon/perde katmanında değil; çoklu, eğri veya çözülemeyen sınır geometri adayı olarak kullanılmadı",
                    handle=hatch.dxf.get("handle", ""),
                    detay={"katman": layer, "path_sayisi": len(hatch.paths)},
                ))
            continue
        matched = False
        for existing in candidates:
            if _sinir_ayni(existing["geometri"]["koseler"], shape["koseler"]):
                rel = relation(hatch, layer)
                key = (rel["kaynak_handle"], rel["kaynak_insert_handle"], rel["yerlesim_kimligi"], rel["entity_turu"])
                known = {(r["kaynak_handle"], r["kaynak_insert_handle"], r["yerlesim_kimligi"], r["entity_turu"]) for r in existing["kaynak_iliskileri"]}
                if key not in known:
                    existing["kaynak_iliskileri"].append(rel)
                    existing["record"]["kaynak_iliskileri"].append(rel)
                matched = True
                break
        if not matched and layer.upper() not in selected_wall_layers:
            sonuc.bulgular.append(Bulgu(
                "PERDE_HATCH_KATMANI_SECILMEDI", "UYARI",
                "HATCH bileşik geometrisi mevcut ancak katmanı seçili kolon/perde bağlamında değil; aday olarak sınıflandırılmadı",
                handle=hatch.dxf.get("handle", ""),
                detay={"katman": layer, "sekil": shape["sekil"]},
            ))

    sonuc.geometrik_adaylar.extend(item["record"] for item in candidates)


def _wcs_polyline_geometry(entity):
    """Return a verified rectangular boundary in WCS XY, or None."""
    if not entity.closed:
        return None
    try:
        vertices = list(entity.get_points("xyb"))
        if any(not all(math.isfinite(float(v)) for v in p[:3]) for p in vertices):
            return None
        if any(abs(float(p[2])) > 1e-12 for p in vertices):
            return None
        elevation = entity.dxf.get("elevation", 0.0)
        elevation = float(elevation.z if hasattr(elevation, "z") else elevation)
        ocs = entity.ocs()
        points3 = [ocs.to_wcs((float(p[0]), float(p[1]), elevation)) for p in vertices]
        if len(points3) < 4 or not all(math.isfinite(v) for p in points3 for v in p):
            return None
        # A wall boundary tilted out of the drawing plane is not safely
        # measurable as a plan rectangle.
        if max(p.z for p in points3) - min(p.z for p in points3) > max(
            max(math.dist(points3[i], points3[(i + 1) % len(points3)]) for i in range(len(points3))), 1.0
        ) * 1e-10:
            return None
        points = [(float(p.x), float(p.y)) for p in points3]

        class _Poly:
            closed = True

            def get_points(self, _format):
                return [(x, y, 0.0) for x, y in points]

        normalized = dikdortgen_koselerini_normalize_et(_Poly())
        if normalized is None:
            return None
        points = list(normalized)
        sides = dikdortgen_kenar_olculeri(_Poly())
        if sides is None:
            return None
        return points, sides
    except (ArithmeticError, TypeError, ValueError, AttributeError):
        return None


def _hatch_geometry(entity):
    try:
        result = _hatch_kolon_olculeri(entity, Matrix44())
        if result is None:
            return None
        points, sides = result
        return [(float(p[0]), float(p[1])) for p in points], sides
    except (ArithmeticError, TypeError, ValueError, AttributeError):
        return None


def _geometri_ayni(a, b):
    """Compare boundaries, not just centers; supports rotated rectangle corners."""
    if len(a) != len(b):
        return False
    scale = max(max(math.dist(a[0], p) for p in a), max(math.dist(b[0], p) for p in b), 1.0)
    tol = scale * 1e-9
    return all(any(math.dist(p, q) <= tol for q in b) for p in a) and all(
        any(math.dist(q, p) <= tol for p in a) for q in b
    )


def _bilgi_uret(entity, layer, insert_context=None):
    typ = entity.dxftype()
    insert_context = insert_context or {}
    source = getattr(entity, "source_of_copy", None) or entity
    source_handle = insert_context.get("kaynak_handle") or source.dxf.get("handle", "") or ""
    handle = source_handle
    chain = tuple(insert_context.get("insert_zinciri", ()))
    parent_handle = insert_context.get("kaynak_insert_handle", "") or (chain[-1] if chain else "")
    placement_id = insert_context.get("yerlesim_kimligi", "")
    source_relation = {
        "cocuk_handle": source_handle,
        "ebeveyn_insert_handle": parent_handle,
        "insert_zinciri": chain,
        "yerlesim_kimligi": placement_id,
    }
    geometry = _wcs_polyline_geometry(entity) if typ == "LWPOLYLINE" else (
        _hatch_geometry(entity) if typ == "HATCH" else None
    )
    if geometry:
        points, (short, long) = geometry
        min_x, max_x = min(p[0] for p in points), max(p[0] for p in points)
        min_y, max_y = min(p[1] for p in points), max(p[1] for p in points)
        center = (sum(p[0] for p in points) / 4, sum(p[1] for p in points) / 4)
        ratio = long / short
        classification = perde_orani_sinifla(short, long)
        if classification == "PERDE_ADAYI":
            reason = "Dünya düzleminde doğrulanmış dikdörtgen sınır ve en/boy oranı en az 6; yalnız geometrik aday"
        elif classification == "SINIRDA_BELIRSIZ":
            reason = f"Oran 6.0 ±{PERDE_ORAN_BELIRSIZLIK_BANDI:g} manuel geometrik inceleme bandında; otomatik perde adayı olarak kesinleştirilmedi"
        else:
            reason = "Doğrulanmış sınırın oranı geometrik perde adaylığı için 6'nın altında"
        if max_x - min_x >= max_y - min_y:
            y = (min_y + max_y) / 2
            axis = ((min_x, y), (max_x, y))
        else:
            x = (min_x + max_x) / 2
            axis = ((x, min_y), (x, max_y))
        return PerdeBilgi(
            merkez=center, uzunluk=long, kalinlik=short, oran=ratio,
            eksen=axis, tur=typ, handle=handle, katman=layer,
            kaynak_handle=source_handle, insert_zinciri=chain,
            geometri_dogrulandi=True, geometri_noktalari=tuple(points),
            kutu=(min_x, min_y, max_x, max_y), alan=short * long,
            sinif=classification or "BELIRSIZ", sinif_gerekcesi=reason,
            kaynak_insert_handle=parent_handle, yerlesim_kimligi=placement_id,
            yerlesim_satir=insert_context.get("yerlesim_satir"),
            yerlesim_sutun=insert_context.get("yerlesim_sutun"),
            kaynak_iliskileri=(source_relation,),
        )

    # Preserve the legacy count/axis behavior for selected-layer modelspace
    # polylines and LINEs, but don't promote an unverified outline to a wall.
    if typ == "LWPOLYLINE":
        try:
            raw = list(entity.get_points("xy"))
            pts = [(float(p[0]), float(p[1])) for p in raw]
            if len(pts) < 3 or not all(math.isfinite(v) for p in pts for v in p):
                return None
            m = merkez(pts)
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            w, h = max(xs)-min(xs), max(ys)-min(ys)
            if w <= 0 or h <= 0:
                return None
            axis = ((min(xs), (min(ys)+max(ys))/2), (max(xs), (min(ys)+max(ys))/2)) if w >= h else (((min(xs)+max(xs))/2, min(ys)), ((min(xs)+max(xs))/2, max(ys)))
            return PerdeBilgi(m, max(w,h), min(w,h), max(w,h)/min(w,h), axis,
                              typ, handle, layer, source_handle,
                              chain,
                              False, tuple(pts), (min(xs),min(ys),max(xs),max(ys)), None,
                              "BELIRSIZ", "Sınır doğrulanmış dikdörtgen değil",
                              parent_handle, placement_id,
                              insert_context.get("yerlesim_satir"),
                              insert_context.get("yerlesim_sutun"), (source_relation,))
        except (ArithmeticError, TypeError, ValueError, AttributeError):
            return None
    if typ == "LINE":
        try:
            start, end = entity.dxf.start, entity.dxf.end
            p, q = (float(start.x), float(start.y)), (float(end.x), float(end.y))
            if not all(math.isfinite(v) for v in (*p, *q)):
                return None
            length = math.dist(p, q)
            if length <= 0:
                return None
            return PerdeBilgi(((p[0]+q[0])/2,(p[1]+q[1])/2), length, 0.0, 0.0,
                              (p,q), typ, handle, layer, source_handle,
                              chain, False,
                              (p,q), None, None, "BELIRSIZ",
                              "Tek çizgi perde sınır kalınlığını doğrulamıyor",
                              parent_handle, placement_id,
                              insert_context.get("yerlesim_satir"),
                              insert_context.get("yerlesim_sutun"), (source_relation,))
        except (ArithmeticError, TypeError, ValueError, AttributeError):
            return None
    return None


def perdeleri_isle(doc, msp, katmanlar, ayar, duzelt=True, ortak_katmanlar=None) -> PerdeAnalizSonucu:
    sonuc = PerdeAnalizSonucu()
    if not katmanlar and not ortak_katmanlar:
        return sonuc

    selected = {str(layer).upper() for layer in katmanlar}
    region_sources = getattr(doc, "_bolge_kaynak_insert", {})
    geometries: list[tuple[PerdeBilgi, object]] = []

    def block_relevant(name, inherited_layer, visited=frozenset()):
        if name in visited:
            return False
        try:
            block = doc.blocks.get(name)
        except Exception:
            return False
        visited = visited | {name}
        for source in block:
            layer = inherited_layer if source.dxf.get("layer", "0").upper() == "0" else source.dxf.layer
            if source.dxftype() in ("LINE", "LWPOLYLINE", "HATCH") and layer.upper() in selected:
                return True
            if source.dxftype() == "INSERT":
                if layer.upper() in selected or block_relevant(source.dxf.name, layer, visited):
                    return True
        return False

    def add_candidate(entity, layer, insert_context=None):
        insert_context = dict(insert_context or {})
        source = getattr(entity, "source_of_copy", None) or entity
        source_handle = source.dxf.get("handle", "") or ""
        insert_context.setdefault("kaynak_handle", getattr(doc, "_bolge_kaynak_handle", {}).get(source_handle) or source_handle)
        item = _bilgi_uret(entity, layer, insert_context)
        if item is None:
            return
        # Exact boundary duplication is one physical observation. Center-only
        # matches are intentionally retained as distinct candidates.
        if item.geometri_noktalari:
            for old, old_entity in geometries:
                if old.geometri_noktalari and _geometri_ayni(item.geometri_noktalari, old.geometri_noktalari):
                    known = {(x.get("cocuk_handle"), x.get("ebeveyn_insert_handle"), x.get("yerlesim_kimligi")) for x in old.kaynak_iliskileri}
                    extra = tuple(x for x in item.kaynak_iliskileri if (x.get("cocuk_handle"), x.get("ebeveyn_insert_handle"), x.get("yerlesim_kimligi")) not in known)
                    if extra:
                        old.kaynak_iliskileri = old.kaynak_iliskileri + extra
                    return
        geometries.append((item, entity))

    for entity in msp:
        if entity.dxftype() in ("LINE", "LWPOLYLINE", "HATCH") and entity.dxf.layer.upper() in selected:
            if entity.dxftype() == "LINE" and isaretli_mi(entity, etiket=ISARET_PERDE_EKSEN):
                continue
            if entity.dxftype() == "HATCH" and _hatch_geometry(entity) is None:
                sonuc.bulgular.append(Bulgu("PERDE_HATCH_GECERSIZ", "UYARI", "HATCH tek, kapalı, düzlemsel dikdörtgen sınır olarak doğrulanamadı", handle=entity.dxf.handle))
            else:
                add_candidate(entity, entity.dxf.layer, region_sources.get(entity.dxf.handle))

    for insert in msp.query("INSERT"):
        if not block_relevant(insert.dxf.name, insert.dxf.layer):
            continue
        if not math.isfinite(insert.dxf.get("xscale", 1.0)) or not math.isfinite(insert.dxf.get("yscale", 1.0)) or abs(insert.dxf.get("xscale", 1.0)) < 1e-6 or abs(insert.dxf.get("yscale", 1.0)) < 1e-6:
            sonuc.bulgular.append(Bulgu("PERDE_INSERT_GECERSIZ", "UYARI", "Sıfır veya geçersiz ölçekli INSERT perde geometrisine dönüştürülmedi", handle=insert.dxf.handle))
            continue
        from ezdxf.xclip import XClip
        if XClip(insert).has_clipping_path:
            sonuc.bulgular.append(Bulgu("PERDE_INSERT_XCLIP_DESTEKLENMIYOR", "UYARI", "XCLIP içeren INSERT perde analizi dışında bırakıldı", handle=insert.dxf.handle))
            continue
        region_context = region_sources.get(insert.dxf.handle)
        placements = _insert_placements(insert)
        for ref, row, col in placements:
            if region_context:
                insert_context = dict(region_context)
            else:
                insert_context = {
                    "kaynak_insert_handle": insert.dxf.handle,
                    "insert_zinciri": (insert.dxf.handle,),
                }
                if row is not None:
                    insert_context.update(
                        yerlesim_kimligi=f"r{row}:c{col}",
                        yerlesim_satir=row,
                        yerlesim_sutun=col,
                    )
            nested = []
            def skipped(child, reason):
                nested.append((child, reason))
            try:
                children = list(ref.virtual_entities(skipped_entity_callback=skipped))
            except Exception as exc:
                sonuc.bulgular.append(Bulgu("PERDE_INSERT_DONUSUMU_BASARISIZ", "UYARI", f"INSERT çocukları güvenle dönüştürülemedi: {exc}", handle=insert.dxf.handle))
                continue
            for child, _reason in nested:
                child_layer = insert.dxf.layer if child.dxf.get("layer", "0").upper() == "0" else child.dxf.layer
                if child_layer.upper() in selected:
                    source = getattr(child, "source_of_copy", None) or child
                    sonuc.bulgular.append(Bulgu("PERDE_INSERT_COCUGU_DESTEKLENMIYOR", "UYARI", f"INSERT içindeki {child.dxftype()} nesnesi güvenle dönüştürülemedi", handle=source.dxf.get("handle") or insert.dxf.handle, detay={"insert_handle": insert.dxf.handle}))
            for child in children:
                if child.dxftype() == "INSERT":
                    nested_layer = insert.dxf.layer if child.dxf.get("layer", "0").upper() == "0" else child.dxf.layer
                    if nested_layer.upper() in selected or block_relevant(child.dxf.name, nested_layer):
                        source = getattr(child, "source_of_copy", None) or child
                        sonuc.bulgular.append(Bulgu("PERDE_IC_ICE_INSERT_DESTEKLENMIYOR", "UYARI", "İç içe INSERT geometrisi perde analizine katılmadı", handle=source.dxf.get("handle") or insert.dxf.handle, detay={"insert_handle": insert.dxf.handle}))
                    continue
                child_layer = child.dxf.layer
                if child_layer == "0":
                    child_layer = insert.dxf.layer
                if child_layer.upper() not in selected:
                    continue
                if child.dxftype() == "HATCH" and _hatch_geometry(child) is None:
                    source = getattr(child, "source_of_copy", None) or child
                    sonuc.bulgular.append(Bulgu("PERDE_HATCH_GECERSIZ", "UYARI", "INSERT içindeki HATCH tek, kapalı, düzlemsel dikdörtgen sınır olarak doğrulanamadı", handle=source.dxf.get("handle") or insert.dxf.handle, detay={"insert_handle": insert.dxf.handle}))
                    continue
                if child.dxftype() not in ("LINE", "LWPOLYLINE", "HATCH"):
                    source = getattr(child, "source_of_copy", None) or child
                    sonuc.bulgular.append(Bulgu("PERDE_INSERT_COCUGU_DESTEKLENMIYOR", "UYARI", f"Seçili perde katmanındaki {child.dxftype()} nesnesi motor tarafından desteklenmiyor", handle=source.dxf.get("handle") or insert.dxf.handle, detay={"insert_handle": insert.dxf.handle}))
                    continue
                add_candidate(child, child_layer, insert_context)

    for item, _entity in geometries:
        sonuc.perdeler.append(item)
        if item.tur == "LWPOLYLINE":
            sonuc.eksenler.append(item.eksen)
        elif item.tur == "LINE":
            sonuc.eksenler.append(item.eksen)
        elif item.geometri_dogrulandi:
            sonuc.eksenler.append(item.eksen)

        scale = getattr(ayar, "olcek_modeli", None)
        physical = scale.uzunluk_hamdan_fiziksele if scale is not None else (lambda value: value)
        if item.geometri_dogrulandi and item.kalinlik < ayar.perde_min_kalinlik - 1e-6:
            sonuc.bulgular.append(Bulgu("PERDE_KALINLIK_YETERSIZ", "UYARI", f"Perde adayı kalınlığı ({physical(item.kalinlik):.1f} {ayar.birim}) minimum {physical(ayar.perde_min_kalinlik):.1f} {ayar.birim} sınırının altında", konum=item.merkez, handle=item.handle))
        if item.geometri_dogrulandi and item.oran < ayar.perde_min_oran - 1e-6:
            sonuc.bulgular.append(Bulgu("PERDE_ORAN_YETERSIZ", "UYARI", f"Perde adayı en/boy oranı (uzun/kalınlık={item.oran:.2f} < {ayar.perde_min_oran:.1f}) sınırının altında; eleman türü ek kanıtla belirlenmeli", konum=item.merkez, handle=item.handle))
        if not item.geometri_dogrulandi:
            sonuc.bulgular.append(Bulgu("PERDE_GEOMETRI_BELIRSIZ", "UYARI", item.sinif_gerekcesi or "Perde geometrisi kesin doğrulanamadı", konum=item.merkez, handle=item.handle))

    poly_axes = [item.eksen for item, _entity in geometries if item.tur == "LWPOLYLINE"]
    if duzelt and poly_axes:
        uretilenleri_temizle(msp, etiket=ISARET_PERDE_EKSEN)
        appid_tanimla(doc)
        if PERDE_EKSEN_KATMAN not in doc.layers:
            doc.layers.add(PERDE_EKSEN_KATMAN, color=4)
        for p, q in poly_axes:
            line = msp.add_line(p, q, dxfattribs={"layer": PERDE_EKSEN_KATMAN})
            isaretle(line, ISARET_PERDE_EKSEN)

    _ortak_katman_adaylarini_ekle(doc, msp, ortak_katmanlar, sonuc, katmanlar)

    return sonuc


def _insert_placements(insert):
    """Yield ezdxf placements with stable one-based MINSERT row/column ids."""
    if insert.mcount <= 1:
        yield insert, None, None
        return
    refs = iter(insert.multi_insert())
    seen = set()
    for row in range(insert.dxf.row_count):
        for col in range(insert.dxf.column_count):
            offset = (col * insert.dxf.column_spacing, row * insert.dxf.row_spacing)
            if offset in seen:  # ezdxf suppresses placements at duplicate offsets.
                continue
            seen.add(offset)
            try:
                ref = next(refs)
            except StopIteration:
                return
            yield ref, row + 1, col + 1
