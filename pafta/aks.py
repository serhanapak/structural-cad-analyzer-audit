from bisect import bisect_left, bisect_right
import math
import re
from collections import defaultdict
from ezdxf import bbox as ezdxf_bbox
from ezdxf.math import Matrix44
from dataclasses import dataclass, field
from ezdxf.enums import TextEntityAlignment

from pafta.hata import Bulgu
from pafta.isaret import appid_tanimla, isaretle, isaretli_mi, uretilenleri_temizle, ISARET_AKS
from ortak import (
    grupla,
    harf,
    AKS_KATMAN,
    BALON_YC,
    BALON_OFS,
    AKS_UZAMA,
    YAZI_H,
)


@dataclass
class AksAnalizSonucu:
    xs: list[float] = field(default_factory=list)
    ys: list[float] = field(default_factory=list)
    aciklik_x: list[float] = field(default_factory=list)
    aciklik_y: list[float] = field(default_factory=list)
    bos_kesisim: int = 0
    dusey_aks_sayisi: int = 0
    yatay_aks_sayisi: int = 0
    bulgular: list[Bulgu] = field(default_factory=list)
    kaynak: str = "tahmin"
    kaynak_akslar: list[dict] = field(default_factory=list)
    kaynak_aks_adaylari: list[dict] = field(default_factory=list)
    tahmini_akslar: list[dict] = field(default_factory=list)


def _en_yakin_indis(sirali_dizi, val, tol):
    if not sirali_dizi:
        return None
    idx = bisect_left(sirali_dizi, val)
    adaylar = []
    if idx < len(sirali_dizi):
        adaylar.append(idx)
    if idx > 0:
        adaylar.append(idx - 1)
    en_iyi = None
    en_fark = tol
    for i in adaylar:
        fark = abs(sirali_dizi[i] - val)
        if fark <= en_fark:
            en_fark = fark
            en_iyi = i
    return en_iyi


def _tahmini_aks_kayitlari(yon, koordinatlar, merkezler, kolonlar, tol, etiketler,
                           kiris_adaylari=(), boyut_nesneleri=(), kaynak_aks_adaylari=()):
    """Build auditable column-center references without promoting them to source axes."""
    pairs = sorted((float(point[0] if yon == "D" else point[1]), index, point)
                   for index, point in enumerate(merkezler))
    groups = []
    # Bound accumulated floating-point error from rotated polygon centers in
    # ULPs, not with the user/unit-scaled CAD axis spacing tolerance.
    coordinate_numeric_epsilon = 256 * math.ulp(
        max(1.0, max((abs(item[0]) for item in pairs), default=1.0))
    )
    numeric_evidence_epsilon = max(1e-6, coordinate_numeric_epsilon)
    for value, index, point in pairs:
        # Estimated center coordinates are not source-axis entities. Never
        # collapse distinct coordinate values by proximity; keep exact repeats
        # together and leave near-parallel references separate for review.
        if not groups or value - groups[-1][0][0] > coordinate_numeric_epsilon:
            groups.append([])
        groups[-1].append((value, index, point))

    result = []
    for axis_index, group in enumerate(groups):
        coordinate = float(koordinatlar[axis_index]) if axis_index < len(koordinatlar) else (
            sum(item[0] for item in group) / len(group)
        )
        members = []
        for _, center_index, point in group:
            column = kolonlar[center_index] if center_index < len(kolonlar) else None
            source_handle = str(getattr(column, "kaynak_handle", "") or "") if column else ""
            analysis_handle = str(getattr(column, "handle", "") or "") if column else ""
            insert_handle = str(getattr(column, "kaynak_insert_handle", "") or "") if column else ""
            members.append({
                "kaynak_handle": source_handle,
                "analiz_handle": analysis_handle,
                "kaynak_insert_handle": insert_handle,
                "insert_zinciri": list(getattr(column, "insert_zinciri", ()) or ()) if column else [],
                "yerlesim_kimligi": str(getattr(column, "yerlesim_kimligi", "") or "") if column else "",
                "merkez_wcs_ham": [float(point[0]), float(point[1])],
                "katman": str(getattr(column, "katman", "") or "") if column else "",
            })
        member_handles = [m["kaynak_handle"] for m in members if m["kaynak_handle"]]
        perpendicular = [m["merkez_wcs_ham"][1 if yon == "D" else 0] for m in members]
        along_span = max(perpendicular) - min(perpendicular) if perpendicular else 0.0
        offsets = [abs(m["merkez_wcs_ham"][0 if yon == "D" else 1] - coordinate) for m in members]
        beam_facts = _aks_kiris_eksen_kanitlari(yon, coordinate, kiris_adaylari)
        dimension_facts = _aks_olcu_kanitlari(yon, coordinate, boyut_nesneleri)
        source_axis_facts = _aks_kaynak_geometri_kanitlari(yon, coordinate, kaynak_aks_adaylari)
        extra_evidence = any(
            fact.get("koordinat_farki_ham", float("inf")) <= numeric_evidence_epsilon
            for fact in beam_facts + dimension_facts
        )
        low_evidence = len(members) <= 1 and not extra_evidence
        result.append({
            "yon": yon,
            "koordinat": coordinate,
            "etiket_tahmini": etiketler[axis_index] if axis_index < len(etiketler) else "",
            "kaynak": "kolon_merkezi",
            "durum": "BELIRSIZ",
            "kanit_sinifi": "DUSUK_KANITLI_REFERANS" if low_evidence else (
                "KOLON_HIZALANMASI_ADAYI" if len(members) > 1 else "BELIRSIZ_EK_GEOMETRI_TANISI"
            ),
            "kaynak_handlelar": sorted(set(member_handles)),
            "destekleyen_kolon_sayisi": len(members),
            "destekleyen_kolonlar": members,
            "geometrik_hizalanma": {
                "koordinat_araligi_ham": [min(m["merkez_wcs_ham"][0 if yon == "D" else 1] for m in members),
                                            max(m["merkez_wcs_ham"][0 if yon == "D" else 1] for m in members)] if members else [],
                "maksimum_koordinat_sapmasi_ham": max(offsets, default=None),
                "eksen_boyu_destek_araligi_ham": along_span,
                "eski_genel_aks_yaklasiklik_esigi_ham": float(tol),
                "eski_esik_bu_tahmini_koordinat_gruplamasinda_kullanildi": False,
                "koordinat_gruplama_yontemi": "Yalnız kayan-nokta sayısal gürültüsü seviyesindeki koordinatlar gruplandı; CAD yakınlık eşiği kullanılmadı.",
                "koordinat_gruplama_sayisal_epsiloni_ham": coordinate_numeric_epsilon,
                "geometri_karsilastirma_sayisal_epsiloni_ham": numeric_evidence_epsilon,
                "yorum": "Kolon merkezlerinin koordinat grubu; kaynak yapı aksı doğrulaması değildir.",
            },
            "kiris_ekseni_kanitlari": _en_yakin_aks_kanitlari(beam_facts, "koordinat_farki_ham", numeric_evidence_epsilon),
            "kiris_ekseni_tanisal_kayit_adedi": len(beam_facts),
            "olculendirme_kanitlari": _en_yakin_aks_kanitlari(dimension_facts, "koordinat_farki_ham", numeric_evidence_epsilon),
            "olculendirme_tanisal_kayit_adedi": len(dimension_facts),
            "kaynak_aks_geometrisi_kanitlari": _en_yakin_aks_kanitlari(source_axis_facts, "en_yakin_koordinat_farki_ham", numeric_evidence_epsilon),
            "kaynak_aks_tanisal_kayit_adedi": len(source_axis_facts),
            # Only repeated column support is sufficient for the default full
            # span estimate overlay. All singleton references remain opt-in,
            # even when diagnostic geometry happens to be nearby.
            "varsayilan_tam_boy_gorunur": len(members) > 1,
            "belirsizlik_gerekcesi": "Tek kolon merkezi ve ek geometrik/kaynak kanıtı yok; düşük kanıtlı referanstır." if low_evidence else
                "Kolon hizalanması ve ek geometrik kayıtlar aday konumunu destekler; yapı aksı olarak bağımsız doğrulanmadı.",
        })
    return result


def _en_yakin_aks_kanitlari(facts, distance_key, epsilon):
    """Keep every numerical coincidence and the five nearest non-coincident facts."""
    exact = [fact for fact in facts if fact.get(distance_key, float("inf")) <= epsilon]
    remaining = [fact for fact in facts if fact.get(distance_key, float("inf")) > epsilon]
    return exact + remaining[:5]


def _kiris_eksen_degerleri(candidate):
    geometry = candidate.get("geometri", {}) if isinstance(candidate, dict) else {}
    if isinstance(geometry, (list, tuple)) and len(geometry) == 2:
        try:
            if all(isinstance(point, (list, tuple)) and len(point) >= 2
                   and all(isinstance(value, (int, float)) for value in point[:2])
                   for point in geometry):
                axis = (float(geometry[0][0]), float(geometry[0][1])), (
                    float(geometry[1][0]), float(geometry[1][1])
                )
                return axis if all(math.isfinite(value) for point in axis for value in point) else None
            first = [(float(p[0]), float(p[1])) for p in geometry[0]]
            second = [(float(p[0]), float(p[1])) for p in geometry[1]]
            if len(first) != 2 or len(second) != 2:
                return None
            direct = math.dist(first[0], second[0]) + math.dist(first[1], second[1])
            crossed = math.dist(first[0], second[1]) + math.dist(first[1], second[0])
            if crossed < direct:
                second.reverse()
            return ((first[0][0] + second[0][0]) / 2, (first[0][1] + second[0][1]) / 2), (
                (first[1][0] + second[1][0]) / 2, (first[1][1] + second[1][1]) / 2
            )
        except (TypeError, ValueError, IndexError):
            return None
    if not isinstance(geometry, dict):
        return None
    axis = geometry.get("eksen") or geometry.get("axis")
    if axis is None:
        start = geometry.get("eksen_baslangic_wcs") or geometry.get("baslangic")
        end = geometry.get("eksen_bitis_wcs") or geometry.get("bitis")
        axis = (start, end) if start is not None and end is not None else None
    if isinstance(axis, (list, tuple)) and len(axis) == 2:
        try:
            p, q = axis
            if not all(math.isfinite(float(value)) for point in (p, q) for value in point[:2]):
                return None
            return (float(p[0]), float(p[1])), (float(q[0]), float(q[1]))
        except (TypeError, ValueError, IndexError):
            return None
    return None


def _aks_kiris_eksen_kanitlari(yon, coordinate, candidates):
    facts = []
    for candidate in candidates or ():
        if not isinstance(candidate, dict):
            continue
        axis = _kiris_eksen_degerleri(candidate)
        if not axis:
            continue
        p, q = axis
        parallel = abs(p[0] - q[0]) <= abs(p[1] - q[1]) if yon == "D" else abs(p[1] - q[1]) <= abs(p[0] - q[0])
        if not parallel:
            continue
        beam_coordinate = (p[0] + q[0]) / 2 if yon == "D" else (p[1] + q[1]) / 2
        facts.append({
            "kaynak_handlelar": list(candidate.get("kaynak_handlelar", candidate.get("kaynak_handle", [])) or []),
            "aday_id": candidate.get("aday_id") or "/".join(map(str, candidate.get("kaynak_handle", []) or [])),
            "eksen_koordinati_ham": beam_coordinate,
            "koordinat_farki_ham": abs(beam_coordinate - coordinate),
            "durum": "TANISAL_KIRIS_GEOMETRISI",
        })
    return sorted(facts, key=lambda fact: fact["koordinat_farki_ham"])[:5]


def _aks_olcu_kanitlari(yon, coordinate, dimensions):
    facts = []
    for entity in dimensions or ():
        try:
            points = [entity.dxf.get(name) for name in ("defpoint", "defpoint2", "defpoint3")]
            points = [point for point in points if point is not None
                      and math.isfinite(float(point.x)) and math.isfinite(float(point.y))]
            offsets = [abs(float(point.x if yon == "D" else point.y) - coordinate)
                       for point in points if point is not None
                       and math.isfinite(float(point.x if yon == "D" else point.y))]
            if not offsets:
                continue
            facts.append({
                "kaynak_handle": str(entity.dxf.get("handle", "") or ""),
                "katman": str(entity.dxf.get("layer", "") or ""),
                "entity_turu": "DIMENSION",
                "koordinat_farki_ham": min(offsets),
                "defpointlar_wcs_varsayimi": [[float(point.x), float(point.y)] for point in points],
                "durum": "TANISAL_OLCU_GEOMETRISI",
            })
        except (AttributeError, TypeError, ValueError):
            continue
    return sorted(facts, key=lambda fact: fact["koordinat_farki_ham"])[:5]


def _aks_kaynak_geometri_kanitlari(yon, coordinate, candidates):
    facts = []
    for candidate in candidates or ():
        if not isinstance(candidate, dict):
            continue
        geometry = candidate.get("geometri")
        points = geometry if isinstance(geometry, (list, tuple)) else candidate.get("noktalar")
        try:
            if not points or len(points) < 2:
                continue
            offsets = [abs(float(point[0 if yon == "D" else 1]) - coordinate)
                       for point in points
                       if math.isfinite(float(point[0 if yon == "D" else 1]))]
            if not offsets:
                continue
            facts.append({
                "kaynak_handle": str(candidate.get("kaynak_handle", "") or ""),
                "entity_turu": candidate.get("tur", ""),
                "en_yakin_koordinat_farki_ham": min(offsets),
                "durum": "SINIFLANDIRILMAMIS_KAYNAK_GEOMETRISI",
            })
        except (TypeError, ValueError, IndexError):
            continue
    return sorted(facts, key=lambda fact: fact["en_yakin_koordinat_farki_ham"])[:5]


def kaynak_akslari_oku(doc, msp, katmanlar, ayar, bolge=None):
    """Kaynak LINE akslarını ve yalnızca balonla doğrulanan etiketleri oku."""
    selected = {name.upper() for name in katmanlar}
    segments = []
    geometry_candidates = []
    balloons = []
    texts = []
    findings = []
    reported_nested = set()

    def warning(code, message, handle=None, **detail):
        findings.append(Bulgu(code, "UYARI", message, handle=handle, detay=detail))

    def region_intersects(entity, matrix):
        if bolge is None:
            return True
        try:
            bounds = ezdxf_bbox.extents([entity], fast=True)
            if not bounds.has_data:
                return None
            lo, hi = bounds.extmin, bounds.extmax
            corners = [
                matrix.transform((x, y, z))
                for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)
            ]
            coords = [(p.x, p.y) for p in corners]
            if not all(math.isfinite(v) for point in coords for v in point):
                return None
            bx0, by0 = min(p[0] for p in coords), min(p[1] for p in coords)
            bx1, by1 = max(p[0] for p in coords), max(p[1] for p in coords)
            xmin, ymin, xmax, ymax = bolge
            return not (bx1 < xmin or bx0 > xmax or by1 < ymin or by0 > ymax)
        except Exception:
            return None

    def block_has_selected_geometry(name, inherited_layer, visited=None):
        """Inspect layer ancestry only; nested geometry itself stays unsupported."""
        visited = set() if visited is None else visited
        key = (name, (inherited_layer or "").upper())
        if key in visited:
            return False
        visited.add(key)
        try:
            block = doc.blocks.get(name)
        except Exception:
            return False
        if block is None:
            return False
        for child in block:
            child_layer = inherited_layer if child.dxf.layer.upper() == "0" and inherited_layer else child.dxf.layer
            if child.dxftype() in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE", "HATCH") and child_layer.upper() in selected:
                return True
            if child.dxftype() == "INSERT" and block_has_selected_geometry(child.dxf.name, child_layer, visited):
                return True
        return False

    def balloon_symbol_line_handles(block, insert_layer):
        """Recognize axis-bubble tick strokes by circular/radial topology.

        A layer/block name is only supporting context: at least two concentric
        circles and three short radial strokes attached to the outer ring are
        required. Returned child handles are annotation strokes, not grid axes.
        """
        if block is None:
            return set()
        tokens = set(re.split(r"[^A-Z0-9]+", f"{block.name} {insert_layer}".upper()))
        axis_context = bool(tokens & {"EJE", "EJES", "AKS", "AXIS", "AXES", "GRID", "GRIDS"})
        symbol_context = bool(tokens & {"SIMBOLO", "SIMBOLOS", "SYMBOL", "SYMBOLS", "BALON", "BUBBLE", "TEXT", "TEXTO"})
        if not (axis_context and symbol_context):
            return set()
        circles = []
        lines = []
        for child in block:
            if child.dxftype() == "CIRCLE":
                center = child.dxf.center
                radius = float(child.dxf.radius)
                if math.isfinite(radius) and radius > 0 and all(math.isfinite(v) for v in center):
                    circles.append(((center.x, center.y), radius))
            elif child.dxftype() == "LINE":
                a, b = child.dxf.start, child.dxf.end
                if all(math.isfinite(v) for p in (a, b) for v in (p.x, p.y)):
                    lines.append((child.dxf.handle, (a.x, a.y), (b.x, b.y)))
        if len(circles) < 2:
            return set()
        # The symbol center/radius come from the largest concentric circle pair.
        outer = max(circles, key=lambda item: item[1])
        center, radius = outer
        concentric = [item for item in circles
                      if math.dist(item[0], center) <= max(radius * 1e-8, 1e-10)]
        if len(concentric) < 2:
            return set()
        radial = []
        for handle, a, b in lines:
            ra, rb = math.dist(a, center), math.dist(b, center)
            lo, hi = sorted((ra, rb))
            # Strokes start at the ring and extend a short relative distance;
            # this is topology/scale-relative, not a fixed coordinate cutoff.
            if (abs(lo - radius) <= max(radius * 1e-6, 1e-10)
                    and hi > radius and hi - radius <= radius * 0.5):
                radial.append((handle, math.atan2((b[1]-a[1]), (b[0]-a[0]))))
        if len(radial) < 3:
            return set()
        directions = []
        for _, angle in radial:
            if all(abs(math.atan2(math.sin(angle - known), math.cos(angle - known)))
                   > math.radians(3) for known in directions):
                directions.append(angle)
        return {handle for handle, _ in radial} if len(directions) >= 3 else set()

    def collect(layout, matrix, inherited, context, insert_chain=(), placement_id="",
                symbol_line_handles=None):
        symbol_line_handles = symbol_line_handles or set()
        for e in layout:
            typ = e.dxftype()
            layer = inherited if e.dxf.layer.upper() == "0" and inherited else e.dxf.layer
            if typ == "INSERT":
                in_region = region_intersects(e, matrix)
                if in_region is False:
                    continue
                if in_region is None:
                    warning(
                        "AKS_BOLGE_KAPSAMI_BELIRSIZ",
                        "İç içe INSERT'in analiz bölgesiyle ilişkisi hesaplanamadı; geometri dışlandı.",
                        e.dxf.handle,
                        insert_zinciri=list(insert_chain) + [e.dxf.handle],
                        yerlesim_kimligi=placement_id,
                    )
                    continue
                contains_axis_layer = block_has_selected_geometry(e.dxf.name, layer)
                if (context[0] != "MODELSPACE" and (layer.upper() in selected or contains_axis_layer)
                        and e.dxf.handle not in reported_nested):
                    reported_nested.add(e.dxf.handle)
                    warning(
                        "AKS_NESTED_INSERT_DESTEKLENMIYOR",
                        "İç içe INSERT içindeki aks geometrisi çözümlenmedi.",
                        e.dxf.handle,
                        kaynak_katman=layer,
                        insert_zinciri=list(insert_chain) + [e.dxf.handle],
                        blok=e.dxf.name,
                    )
                continue
            if typ not in ("LINE", "CIRCLE", "TEXT", "MTEXT"):
                if layer.upper() in selected and typ in ("LWPOLYLINE", "POLYLINE", "ARC", "SPLINE", "HATCH"):
                    in_region = region_intersects(e, matrix)
                    if in_region is False:
                        continue
                    if in_region is None:
                        warning(
                            "AKS_BOLGE_KAPSAMI_BELIRSIZ",
                            "Desteklenmeyen aks katmanı geometrisinin analiz bölgesiyle ilişkisi hesaplanamadı.",
                            e.dxf.get("handle"),
                            kaynak_tur=typ,
                            kaynak_katman=layer.upper(),
                            insert_zinciri=list(insert_chain),
                            yerlesim_kimligi=placement_id,
                        )
                        continue
                    geometry_candidates.append({
                        "durum": "AKS_GEOMETRISI_TURU_DESTEKLENMIYOR",
                        "kaynak_handle": e.dxf.get("handle"),
                        "kaynak_tur": typ,
                        "kaynak_katman": layer.upper(),
                        "kaynak_insert_handle": insert_chain[-1] if insert_chain else "",
                        "insert_zinciri": list(insert_chain),
                        "yerlesim_kimligi": placement_id,
                    })
                    warning(
                        "AKS_GEOMETRISI_TURU_DESTEKLENMIYOR",
                        "Seçili aks katmanındaki çizgi dışı geometri aks olarak yorumlanmadı.",
                        e.dxf.get("handle"), kaynak_tur=typ, kaynak_katman=layer.upper(),
                        insert_zinciri=list(insert_chain), yerlesim_kimligi=placement_id,
                    )
                continue
            if isaretli_mi(e, etiket=ISARET_AKS):
                continue
            if typ == "LINE":
                if e.dxf.get("handle") in symbol_line_handles:
                    geometry_candidates.append({
                        "durum": "AKS_BALON_ISARET_CIZGISI",
                        "kaynak_handle": e.dxf.get("handle"),
                        "kaynak_tur": typ,
                        "kaynak_katman": layer.upper(),
                        "kaynak_insert_handle": insert_chain[-1] if insert_chain else "",
                        "insert_zinciri": list(insert_chain),
                        "yerlesim_kimligi": placement_id,
                    })
                    continue
                if layer.upper() not in selected:
                    continue
                a, b = matrix.transform(e.dxf.start), matrix.transform(e.dxf.end)
                if not all(math.isfinite(c) for p in (a, b) for c in p):
                    warning("AKS_KOORDINAT_GECERSIZ", "Seçili aks LINE koordinatları sonlu değil; geometri dışlandı.", e.dxf.handle, kaynak_katman=layer.upper(), insert_zinciri=list(insert_chain), yerlesim_kimligi=placement_id)
                    continue
                if bolge is not None:
                    xmin, ymin, xmax, ymax = bolge
                    if (max(a.x, b.x) < xmin or min(a.x, b.x) > xmax
                            or max(a.y, b.y) < ymin or min(a.y, b.y) > ymax):
                        continue
                dx, dy = b.x - a.x, b.y - a.y
                if abs(dx) <= max(abs(dy) * 1e-9, 1e-9) and abs(dy) > 1e-9:
                    segments.append(("D", (a.x+b.x)/2, min(a.y,b.y), max(a.y,b.y),
                                     context, layer.upper(), e.dxf.handle, insert_chain, placement_id))
                elif abs(dy) <= max(abs(dx) * 1e-9, 1e-9) and abs(dx) > 1e-9:
                    segments.append(("Y", (a.y+b.y)/2, min(a.x,b.x), max(a.x,b.x),
                                     context, layer.upper(), e.dxf.handle, insert_chain, placement_id))
                elif math.hypot(dx, dy) > 1e-9:
                    record = {
                        "durum": "EGLI_LINE_DESTEKLENMIYOR",
                        "kaynak_handle": e.dxf.handle,
                        "kaynak_katman": layer.upper(),
                        "baslangic_wcs": [a.x, a.y, a.z],
                        "bitis_wcs": [b.x, b.y, b.z],
                        "uzunluk_xy_ham": math.hypot(dx, dy),
                        "aci_derece": math.degrees(math.atan2(dy, dx)) % 180,
                        "kaynak_insert_handle": insert_chain[-1] if insert_chain else "",
                        "insert_zinciri": list(insert_chain),
                        "yerlesim_kimligi": placement_id,
                    }
                    geometry_candidates.append(record)
                    warning(
                        "AKS_EGIK_GEOMETRI_DESTEKLENMIYOR",
                        "Seçili katmandaki eğik LINE aks olarak sınıflandırılmadı.",
                        e.dxf.handle,
                        baslangic_wcs=record["baslangic_wcs"],
                        bitis_wcs=record["bitis_wcs"],
                        kaynak_insert_handle=record["kaynak_insert_handle"],
                        yerlesim_kimligi=placement_id,
                    )
                else:
                    warning(
                        "AKS_LINE_DEJENER",
                        "Sıfıra yakın uzunluktaki aks katmanı LINE nesnesi dışlandı.",
                        e.dxf.handle,
                        kaynak_katman=layer.upper(),
                        insert_zinciri=list(insert_chain),
                        yerlesim_kimligi=placement_id,
                    )
            elif typ == "CIRCLE":
                center = matrix.transform(e.ocs().to_wcs(e.dxf.center))
                pts = [matrix.transform(p) for p in e.vertices((0, 90, 180, 270))]
                lengths = [math.dist((p.x,p.y,p.z),(center.x,center.y,center.z)) for p in pts]
                if all(math.isfinite(v) for v in (center.x,center.y,center.z,*lengths)) and min(lengths) > 0 and max(lengths)-min(lengths) <= max(lengths)*1e-8 and max(abs(p.z-center.z) for p in pts) <= max(lengths)*1e-8:
                    balloons.append((center.x, center.y, sum(lengths)/4, context,
                                     layer.upper(), e.dxf.handle, insert_chain, placement_id,
                                     bool(symbol_line_handles)))
            else:
                if typ == "TEXT":
                    value = e.dxf.text.strip()
                    _, pt, _ = e.get_placement()
                    pt = e.ocs().to_wcs(pt)
                else:
                    value = e.plain_text().strip()
                    pt = e.ocs().to_wcs(e.dxf.insert)
                if not re.fullmatch(r"[A-Za-z0-9ÇĞİÖŞÜçğıöşü]{1,4}", value):
                    continue
                p = matrix.transform(pt)
                if all(math.isfinite(v) for v in (p.x,p.y,p.z)):
                    texts.append((p.x,p.y,value,context,layer.upper(),e.dxf.handle,
                                  insert_chain,placement_id))

    collect(msp, Matrix44(), None, ("MODELSPACE",))
    for ins in msp.query("INSERT"):
        insert_layer = ins.dxf.layer
        block = doc.blocks.get(ins.dxf.name)
        symbol_line_handles = balloon_symbol_line_handles(block, insert_layer)
        relevant = (insert_layer.upper() in selected
                    or block_has_selected_geometry(ins.dxf.name, insert_layer)
                    or bool(symbol_line_handles))
        if not relevant:
            continue
        in_region = region_intersects(ins, Matrix44())
        if in_region is False:
            continue
        if in_region is None:
            warning(
                "AKS_BOLGE_KAPSAMI_BELIRSIZ",
                "INSERT'in analiz bölgesiyle ilişkisi hesaplanamadı; iç geometri dışlandı.",
                ins.dxf.handle,
                insert_zinciri=[ins.dxf.handle],
            )
            continue
        if block is None:
            warning("AKS_INSERT_BLOK_BULUNAMADI", "Aks içerebilecek INSERT bloğu bulunamadı.", ins.dxf.handle, blok=ins.dxf.name)
            continue
        scales = (ins.dxf.get("xscale", 1), ins.dxf.get("yscale", 1), ins.dxf.get("zscale", 1))
        if not all(math.isfinite(v) and abs(v) >= 1e-6 for v in scales):
            warning(
                "AKS_INSERT_DONUSUMU_GECERSIZ",
                "Aks içerebilecek INSERT geçersiz veya sıfıra yakın ölçek nedeniyle okunmadı.",
                ins.dxf.handle,
                insert_zinciri=[ins.dxf.handle],
                olcekler=list(scales),
            )
            continue
        try:
            from ezdxf.xclip import XClip
            if XClip(ins).has_clipping_path:
                warning(
                    "AKS_XCLIP_DESTEKLENMIYOR",
                    "XCLIP sınırı çözümlenemediği için INSERT içindeki aks geometrisi okunmadı.",
                    ins.dxf.handle,
                    insert_zinciri=[ins.dxf.handle],
                    blok=ins.dxf.name,
                )
                continue
        except (AttributeError, ValueError):
            warning(
                "AKS_XCLIP_DURUMU_BELIRSIZ",
                "INSERT kırpma durumu güvenilir biçimde belirlenemedi; iç geometri okunmadı.",
                ins.dxf.handle,
                insert_zinciri=[ins.dxf.handle],
                blok=ins.dxf.name,
            )
            continue
        refs = ins.multi_insert() if ins.mcount > 1 else (ins,)
        if symbol_line_handles:
            findings.append(Bulgu(
                "AKS_BALON_GEOMETRISI_AYRISTIRILDI", "BILGI",
                "Aks balonu bloğundaki halka/radyal çizgiler anotasyon geometrisi olarak ayrıldı; aks çizgisi sayılmadı.",
                handle=ins.dxf.handle,
                detay={"blok": ins.dxf.name, "katman": insert_layer,
                       "balon_cocuk_handlelari": sorted(symbol_line_handles)},
            ))
        for placement_index, ref in enumerate(refs):
            placement_id = f"{ins.dxf.handle}:{placement_index}"
            context = ("INSERT", ins.dxf.handle, placement_index)
            collect(block, ref.matrix44(), ins.dxf.layer, context,
                    (ins.dxf.handle,), placement_id, symbol_line_handles)
    if not segments and not geometry_candidates and not findings:
        return None

    # The existing 0.005 continuity tolerance is expressed in the selected
    # analysis-unit coordinate scale. It is not a physical measurement
    # tolerance and is never used to merge overlapping parallel traces.
    coor_tol = ayar.tol_uc * 5e-3

    def coordinate_index(items, coordinate):
        ordered = sorted(items, key=coordinate)
        return [coordinate(item) for item in ordered], ordered

    text_indexes = {}
    for context in {text[3] for text in texts}:
        text_indexes[context] = coordinate_index(
            (text for text in texts if text[3] == context), lambda text: text[0]
        )

    def texts_near(context, x, radius):
        index = text_indexes.get(context)
        if index is None:
            return ()
        xs, ordered = index
        left = bisect_left(xs, x - radius)
        right = bisect_right(xs, x + radius, left)
        return ordered[left:right]

    balloons_by_context = {}
    balloon_max_search_radius = {}
    balloon_max_radius = {}
    for context in {balloon[3] for balloon in balloons}:
        context_balloons = [balloon for balloon in balloons if balloon[3] == context]
        balloons_by_context[context] = coordinate_index(context_balloons, lambda balloon: balloon[0])
        balloon_max_search_radius[context] = max(
            (item[2] + max(coor_tol, item[2] * 0.1) for item in context_balloons), default=0.0
        )
        balloon_max_radius[context] = max((item[2] for item in context_balloons), default=0.0)
    symbol_balloons = coordinate_index(
        (balloon for balloon in balloons if balloon[8]), lambda balloon: balloon[0]
    )
    symbol_max_search_radius = max(
        (item[2] + max(coor_tol, item[2] * 0.1) for item in balloons if item[8]), default=0.0
    )
    symbol_max_radius = max((item[2] for item in balloons if item[8]), default=0.0)
    balloon_order = {id(balloon): index for index, balloon in enumerate(balloons)}
    balloon_text_cache = {}

    def balloon_has_text(balloon):
        cached = balloon_text_cache.get(id(balloon))
        if cached is not None:
            return cached
        bx, by, radius, context, _, _, _, _, is_symbol = balloon
        matches = []
        candidate_contexts = (context, ("MODELSPACE",)) if is_symbol and context != ("MODELSPACE",) else (context,)
        for text_context in candidate_contexts:
            for text in texts_near(text_context, bx, radius):
                x, y, value, _, _, handle, chain, placement = text
                if math.hypot(x-bx, y-by) <= radius:
                    matches.append((value, handle, chain, placement))
        balloon_text_cache[id(balloon)] = tuple(matches)
        return balloon_text_cache[id(balloon)]

    def endpoint_balloon(endpoint, axis_context):
        matches = []
        candidates = []
        exact_index = balloons_by_context.get(axis_context)
        if exact_index is not None:
            candidates.append(exact_index)
        if axis_context == ("MODELSPACE",):
            candidates.append(symbol_balloons)
        for xs, ordered in candidates:
            if not ordered:
                continue
            max_radius = (symbol_max_search_radius if ordered is symbol_balloons[1]
                          else balloon_max_search_radius.get(axis_context, 0.0))
            left = bisect_left(xs, endpoint[0] - max_radius)
            right = bisect_right(xs, endpoint[0] + max_radius, left)
            for balloon in ordered[left:right]:
                bx, by, radius, context, layer, handle, chain, placement, is_symbol = balloon
                context_ok = context == axis_context or (is_symbol and axis_context == ("MODELSPACE",))
                if not context_ok:
                    continue
                if not balloon_has_text(balloon):
                    continue
                distance = math.dist(endpoint, (bx, by))
                if abs(distance - radius) <= max(coor_tol, radius * 0.1):
                    matches.append(balloon)
        matches.sort(key=lambda balloon: balloon_order[id(balloon)])
        return matches

    segment_indexes = {}
    for index, segment in enumerate(segments):
        orient, coord, lo, hi, context, layer, *_ = segment
        key = (context, layer, orient)
        segment_indexes.setdefault(key, []).append((coord, lo, hi, index))
    for key, entries in segment_indexes.items():
        entries.sort(key=lambda entry: (entry[0], entry[1], entry[2], entry[3]))
        segment_indexes[key] = ([entry[0] for entry in entries], entries)

    def segment_has_crossing_peer(segment_index):
        orient, coord, lo, hi, context, layer, handle, _, _ = segments[segment_index]
        same_key = (context, layer, orient)
        same_index = segment_indexes.get(same_key)
        if same_index is not None:
            coordinates, entries = same_index
            start = bisect_left(coordinates, coord - coor_tol)
            stop = bisect_right(coordinates, coord + coor_tol, start)
            for _, other_lo, other_hi, other_index in entries[start:stop]:
                if other_index != segment_index and (
                    abs(hi-other_lo) <= coor_tol or abs(other_hi-lo) <= coor_tol
                ):
                    return True
        perpendicular_key = (context, layer, "Y" if orient == "D" else "D")
        perpendicular_index = segment_indexes.get(perpendicular_key)
        if perpendicular_index is not None:
            coordinates, entries = perpendicular_index
            start = bisect_left(coordinates, lo - coor_tol)
            stop = bisect_right(coordinates, hi + coor_tol, start)
            for other_coord, other_lo, other_hi, _ in entries[start:stop]:
                if other_lo-coor_tol <= coord <= other_hi+coor_tol:
                    return True
        return False

    # A lone line from one labelled balloon with no continuation/intersection
    # is retained as an uncertain annotation fragment, not counted as a full
    # source axis. This conservative test is topological, not length-only.
    axis_fragments = []
    retained_segments = []
    for index, segment in enumerate(segments):
        orient, coord, lo, hi, context, layer, handle, chain, placement = segment
        endpoints = ((coord, lo), (coord, hi)) if orient == "D" else ((lo, coord), (hi, coord))
        attached = [endpoint_balloon(point, context) for point in endpoints]
        attached_count = sum(bool(x) for x in attached)
        if attached_count == 1 and not segment_has_crossing_peer(index):
            balloon = (attached[0] or attached[1])[0]
            labels = balloon_has_text(balloon)
            geometry_candidates.append({
                "durum": "AKS_BALON_BAGLANTILI_PARCA_BELIRSIZ",
                "kaynak_handle": handle, "kaynak_tur": "LINE",
                "kaynak_katman": layer, "baslangic_wcs": list(endpoints[0]),
                "bitis_wcs": list(endpoints[1]),
                "balon_handle": balloon[5], "balon_insert_zinciri": list(balloon[6]),
                "etiket_aday_handlelari": sorted({x[1] for x in labels}),
                "kaynak_insert_handle": chain[-1] if chain else "",
                "insert_zinciri": list(chain), "yerlesim_kimligi": placement,
                "gerekce": "Tek etiketli balona bağlı; aynı kaynak bağlamında başka aks çizgisiyle devam/kesişim kanıtı yok.",
            })
            findings.append(Bulgu(
                "AKS_BALON_PARCA_BELIRSIZ", "UYARI",
                "Tek etiketli balonla sınırlı çizgi parçası tam kaynak aks sayılmadı; belirsiz geometri adayı olarak korundu.",
                handle=handle,
                detay={"balon_handle": balloon[5], "balon_insert_zinciri": list(balloon[6]),
                       "etiket_handlelari": sorted({x[1] for x in labels}),
                       "kaynak_katman": layer, "yerlesim_kimligi": placement},
            ))
        else:
            retained_segments.append(segment)
    segments = retained_segments
    groups = []
    groups_by_context = {}
    for segment in sorted(segments, key=lambda s: (s[0], s[1], s[2], s[3], s[5], s[6])):
        orient, coord, lo, hi, context, layer, handle, insert_chain, placement_id = segment
        group_key = (orient, context, layer)
        indexed_groups = groups_by_context.get(group_key)
        candidate_groups = []
        if indexed_groups is not None:
            group_coordinates, context_groups = indexed_groups
            left = bisect_left(group_coordinates, coord - coor_tol)
            right = bisect_right(group_coordinates, coord + coor_tol, left)
            candidate_groups = context_groups[left:right]
        def same_axis_trace(group):
            coordinate_delta = abs(group['koordinat'] - coord)
            # Close parallel lines whose longitudinal ranges overlap are
            # separate candidates. Slight coordinate drift is joined only
            # where source segments meet end-to-end.
            if coordinate_delta <= max(abs(coord), abs(group['koordinat']), 1.0) * 1e-12:
                return True
            return any(
                min(abs(lo - part_hi), abs(hi - part_lo)) <= coor_tol
                and (hi <= part_lo + coor_tol or lo >= part_hi - coor_tol)
                for part_lo, part_hi, _ in group['parts']
            )

        group = next((g for g in candidate_groups if same_axis_trace(g)), None)
        if group is None:
            group = {'yon': orient, 'koordinat': coord, 'katman': layer,
                     'context': context, 'insert_zinciri': insert_chain,
                     'yerlesim_kimligi': placement_id, 'parts': []}
            groups.append(group)
            if indexed_groups is None:
                groups_by_context[group_key] = ([coord], [group])
            else:
                indexed_groups[0].append(coord)
                indexed_groups[1].append(group)
        group['parts'].append((lo,hi,handle))
    axes = []
    for group in groups:
        parts = sorted(group['parts'], key=lambda p: (p[0], p[1], p[2]))
        # Bazı paftalarda aynı bloktaki aks çizgileri yazı/çizim boşluklarında
        # parçalıdır; mevcut aralık sezgisini yalnız aynı kaynak bağlamında tut.
        gap_limit = max(max(hi-lo for lo,hi,_ in parts) * 0.5, coor_tol * 2)
        components = []
        for lo,hi,handle in parts:
            if components and lo <= components[-1][1] + gap_limit:
                components[-1][1] = max(hi, components[-1][1])
                components[-1][2].append(handle)
            else:
                components.append([lo,hi,[handle]])
        for lo,hi,handles in components:
            axes.append({'yon': group['yon'], 'koordinat': group['koordinat'],
                         'baslangic':lo, 'bitis':hi, 'etiket':None,
                         'katman':group['katman'], 'kaynak_handlelar':sorted(set(handles)),
                         'kaynak_insert_handle':group['insert_zinciri'][-1] if group['insert_zinciri'] else '',
                         'insert_zinciri':list(group['insert_zinciri']),
                         'yerlesim_kimligi':group['yerlesim_kimligi'],
                         '_kaynak_baglam':group['context']})

    if bolge is not None:
        xmin, ymin, xmax, ymax = bolge
        axes = [a for a in axes if
                (a['yon'] == 'D' and xmin <= a['koordinat'] <= xmax
                 and a['bitis'] >= ymin and a['baslangic'] <= ymax)
                or (a['yon'] == 'Y' and ymin <= a['koordinat'] <= ymax
                    and a['bitis'] >= xmin and a['baslangic'] <= xmax)]

    def balon_aks_mi(axis, balloon):
        bx, by, r = balloon[:3]
        perpendicular = abs((bx if axis['yon'] == 'D' else by) - axis['koordinat'])
        along = by if axis['yon'] == 'D' else bx
        endpoint_dist = min(abs(along-axis['baslangic']), abs(along-axis['bitis']))
        return (perpendicular <= max(coor_tol, r * 0.1)
                and endpoint_dist <= max(r * 3, (axis['bitis']-axis['baslangic']) * 0.2))

    def annotation_layers(axis):
        # AXIS2 çizgilerinin balon ve yazı kanıtları sırasıyla AXIS3/AXIS4'tür.
        layer = axis['katman']
        if layer == 'AXIS2':
            return 'AXIS3', 'AXIS4'
        return None, None

    text_axis_matches = defaultdict(set)
    axis_label_data = []
    axes_by_context = defaultdict(list)
    for axis_index, axis in enumerate(axes):
        axes_by_context[axis['_kaynak_baglam']].append((axis_index, axis))
    for axis_index, axis in enumerate(axes):
        labels = set()
        conflict = False
        label_handles = set()
        balloon_handles = set()
        expected_balloon_layer, expected_text_layer = annotation_layers(axis)
        balloon_relations = []
        label_relations = []
        context = axis['_kaynak_baglam']
        eligible_balloons = list(balloons_by_context[context][1]) if context in balloons_by_context else []
        if context == ("MODELSPACE",):
            eligible_balloons.extend(balloon for balloon in symbol_balloons[1]
                                     if balloon[3] != ("MODELSPACE",))
        eligible_balloons.sort(key=lambda balloon: balloon_order[id(balloon)])
        axis_start, axis_end = axis['baslangic'], axis['bitis']
        axis_span = axis_end - axis_start
        max_balloon_radius = max(
            balloon_max_radius.get(context, 0.0),
            symbol_max_radius if context == ("MODELSPACE",) else 0.0,
        )
        along_margin = max(max_balloon_radius * 3, axis_span * 0.2)
        along_index = coordinate_index(
            eligible_balloons, lambda balloon: balloon[1] if axis['yon'] == 'D' else balloon[0]
        )
        along_left = bisect_left(along_index[0], axis_start - along_margin)
        along_right = bisect_right(along_index[0], axis_end + along_margin, along_left)
        for balloon in along_index[1][along_left:along_right]:
            bx, by, r, context, layer, balloon_handle, chain, placement_id, is_symbol = balloon
            context_ok = context == axis['_kaynak_baglam'] or (
                is_symbol and axis['_kaynak_baglam'] == ("MODELSPACE",)
            )
            if not context_ok:
                continue
            if expected_balloon_layer and layer != expected_balloon_layer:
                continue
            if not balon_aks_mi(axis, balloon):
                continue
            balloon_handles.add(balloon_handle)
            # TEXT yerleştirme noktası görsel merkez değil hizalama çapasıdır;
            # aynı kaynak yerleşimi ve AXIS4 katmanı içinde eşleştir.
            candidate_contexts = ((context, ("MODELSPACE",))
                                  if is_symbol and context != ("MODELSPACE",) else (context,))
            candidates = []
            for text_context in candidate_contexts:
                for text in texts_near(text_context, bx, r):
                    x, y, value, _, text_layer, handle, text_chain, text_placement = text
                    if ((not expected_text_layer or text_layer == expected_text_layer)
                            and math.hypot(x-bx, y-by) <= r):
                        candidates.append((value, handle, text_chain, text_placement))
            for _, text_handle, text_chain, text_placement in candidates:
                text_axis_matches[text_handle].add(axis_index)
                label_relations.append((text_handle, text_chain, text_placement))
            if candidates:
                balloon_relations.append((balloon_handle, chain, placement_id, layer))
            if len(candidates) > 1:
                conflict = True
            elif candidates:
                related_axes = [a for _, a in axes_by_context.get(context, ())]
                if is_symbol and context != ("MODELSPACE",):
                    related_axes.extend(a for _, a in axes_by_context.get(("MODELSPACE",), ()))
                if sum(balon_aks_mi(candidate_axis, balloon) for candidate_axis in related_axes) != 1:
                    conflict = True
            labels.update(value for value,_,_,_ in candidates)
            label_handles.update(handle for _,handle,_,_ in candidates)
        axis_label_data.append((labels, conflict, label_handles, balloon_handles,
                                sorted(set(balloon_relations)), sorted(set(label_relations))))

    for axis_index, axis in enumerate(axes):
        labels, conflict, label_handles, balloon_handles, balloon_relations, label_relations = axis_label_data[axis_index]
        reused_handles = sorted(handle for handle in label_handles
                                if len(text_axis_matches[handle]) > 1)
        if reused_handles:
            conflict = True
            findings.append(Bulgu(
                "AKS_ETIKET_ESLESMESI_BELIRSIZ", "UYARI",
                "Aynı kaynak yazısı birden fazla aks için olası olduğundan etiket atanmadı.",
                handle=reused_handles[0],
                detay={"text_handlelari": reused_handles,
                       "aks_indisleri": sorted({i for handle in reused_handles
                                                for i in text_axis_matches[handle]})},
            ))
        axis['etiket_aday_handlelar'] = sorted(label_handles)
        axis['balon_kaynak_iliskileri'] = [
            {"kaynak_handle": h, "insert_zinciri": list(chain), "yerlesim_kimligi": placement,
             "kaynak_katman": layer}
            for h, chain, placement, layer in balloon_relations
        ]
        axis['etiket_kaynak_iliskileri'] = [
            {"kaynak_handle": h, "insert_zinciri": list(chain), "yerlesim_kimligi": placement}
            for h, chain, placement in label_relations
        ]
        if len(labels) == 1 and not conflict:
            axis['etiket'] = next(iter(labels))
            axis['etiket_kaynak_handlelar'] = sorted(label_handles)
            axis['balon_kaynak_handlelar'] = sorted(balloon_handles)
        else:
            axis['etiket_kaynak_handlelar'] = []
            axis['balon_kaynak_handlelar'] = sorted(balloon_handles)
    for axis in axes:
        axis.pop('_kaynak_baglam', None)
    sonuc = AksAnalizSonucu(kaynak="kaynak", kaynak_akslar=axes,
                            kaynak_aks_adaylari=geometry_candidates,
                            bulgular=findings)
    sonuc.xs = sorted(a['koordinat'] for a in axes if a['yon']=="D")
    sonuc.ys = sorted(a['koordinat'] for a in axes if a['yon']=="Y")
    sonuc.dusey_aks_sayisi, sonuc.yatay_aks_sayisi = len(sonuc.xs), len(sonuc.ys)
    sonuc.aciklik_x = [round(b-a,1) for a,b in zip(sonuc.xs,sonuc.xs[1:])]
    sonuc.aciklik_y = [round(b-a,1) for a,b in zip(sonuc.ys,sonuc.ys[1:])]
    for a in axes:
        if a['etiket'] is None:
            sonuc.bulgular.append(Bulgu(
                "AKS_ETIKETI_BELIRSIZ", "UYARI",
                "Kaynak aks etiketi güvenilir biçimde eşleştirilemedi.",
                konum=(a['koordinat'], a['baslangic']) if a['yon']=="D" else (a['baslangic'], a['koordinat']),
                detay={"kaynak_handlelar": a["kaynak_handlelar"],
                       "insert_zinciri": a["insert_zinciri"],
                       "yerlesim_kimligi": a["yerlesim_kimligi"],
                       "etiket_aday_handlelar": a.get("etiket_aday_handlelar", [])},
            ))
    return sonuc


def akslari_isle(
    doc,
    msp,
    merkezler,
    ayar,
    duzelt=True,
    aks_katman=AKS_KATMAN,
    kolonlar=None,
    kiris_adaylari=(),
    boyut_nesneleri=(),
    kaynak_aks_adaylari=(),
) -> AksAnalizSonucu:
    sonuc = AksAnalizSonucu()
    if not merkezler:
        sonuc.bulgular.append(
            Bulgu("AKS_KOLON_YOK", "HATA", "Aks üretimi için kolon merkezi bulunamadı")
        )
        return sonuc

    tol_aks = ayar.tol_aks
    carpan = ayar.tol_uc
    balon_yc = BALON_YC * carpan
    balon_ofs = BALON_OFS * carpan
    aks_uzama = AKS_UZAMA * carpan
    yazi_h = YAZI_H * carpan

    if duzelt:
        uretilenleri_temizle(msp, etiket=ISARET_AKS)
        appid_tanimla(doc)

    # Source axes continue to use their own reader and merge policy. These
    # estimates use source-column centers only and preserve close coordinates.
    kolonlar = list(kolonlar or [])
    xs_groups = _tahmini_aks_kayitlari("D", [], merkezler, kolonlar, tol_aks, [])
    ys_groups = _tahmini_aks_kayitlari("Y", [], merkezler, kolonlar, tol_aks, [])
    xs = [float(group["koordinat"]) for group in xs_groups]
    ys = [float(group["koordinat"]) for group in ys_groups]

    sonuc.xs = xs
    sonuc.ys = ys
    sonuc.dusey_aks_sayisi = len(xs)
    sonuc.yatay_aks_sayisi = len(ys)
    sonuc.aciklik_x = [round(float(xs[i + 1] - xs[i]), 1) for i in range(len(xs) - 1)]
    sonuc.aciklik_y = [round(float(ys[i + 1] - ys[i]), 1) for i in range(len(ys) - 1)]
    sonuc.tahmini_akslar = _tahmini_aks_kayitlari(
        "D", xs, merkezler, kolonlar, tol_aks, [str(i + 1) for i in range(len(xs))],
        kiris_adaylari, boyut_nesneleri, kaynak_aks_adaylari,
    ) + _tahmini_aks_kayitlari(
        "Y", ys, merkezler, kolonlar, tol_aks, [harf(i) for i in range(len(ys))],
        kiris_adaylari, boyut_nesneleri, kaynak_aks_adaylari,
    )

    if duzelt:
        if aks_katman not in doc.layers:
            doc.layers.add(aks_katman, color=3)
        oz = {"layer": aks_katman}

        visible_xs = [(i, x) for i, x in enumerate(xs)
                      if sonuc.tahmini_akslar[i].get("varsayilan_tam_boy_gorunur")]
        y_offset = len(xs)
        visible_ys = [(j, y) for j, y in enumerate(ys)
                      if sonuc.tahmini_akslar[y_offset + j].get("varsayilan_tam_boy_gorunur")]
        for i, x in visible_xs:
            by = ys[0] - balon_ofs
            line = msp.add_line((x, by + balon_yc), (x, ys[-1] + aks_uzama), dxfattribs=oz)
            circle = msp.add_circle((x, by), balon_yc, dxfattribs=oz)
            text = msp.add_text(str(i + 1), height=yazi_h, dxfattribs=oz)
            text.set_placement((x, by), align=TextEntityAlignment.MIDDLE_CENTER)

            isaretle(line, ISARET_AKS)
            isaretle(circle, ISARET_AKS)
            isaretle(text, ISARET_AKS)

        for j, y in visible_ys:
            bx = xs[0] - balon_ofs
            line = msp.add_line((bx + balon_yc, y), (xs[-1] + aks_uzama, y), dxfattribs=oz)
            circle = msp.add_circle((bx, y), balon_yc, dxfattribs=oz)
            text = msp.add_text(harf(j), height=yazi_h, dxfattribs=oz)
            text.set_placement((bx, y), align=TextEntityAlignment.MIDDLE_CENTER)

            isaretle(line, ISARET_AKS)
            isaretle(circle, ISARET_AKS)
            isaretle(text, ISARET_AKS)

    # O(N log N): dolu aks kesişimlerini ikili aramayla bul
    dolu_kesisimler = set()
    for mx, my in merkezler:
        ix = _en_yakin_indis(xs, mx, tol_aks)
        if ix is not None:
            iy = _en_yakin_indis(ys, my, tol_aks)
            if iy is not None:
                dolu_kesisimler.add((ix, iy))

    bos = max(0, len(xs) * len(ys) - len(dolu_kesisimler))
    sonuc.bos_kesisim = bos

    if bos > 0:
        sonuc.bulgular.append(
            Bulgu(
                "AKS_BOS_KESISIM",
                "BILGI",
                f"{bos} adet kolonsuz aks kesişimi tespit edildi",
            )
        )

    return sonuc
