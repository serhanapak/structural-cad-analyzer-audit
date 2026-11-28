import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from ezdxf import bbox as ezdxf_bbox
from ezdxf.addons import text2path
from ezdxf.fonts import fonts as ezdxf_fonts
from pafta.hata import Bulgu
from pafta.isaret import appid_tanimla, isaretle, uretilenleri_temizle, ISARET_KIRIS_EKSEN
from pafta.geometri import ortogonal_poligon_ozellikleri
from ortak import (
    katmandakiler,
    kose_listesi,
    eksen_uzat,
    EKSEN_KATMAN,
)


@dataclass
class KirisAnalizSonucu:
    cizgiler: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    eksenler: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    tek_cizgiler: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    nihai_kirisler: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    eslesen_cizgi_sayisi: int = 0
    yakalanan_uc_sayisi: int = 0
    cakisik_silinen_sayisi: int = 0
    sifir_boy_silinen_sayisi: int = 0
    kolon_disi_uc_sayisi: int = 0
    egik_kiris_sayisi: int = 0
    bulgular: list[Bulgu] = field(default_factory=list)
    guvenilir_adaylar: list[dict] = field(default_factory=list)
    belirsiz_adaylar: list[dict] = field(default_factory=list)
    aks_sembolleri: list[dict] = field(default_factory=list)


def _parcalari_ve_ciftleri_bul(cizgiler, handles, ayar, merkezler, analysis_handles=None):
    """Yalnız kısa uç boşluğu olan eş doğrultulu parçaları ve tekil çiftleri bul."""
    analysis_handles = analysis_handles if analysis_handles is not None else handles
    groups = [(p, q, [i]) for i, (p, q) in enumerate(cizgiler)]
    tol = max(ayar.tol_uc, 1e-9)
    def geometry(p, q):
        length = math.dist(p, q)
        u = ((q[0]-p[0])/length, (q[1]-p[1])/length)
        return u, length
    def relation(a, b):
        p,q,_=a; r,s,_=b; u, la=geometry(p,q); v,lb=geometry(r,s)
        if abs(u[0]*v[1]-u[1]*v[0]) > math.sin(math.radians(0.25)):
            return None
        n=(-u[1],u[0]); perp=lambda t:(t[0]-p[0])*n[0]+(t[1]-p[1])*n[1]
        d1,d2=perp(r),perp(s)
        if abs(d1-d2)>tol:
            return None
        t1=(r[0]-p[0])*u[0]+(r[1]-p[1])*u[1]
        t2=(s[0]-p[0])*u[0]+(s[1]-p[1])*u[1]
        lo,hi=sorted((t1,t2))
        return u,la,lb,(d1+d2)/2,lo,hi
    changed=True
    while changed:
        changed=False
        for i in range(len(groups)):
            for j in range(i+1,len(groups)):
                rel=relation(groups[i],groups[j])
                if rel is None: continue
                u,la,lb,d,lo,hi=rel
                gap=max(lo-la, -hi, 0)
                overlap=min(la,hi)-max(0,lo)
                if abs(d)>tol or gap>tol or overlap>tol: continue
                joint = groups[i][1] if lo >= la-tol else groups[i][0]
                if any(math.dist(joint, c) <= ayar.kiris_en_max/2 + tol for c in merkezler):
                    continue
                p=groups[i][0]; low=min(0,lo); high=max(la,hi)
                groups[i]=((p[0]+low*u[0],p[1]+low*u[1]),(p[0]+high*u[0],p[1]+high*u[1]),groups[i][2]+groups[j][2])
                groups.pop(j); changed=True; break
            if changed: break
    options=[[] for _ in groups]
    pair_edges={}
    for i in range(len(groups)):
        for j in range(i+1,len(groups)):
            rel=relation(groups[i],groups[j])
            if rel is None: continue
            u,la,lb,d,lo,hi=rel; width=abs(d)
            overlap=min(la,hi)-max(0,lo)
            if not ayar.kiris_en_min<=width<=ayar.kiris_en_max: continue
            if max(abs(lo),abs(hi-la))>max(width,tol*2): continue
            ratio=overlap/max(la,lb)
            # The exception handles unequal boundary lengths, not partial
            # overlaps: the shorter boundary must be contained within tolerance.
            if ratio<.8 and overlap<min(la,lb)-tol: continue
            pair_edges[(i,j)]=(rel,ratio)

    # Normal matching keeps the established 80% overlap requirement.
    for (i,j),(rel,ratio) in pair_edges.items():
        if ratio >= .8:
            options[i].append((j,rel));options[j].append((i,rel))

    def endpoint_caps(i,j,rel):
        u,la,_,_,_,_=rel
        p,q,_=groups[i]; r,s,_=groups[j]
        tr=(r[0]-p[0])*u[0]+(r[1]-p[1])*u[1]
        ts=(s[0]-p[0])*u[0]+(s[1]-p[1])*u[1]
        low,high=(r,s) if tr<=ts else (s,r)
        return ((p,low),(q,high))

    def supported_center(cap):
        radius=ayar.kiris_en_max/2+tol
        matches={tuple(c) for c in merkezler
                 if max(math.dist(cap[0],c),math.dist(cap[1],c))<=radius}
        return next(iter(matches)) if len(matches)==1 else None

    def connected_caps(a,b):
        return min(
            max(math.dist(a[0],b[0]),math.dist(a[1],b[1])),
            max(math.dist(a[0],b[1]),math.dist(a[1],b[0])),
        ) <= tol

    # Under-80 pairs are admitted only as a unique, reciprocal orthogonal
    # connection between two endpoint caps independently supported by columns.
    witnesses={key:set() for key in pair_edges}
    for edge,(rel,_) in pair_edges.items():
        i,j=edge; caps=endpoint_caps(i,j,rel); u=rel[0]
        for cap_index,cap in enumerate(caps):
            near_center=supported_center(cap)
            if near_center is None: continue
            far_cap=caps[1-cap_index]
            for other,(other_rel,_) in pair_edges.items():
                if other==edge or set(edge)&set(other): continue
                k,l=other; v=other_rel[0]
                if abs(u[0]*v[0]+u[1]*v[1])>math.sin(math.radians(.25)): continue
                if abs(abs(rel[3])-abs(other_rel[3]))>tol: continue
                other_caps=endpoint_caps(k,l,other_rel)
                for other_cap_index,other_cap in enumerate(other_caps):
                    if not connected_caps(far_cap,other_cap): continue
                    far_center=supported_center(other_caps[1-other_cap_index])
                    if far_center is None or math.dist(near_center,far_center)<=max(abs(rel[3]),abs(other_rel[3])):
                        continue
                    witnesses[edge].add((other,cap_index,other_cap_index,near_center,far_center))

    for edge,(rel,ratio) in pair_edges.items():
        if ratio>=.8 or len(witnesses[edge])!=1: continue
        other,cap_index,other_cap_index,near_center,far_center=next(iter(witnesses[edge]))
        reverse=witnesses.get(other,set())
        reverse_witness=next(iter(reverse)) if len(reverse)==1 else None
        if (reverse_witness is not None and reverse_witness[0]==edge
                and reverse_witness[3]==far_center and reverse_witness[4]==near_center):
            i,j=edge
            options[i].append((j,rel));options[j].append((i,rel))
    paired=set(); axes=[]; sources=[]; analysis_sources=[]
    for i, candidates in enumerate(options):
        if len(candidates)!=1: continue
        j,rel=candidates[0]
        if j in paired or len(options[j])!=1: continue
        u,la,lb,d,lo,hi=rel; p=groups[i][0]; n=(-u[1],u[0]); start=max(0,lo); end=min(la,hi)
        axes.append(((p[0]+u[0]*start+n[0]*d/2,p[1]+u[1]*start+n[1]*d/2),(p[0]+u[0]*end+n[0]*d/2,p[1]+u[1]*end+n[1]*d/2)))
        sources.append([h for k in groups[i][2]+groups[j][2] for h in handles[k]])
        analysis_sources.append([h for k in groups[i][2]+groups[j][2] for h in analysis_handles[k]])
        paired.update((i,j))
    remaining=[g for i,g in enumerate(groups) if i not in paired]
    return axes, sources, remaining, sum(len(groups[i][2]) for i in paired), analysis_sources


def cizgi_acisi(p1, p2):
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    return math.degrees(math.atan2(dy, dx)) % 180


def _kapali_dikdortgen_poliline_ekseni(entity):
    """Resolve a closed, straight rectangular LWPOLYLINE as plan geometry.

    Dimensions and axis are geometric evidence only. OCS vertices are
    transformed to WCS before measurement; unsupported curves and tilted
    planes are rejected instead of approximated by a bounding box.
    """
    try:
        if not entity.closed:
            return None
        vertices = list(entity.get_points("xyb"))
        if len(vertices) < 4 or any(
            not all(math.isfinite(float(value)) for value in vertex[:3])
            or abs(float(vertex[2])) > 1e-12
            for vertex in vertices
        ):
            return None
        elevation = entity.dxf.get("elevation", 0.0)
        elevation = float(elevation.z if hasattr(elevation, "z") else elevation)
        ocs = entity.ocs()
        points3 = [ocs.to_wcs((float(v[0]), float(v[1]), elevation)) for v in vertices]
        if not all(math.isfinite(value) for point in points3 for value in point):
            return None
        extent = max(1.0, *(math.dist(points3[0], point) for point in points3))
        if max(point.z for point in points3) - min(point.z for point in points3) > extent * 1e-10:
            return None
        points = [(float(point.x), float(point.y)) for point in points3]
        shape = ortogonal_poligon_ozellikleri(points, kapali=True)
        if shape is None or shape["sekil"] != "DIKDORTGEN":
            return None
        u_size, v_size = shape["yerel_boyutlar"]
        width, length = min(u_size, v_size), max(u_size, v_size)
        if not all(math.isfinite(value) and value > 0 for value in (width, length)):
            return None
        center = (sum(point[0] for point in points) / len(points),
                  sum(point[1] for point in points) / len(points))
        angle = math.radians(shape["donus_acisi_derece"])
        axis = (math.cos(angle), math.sin(angle))
        half = length / 2.0
        start = (center[0] - axis[0] * half, center[1] - axis[1] * half)
        end = (center[0] + axis[0] * half, center[1] + axis[1] * half)
        return {
            "eksen": (start, end), "merkez": center,
            "genislik_ham": width, "uzunluk_ham": length,
            "donus_acisi_derece": shape["donus_acisi_derece"],
            "geometri_noktalari": tuple(points),
        }
    except (ArithmeticError, TypeError, ValueError, AttributeError, IndexError):
        return None


_KZ_ETIKETI = re.compile(r"(?<![\w])KZ\s*0*(\d{1,3})(?!\d)", re.IGNORECASE)
_KESIT_NOTU = re.compile(r"\(?\s*(\d+(?:[.,]\d+)?)\s*[/xX×]\s*(\d+(?:[.,]\d+)?)\s*\)?")


def _etiket_konumu(entity):
    """Return WCS insertion point for direct modelspace text entities."""
    try:
        if entity.dxftype() == "MTEXT":
            return None  # Attachment and rendered text box are not resolved here.
        point = entity.dxf.insert
        if entity.dxftype() == "TEXT" and (entity.dxf.get("halign", 0) or entity.dxf.get("valign", 0)):
            if not entity.dxf.hasattr("align_point"):
                return None
            point = entity.dxf.align_point
        return tuple(entity.ocs().to_wcs(point))[:2]
    except (AttributeError, TypeError, ValueError):
        return None


def _etiket_acisi(entity):
    try:
        extrusion = entity.dxf.get("extrusion", (0, 0, 1))
        if abs(float(extrusion[0])) > 1e-9 or abs(float(extrusion[1])) > 1e-9 or float(extrusion[2]) < 1 - 1e-9:
            return None
        direction = entity.dxf.get("text_direction") if entity.dxftype() == "MTEXT" else None
        if direction is not None and math.hypot(float(direction[0]), float(direction[1])) > 1e-12:
            angle = math.degrees(math.atan2(float(direction[1]), float(direction[0])))
        else:
            angle = float(entity.dxf.get("rotation", 0.0))
        return angle % 180
    except (AttributeError, TypeError, ValueError, IndexError):
        return None


def _etiket_metni(entity):
    try:
        return entity.plain_text() if entity.dxftype() == "MTEXT" else str(entity.dxf.text)
    except (AttributeError, TypeError):
        return ""


def _etiket_olculeri(text):
    match = _KESIT_NOTU.search(text.replace(",", "."))
    if not match:
        return None
    return tuple(sorted((float(match.group(1)), float(match.group(2)))))


def _kesit_notu_onbasamak(text):
    """Return the written precision of the smaller section dimension.

    This describes only the text representation; it is not a CAD or
    engineering measurement tolerance.
    """
    match = _KESIT_NOTU.search(text)
    if not match:
        return None
    values = [float(value.replace(",", ".")) for value in match.groups()]
    token = match.group(1 if values[0] <= values[1] else 2)
    separator = "," if "," in token else "."
    return len(token.split(separator, 1)[1]) if separator in token else 0


def _kesit_notu_kaniti(label, geometric_width, olcek_modeli=None):
    note = label.get("kesit_notu")
    note_width = note[0] if note else None
    if note_width is None:
        return {
            "durum": "OLCU_NOTU_YOK",
            "gerekce": "Kaynak KZ etiketinde kesit ölçüsü notu bulunmuyor.",
        }

    raw_width = geometric_width
    comparison_width = (
        olcek_modeli.uzunluk_hamdan_fiziksele(raw_width)
        if olcek_modeli is not None else raw_width
    )
    precision = label.get("kesit_notu_onbasamak", 0)
    difference = abs(note_width - comparison_width)
    if note_width == comparison_width:
        status = "SAYISAL_TAM_UYUM"
        reason = "Not değeri ile geometrik genişlik sayısal olarak aynı; bu tek başına fiziksel ölçüyü doğrulamaz."
    else:
        # This interval is derived from the written decimal precision. It is
        # only a display-resolution category, never a measurement tolerance.
        half_display_step = Decimal(5).scaleb(-(precision + 1))
        decimal_difference = abs(Decimal(str(note_width)) - Decimal(str(comparison_width)))
    if note_width != comparison_width and decimal_difference <= half_display_step:
        status = "YAZIM_HASSASIYETINDE_BELIRSIZ"
        reason = (
            "Fark, notun yazım hassasiyetinden türeyen yarım basamak aralığındadır; "
            "farkın yuvarlama, çizim hassasiyeti veya farklı ölçüm tanımından kaynaklandığı belirlenemiyor."
        )
    elif note_width != comparison_width:
        status = "YAZIM_HASSASIYETINDE_UYUSMAZ"
        reason = (
            "Fark, notun yazım hassasiyetinden türeyen yarım basamak aralığını aşıyor; "
            "bu farkın tasarım uyuşmazlığı olup olmadığı ayrıca doğrulanmadı."
        )
    return {
        "durum": status,
        "not_genisligi": note_width,
        "geometrik_genislik": comparison_width,
        "geometrik_genislik_ham": raw_width,
        "geometrik_olcu_birimi": "HAM_CAD_BIRIMI",
        "karsilastirma_birimi": olcek_modeli.birim if olcek_modeli is not None else None,
        "mutlak_fark": difference,
        "not_ondalik_basamak": precision,
        "gosterim_yarim_araligi": float(Decimal(5).scaleb(-(precision + 1))),
        "gerekce": reason,
    }


def _text_aabb_wcs(entity):
    """Keep the legacy WCS AABB as a diagnostic/API compatibility field."""
    if entity.dxftype() != "TEXT":
        return None
    try:
        box = ezdxf_bbox.extents([entity], fast=False)
        if not box.has_data:
            return None
        values = (box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y)
        if not all(math.isfinite(float(value)) for value in values):
            return None
        return [float(value) for value in values]
    except (AttributeError, TypeError, ValueError, ZeroDivisionError):
        return None


def _text_kontrol_zarfi_wcs(entity):
    """Return an approximate WCS glyph-control envelope for direct TEXT.

    ezdxf's text2path applies the TEXT placement matrix (alignment, rotation,
    width factor, oblique, mirroring and OCS-to-WCS conversion). The returned
    control-vertex envelope is a conservative font approximation, not an
    exact glyph outline or an engineering measurement. Unsupported or invalid
    transformations stay unresolved instead of falling back to a WCS AABB.
    """
    if entity.dxftype() != "TEXT":
        return None
    try:
        dxf = entity.dxf
        numeric = (
            float(dxf.get("height")), float(dxf.get("width", 1.0)),
            float(dxf.get("rotation", 0.0)), float(dxf.get("oblique", 0.0)),
        )
        if not all(math.isfinite(value) for value in numeric):
            return None
        height, width, _, oblique = numeric
        if height <= 0 or width <= 0 or abs(oblique) >= 90:
            return None
        extrusion = tuple(float(value) for value in dxf.get("extrusion", (0, 0, 1)))
        if len(extrusion) != 3 or not all(math.isfinite(value) for value in extrusion):
            return None
        # Plan analysis supports only text in a horizontal plane. Inclined
        # OCS text is intentionally left unresolved by this review geometry.
        if abs(extrusion[0]) > 1e-9 or abs(extrusion[1]) > 1e-9 or extrusion[2] <= 0:
            return None
        path = text2path.make_path_from_entity(entity)
        vertices = list(path.control_vertices())
        if not vertices:
            return None
        points = [(float(v.x), float(v.y), float(v.z)) for v in vertices]
        if not all(math.isfinite(value) for point in points for value in point):
            return None
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        font_face = ezdxf_fonts.get_font_face(entity.font_name())
        resolved_font = ezdxf_fonts.font_manager.find_font_name(font_face)
        return {
            "kontrol_noktalari_wcs": points,
            "aabb_wcs": [min(xs), min(ys), max(xs), max(ys)],
            "yontem": "EZDXF_TEXTPATH_KONTROL_ZARFI_YAKLASIK",
            "font_adi": str(font_face.filename),
            "cozumlenen_font_adi": str(resolved_font),
        }
    except (AttributeError, TypeError, ValueError, ZeroDivisionError, ArithmeticError,
            KeyError, IndexError, OSError, AssertionError):
        return None


def _text_kiris_eksen_araliklari(points, p, u, n):
    """Project approximate WCS text control vertices onto beam axes."""
    stations, offsets = [], []
    for x, y, _ in points:
        rx, ry = x - p[0], y - p[1]
        stations.append(rx * u[0] + ry * u[1])
        offsets.append(rx * n[0] + ry * n[1])
    if not stations or not all(math.isfinite(value) for value in stations + offsets):
        return None
    return [min(stations), max(stations)], [min(offsets), max(offsets)]


def _ikinci_asama_etiket_kaniti(candidates, labels, frames, label_edges, region, source_doc, analysis_unit):
    """Add non-authoritative body-overlap suggestions without altering matches."""
    def native(value):
        if isinstance(value, dict):
            return {key: native(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [native(item) for item in value]
        scalar = getattr(value, "item", None)
        if callable(scalar):
            try:
                return native(scalar())
            except (TypeError, ValueError):
                pass
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value

    header_map = {4: "mm", 5: "cm", 6: "m"}
    try:
        raw_units = int(source_doc.header.get("$INSUNITS", 0))
    except (AttributeError, TypeError, ValueError):
        raw_units = None
    header_unit = header_map.get(raw_units)
    unit_context = {
        "secili_analiz_birimi": analysis_unit,
        "baslik_insunits_kodu": raw_units,
        "tanimli_baslik_birimi": header_unit,
        "baslik_birim_celiskisi": (header_unit != analysis_unit) if header_unit else None,
        "koordinat_bazisi": "HAM_DXF_BIRIMI",
        "fiziksel_yorum": "YAPILMADI",
    }
    assigned_labels = {li for li, cis in label_edges.items() if len(cis) == 1}
    proposed_by_label = {}
    proximity_by_label = {}
    proximity_by_candidate = {}
    for ci, candidate in enumerate(candidates):
        tag = candidate.setdefault("kanitlar", {}).setdefault("kaynak_etiket", {})
        if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI":
            tag["ikinci_asama"] = {"durum": "UYGULANMAZ_SEMBOL_CEVRIMI", "oneriler": []}
            continue
        if tag.get("durum") == "KAYNAKTA_ESLESTI":
            tag["ikinci_asama"] = {"durum": "KESIN_ESLESME_KORUNDU", "oneriler": []}
            continue
        frame = frames.get(ci)
        suggestions = []
        if frame is not None and region is not None:
            p, u, n, run_start, run_end, half_width, layer = frame
            beam_angle = math.degrees(math.atan2(u[1], u[0])) % 180
            for li, label in enumerate(labels):
                if li in assigned_labels or label.get("entity_type") != "TEXT":
                    continue
                if label.get("katman") != layer or label.get("aci") is None:
                    continue
                point = label.get("koordinat")
                text_geometry = label.get("text_kontrol_zarfi_wcs")
                if point is None or text_geometry is None:
                    continue
                angle_diff = abs((label["aci"] - beam_angle + 90) % 180 - 90)
                if angle_diff > 1.0:
                    continue
                aabb = text_geometry["aabb_wcs"]
                xmin, ymin, xmax, ymax = aabb
                intervals = _text_kiris_eksen_araliklari(text_geometry["kontrol_noktalari_wcs"], p, u, n)
                if intervals is None:
                    continue
                s_interval, d_interval = intervals
                station_gap = max(run_start - s_interval[1], 0.0, s_interval[0] - run_end)
                strip_gap = max(-half_width - d_interval[1], 0.0, d_interval[0] - half_width)
                corridor_gap = math.hypot(station_gap, strip_gap)
                height = label.get("yukseklik")
                normalized_gap = corridor_gap / height if isinstance(height, (int, float)) and math.isfinite(height) and height > 0 else None
                # Keep the established anchor-in-region rule for the strict
                # matcher; this review pass requires only body/window overlap.
                if not (xmax >= region[0] and xmin <= region[2] and ymax >= region[1] and ymin <= region[3]):
                    continue
                proximity = {
                    "durum": "DENEYSEL_YAKINLIK_DIAGNOSTIGI",
                    "esik_uygulandi": False,
                    "yorum": "Yalnız inceleme metriği; etiket eşleşmesi veya fiziksel kiriş kanıtı değildir.",
                    "etiket_kaynak_handle": label["kaynak_handle"],
                    "etiket": label["etiket"],
                    "kaynak_line_handlelari": list(candidate.get("kaynak_handle", [])),
                    "metin_ankraji_wcs": list(point),
                    "metin_yuksekligi_ham": height,
                    "metin_fontu": label.get("font_adi"),
                    "metin_font_cozumu": text_geometry.get("cozumlenen_font_adi"),
                    "metin_genislik_carpani": label.get("genislik_carpani"),
                    "metin_donus_acisi": label.get("aci"),
                    "metin_oblique_acisi": label.get("oblique"),
                    "metin_yansitma_bayraklari": label.get("text_generation_flag"),
                    "metin_hizalama": label.get("hizalama"),
                    "text_govdesi_aabb_wcs_legacy": label.get("text_aabb_wcs"),
                    "text_govdesi_kontrol_zarfi_aabb_wcs": list(aabb),
                    "koridora_enine_bosluk_ham": strip_gap,
                    "koridora_boyuna_bosluk_ham": station_gap,
                    "koridora_en_kisa_bosluk_ham": corridor_gap,
                    "bosluk_yukseklige_orani": normalized_gap,
                    "yon_farki_derece": angle_diff,
                    "text_govdesi_boyuna_araligi_ham": s_interval,
                    "text_govdesi_dik_araligi_ham": d_interval,
                    "alternatif_aday_kaynak_line_handlelari": [],
                    "birim_bazisi": "HAM_DXF_BIRIMI",
                    "birim_baglam": dict(unit_context),
                }
                proximity = native(proximity)
                suggestions_proximity = proximity_by_label.setdefault(li, [])
                suggestions_proximity.append((ci, proximity))
                proximity_by_candidate.setdefault(ci, []).append(proximity)
                # Proximity measurements are diagnostic only; no distance
                # threshold is used to add a second-stage recommendation.
                if station_gap > 0 or strip_gap > 0:
                    continue
                rx, ry = point[0]-p[0], point[1]-p[1]
                station, signed_offset = rx*u[0] + ry*u[1], rx*n[0] + ry*n[1]
                long_excess = max(run_start-station, 0.0, station-run_end)
                strip_excess = max(abs(signed_offset)-half_width, 0.0)
                item = {
                    "durum": "ONERI_BELIRSIZ",
                    "etiket": label["etiket"], "etiket_kaynak_handle": label["kaynak_handle"],
                    "etiket_metin": label["metin"], "etiket_katman": label["katman"],
                    "kaynak_line_handlelari": list(candidate.get("kaynak_handle", [])),
                    "metin_ankraji_wcs": list(point),
                    "text_govdesi_aabb_wcs": label.get("text_aabb_wcs"),
                    "text_govdesi_kontrol_zarfi_aabb_wcs": list(aabb),
                    "text_bbox_yontemi": text_geometry["yontem"],
                    "metin_yuksekligi_ham": label.get("yukseklik"),
                    "metin_fontu": label.get("font_adi"),
                    "metin_genislik_carpani": label.get("genislik_carpani"),
                    "metin_donus_acisi": label.get("aci"),
                    "metin_oblique_acisi": label.get("oblique"),
                    "metin_yansitma_bayraklari": label.get("text_generation_flag"),
                    "metin_hizalama": label.get("hizalama"),
                    "yon_farki_derece": angle_diff,
                    "kesit_notu": label.get("kesit_notu"),
                    "kesit_notu_eslesme_kararinda_kullanildi": False,
                    "aday_ekseni_baslangic_wcs": [p[0]+u[0]*run_start, p[1]+u[1]*run_start],
                    "aday_ekseni_bitis_wcs": [p[0]+u[0]*run_end, p[1]+u[1]*run_end],
                    "aday_boyuna_araligi_ham": [run_start, run_end],
                    "serit_yari_genisligi_ham": half_width,
                    "text_govdesi_boyuna_araligi_ham": s_interval,
                    "text_govdesi_dik_araligi_ham": d_interval,
                    "text_govdesi_koridora_en_kisa_bosluk_ham": corridor_gap,
                    "text_govdesi_bosluk_yukseklige_orani": normalized_gap,
                    "text_govdesi_seritle_kesisiyor": True,
                    "ankraj_dik_farki_ham": abs(signed_offset),
                    "ankraj_serit_farki_ham": strip_excess,
                    "boyuna_ankraj_farki_ham": long_excess,
                    "text_ankraji_serit_disinda": bool(strip_excess > 0),
                    "text_ankraji_boyuna_sinir_disinda": bool(long_excess > 0),
                    "iliski_dogrulanmadi": True, "fiziksel_kiris_dogrulandi": False,
                    "birim_baglam": dict(unit_context),
                }
                item = native(item)
                suggestions.append(item)
                proposed_by_label.setdefault(li, []).append((ci, item))
        diagnostics = proximity_by_candidate.get(ci, [])
        diagnostics.sort(key=lambda item: (item["koridora_en_kisa_bosluk_ham"], item["etiket_kaynak_handle"]))
        tag["ikinci_asama"] = {
            "durum": "ONERI_BELIRSIZ" if suggestions else "ONERI_YOK",
            "oneriler": suggestions,
            "yakinlik_diagnostigi": diagnostics,
            "yakinlik_yontemi": "EZDXF_TEXT2PATH_WCS_KONTROL_ZARFI; esiksiz deneysel inceleme metriği",
            "kapsam": "Modelspace TEXT; font konturu yaklaşık; INSERT/MTEXT/XCLIP ilişkileri çözümlenmedi.",
        }
    for entries in proposed_by_label.values():
        if len(entries) < 2:
            continue
        alternatives = [list(candidates[ci].get("kaynak_handle", [])) for ci, _ in entries]
        for _, item in entries:
            item["durum"] = "BIRDEN_COK_ADAY_BELIRSIZ"
            item["aday_eslesme_sayisi"] = len(entries)
            item["alternatif_aday_kaynak_line_handlelari"] = alternatives
    for entries in proximity_by_label.values():
        overlapping = [(ci, item) for ci, item in entries
                       if item["koridora_en_kisa_bosluk_ham"] == 0]
        for ci, item in entries:
            item["govde_zarfi_kesisen_aday_sayisi"] = len(overlapping)
            item["alternatif_aday_kaynak_line_handlelari"] = (
                [list(candidates[other_ci].get("kaynak_handle", []))
                 for other_ci, _ in overlapping if other_ci != ci]
                if len(overlapping) > 1 else []
            )
            item["diger_degerlendirilen_adaylar"] = [
                {
                    "kaynak_line_handlelari": list(candidates[other_ci].get("kaynak_handle", [])),
                    "koridora_en_kisa_bosluk_ham": other_item["koridora_en_kisa_bosluk_ham"],
                    "bosluk_yukseklige_orani": other_item["bosluk_yukseklige_orani"],
                    "govde_zarfi_kesisiyor": other_item["koridora_en_kisa_bosluk_ham"] == 0,
                }
                for other_ci, other_item in entries if other_ci != ci
            ]


def _kaynak_etiket_eslesmeleri(candidates, source_doc, katmanlar, region=None,
                              analysis_unit=None, olcek_modeli=None):
    """Conservative source-label association; unsupported provenance stays unknown.

    A label is associated only when both its source text and all beam boundary
    lines are direct modelspace entities on the same layer, the text direction
    follows the beam, its insertion point lies in the beam strip and run, and
    the relationship is one-to-one. Section-note comparison is recorded as a
    separate evidence item and does not gate the source-label relationship.
    INSERT child annotations are deliberately left unresolved because their
    source WCS and placement chain are not currently carried into this path.
    """
    try:
        source_msp = source_doc.modelspace()
        model_handles = {e.dxf.handle for e in source_msp}
    except (AttributeError, TypeError):
        model_handles = set()
        source_msp = None

    labels = []
    if source_msp is not None:
        for entity in source_msp.query("TEXT MTEXT"):
            text = _etiket_metni(entity)
            match = _KZ_ETIKETI.search(text)
            if not match:
                continue
            handle = str(entity.dxf.get("handle", ""))
            point = _etiket_konumu(entity)
            angle = _etiket_acisi(entity)
            point_is_finite = (
                point is not None
                and all(math.isfinite(float(value)) for value in point)
            )
            if angle is not None and not math.isfinite(float(angle)):
                angle = None
            anchor_in_region = point_is_finite and region is not None and (
                region[0] <= point[0] <= region[2] and region[1] <= point[1] <= region[3]
            )
            try:
                height = float(entity.dxf.get("height")) if entity.dxftype() == "TEXT" else None
                width_factor = float(entity.dxf.get("width", 1.0)) if entity.dxftype() == "TEXT" else None
            except (TypeError, ValueError):
                height = width_factor = None
            if entity.dxftype() == "TEXT":
                halign, valign = entity.dxf.get("halign", 0), entity.dxf.get("valign", 0)
            else:
                halign, valign = None, None
            labels.append({
                "etiket": f"KZ{int(match.group(1)):02d}",
                "metin": text,
                "kaynak_handle": handle,
                "katman": str(entity.dxf.get("layer", "")),
                "koordinat": point,
                "aci": angle,
                "bolge_kapsami_dogrulandi": anchor_in_region,
                "ankraj_bolge_icinde": anchor_in_region,
                "etiket_ankraji_cozulemedi": not point_is_finite,
                "entity_type": entity.dxftype(),
                "text_aabb_wcs": _text_aabb_wcs(entity),
                "text_kontrol_zarfi_wcs": _text_kontrol_zarfi_wcs(entity),
                "font_adi": entity.font_name() if entity.dxftype() == "TEXT" else None,
                "yukseklik": height,
                "genislik_carpani": width_factor,
                "hizalama": {"yatay": halign, "dusey": valign},
                "oblique": float(entity.dxf.get("oblique", 0.0)) if entity.dxftype() == "TEXT" else None,
                "text_generation_flag": int(entity.dxf.get("text_generation_flag", 0)) if entity.dxftype() == "TEXT" else None,
                "kesit_notu": _etiket_olculeri(text),
                "kesit_notu_onbasamak": _kesit_notu_onbasamak(text),
                "modelspace": handle in model_handles,
            })

    edges = {}
    candidate_widths = {}
    ret_reasons = {}
    candidate_frames = {}

    def ret_record(code, candidate, label=None, **details):
        """Build rejection evidence without claiming a label association."""
        def json_safe(value):
            if isinstance(value, dict):
                return {key: json_safe(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [json_safe(item) for item in value]
            # ezdxf/geometry adapters can expose numpy scalar values. Convert
            # these to ordinary Python scalars for stable JSON serialization.
            item = getattr(value, "item", None)
            if callable(item):
                try:
                    return json_safe(item())
                except (TypeError, ValueError):
                    pass
            return value

        record = {
            "kod": code,
            "iliski_dogrulanmadi": True,
            "kaynak_line_handlelari": list(candidate.get("kaynak_handle", [])),
        }
        if label is not None:
            record.update({
                "incelenen_text_handle": label.get("kaynak_handle", ""),
                "incelenen_etiket": label.get("etiket", ""),
                "incelenen_katman": label.get("katman", ""),
                "incelenen_koordinat": label.get("koordinat"),
            })
        record.update({key: json_safe(value) for key, value in details.items()})
        return record

    for ci, candidate in enumerate(candidates):
        evidence = candidate.get("kanitlar", {})
        tag_evidence = evidence.get("kaynak_etiket", {})
        source_handles = candidate.get("kaynak_handle", [])
        reasons = []
        ret_reasons[ci] = reasons
        if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI":
            tag_evidence.update({
                "durum": "UYGULANMAZ_SEMBOL_CEVRIMI",
                "ret_nedenleri": [],
                "gerekce": "Aday kaynak topolojisiyle aks-balonu sembolü olarak ayrıldı; KZ kiriş etiketi eşleştirmesi uygulanmadı.",
            })
            continue
        reason = "Seçili analiz bağlamında yön, ortak sınır aralığı ve kesit şeridi koşullarını sağlayan tekil KZ etiketi bulunamadı; INSERT içi metinler eşleştirilmedi."
        if region is None:
            reason = "Plan bağlamı için analiz bölgesi belirtilmedi; kaynak etiket eşlemesi belirsiz bırakıldı."
            reasons.append(ret_record(
                "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate,
                alt_neden="ANALIZ_BOLGESI_YOK",
                gerekce=reason,
            ))
            tag_evidence.update({"durum": "BELIRSIZ", "ret_nedenleri": reasons, "gerekce": reason})
            continue
        eligible = candidate.get("guven") == "GEOMETRIK" and bool(source_handles) and all(source_handles)
        if not eligible:
            reason = "Adayın kaynak çift geometrisi veya kaynak handle'ları doğrulanamadı; kaynak KZ ilişkisi kurulmadı."
            reasons.append(ret_record(
                "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate,
                alt_neden="GEOMETRIK_CIFT_VEYA_HANDLE_DOGRULANAMADI",
                gerekce=reason,
            ))
        entities = []
        if eligible:
            entities = [source_doc.entitydb.get(str(h)) for h in source_handles]
            eligible = all(e is not None and e.dxftype() == "LINE" and e.dxf.handle in model_handles for e in entities)
            if not eligible:
                reason = "Kaynak sınır çizgilerinin tamamı doğrudan modelspace geometrisi değil; INSERT bağlamı çözümlenemedi."
                reasons.append(ret_record(
                    "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate,
                    alt_neden="KAYNAK_LINE_MODELSPACE_DISI_VEYA_BULUNAMADI",
                    gerekce=reason,
                ))
        if eligible:
            layers = {str(e.dxf.get("layer", "")) for e in entities}
            eligible = len(layers) == 1 and next(iter(layers)) in katmanlar
            if not eligible:
                reason = "Kaynak sınır çizgileri aynı seçili katmanda değil."
                reasons.append(ret_record(
                    "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate,
                    alt_neden="KAYNAK_LINE_KATMANI_SECILI_DEGIL_VEYA_TUTARSIZ",
                    kaynak_line_katmanlari=sorted(layers),
                    gerekce=reason,
                ))
        try:
            (p, q) = candidate["geometri"]
            source_coordinates = [value for point in (p, q) for value in point[:2]]
            source_coordinates.extend(
                value
                for entity in entities
                for point in (entity.dxf.start, entity.dxf.end)
                for value in (point.x, point.y)
            )
            if not all(math.isfinite(float(value)) for value in source_coordinates):
                raise ValueError("Kaynak geometrisinde sonlu olmayan koordinat var")
            dx, dy = q[0] - p[0], q[1] - p[1]
            length = math.hypot(dx, dy)
            if length <= 1e-12:
                eligible = False
                reason = "Geometrik eksen uzunluğu doğrulanamadı."
            else:
                u = (dx / length, dy / length)
                n = (-u[1], u[0])
                bounds = []
                for entity in entities:
                    station_values = []
                    offset_values = []
                    for point in (entity.dxf.start, entity.dxf.end):
                        rx, ry = point.x - p[0], point.y - p[1]
                        station_values.append(rx * u[0] + ry * u[1])
                        offset_values.append(rx * n[0] + ry * n[1])
                    bounds.append((sum(offset_values) / len(offset_values), min(station_values), max(station_values)))
                # Cluster only numerically coincident boundary lines; this is
                # not a drawing-accuracy or engineering tolerance.
                offset_epsilon = 1e-5
                sides = []
                for offset, lo, hi in sorted(bounds):
                    if sides and abs(offset - sides[-1][0]) <= offset_epsilon:
                        count = sides[-1][3] + 1
                        sides[-1] = ((sides[-1][0] * (count - 1) + offset) / count,
                                     min(sides[-1][1], lo), max(sides[-1][2], hi), count)
                    else:
                        sides.append((offset, lo, hi, 1))
                width = abs(sides[-1][0] - sides[0][0]) if len(sides) == 2 else 0.0
                run_start = max(side[1] for side in sides) if len(sides) == 2 else 0.0
                run_end = min(side[2] for side in sides) if len(sides) == 2 else 0.0
                candidate_widths[ci] = width
                if width <= 1e-9 or run_end <= run_start:
                    eligible = False
                    reason = "İki kaynak sınır çizgisinin ortak boyuna aralığı ve genişliği doğrulanamadı."
                elif eligible and len(layers) == 1:
                    candidate_frames[ci] = (p, u, n, run_start, run_end, width / 2, next(iter(layers)))
        except (KeyError, TypeError, ValueError, AttributeError):
            eligible = False
            width = 0.0
            length = 0.0
            u = n = (0.0, 0.0)
            reason = "Kaynak geometri etikete göre doğrulanamadı."

        if not eligible:
            if not reasons:
                reasons.append(ret_record(
                    "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate,
                    alt_neden="KAYNAK_GEOMETRI_DOGRULANAMADI",
                    gerekce=reason,
                ))
            tag_evidence.update({"durum": "BELIRSIZ", "ret_nedenleri": reasons, "gerekce": reason})
            continue

        considered = []
        unresolved_scope_labels = []
        for li, label in enumerate(labels):
            point, angle = label["koordinat"], label["aci"]
            if label["katman"] not in layers:
                continue
            if label.get("etiket_ankraji_cozulemedi"):
                unresolved_scope_labels.append(label)
                continue
            if not label.get("ankraj_bolge_icinde"):
                continue
            if point is None or angle is None:
                considered.append((float("inf"), li, None, None, None, None))
                continue
            rx, ry = point[0] - p[0], point[1] - p[1]
            station = rx * u[0] + ry * u[1]
            offset = abs(rx * n[0] + ry * n[1])
            along_outside = max(run_start - station, 0.0, station - run_end)
            distance = math.hypot(along_outside, offset)
            considered.append((distance, li, point, angle, station, offset))
            angle_diff = abs((angle - math.degrees(math.atan2(u[1], u[0])) + 90) % 180 - 90)
            if angle_diff > 1.0:
                continue
            if station < run_start - 1e-6 or station > run_end + 1e-6 or offset > width / 2 + 1e-6:
                continue
            edges.setdefault(ci, set()).add(li)

        # Explain the nearest scoped direct-modelspace KZ annotation only.
        # This is diagnostic ranking, not an association and has no acceptance
        # threshold; the established edge conditions above remain unchanged.
        if not edges.get(ci):
            if unresolved_scope_labels:
                reasons.append(ret_record(
                    "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate,
                    alt_neden="ETIKET_ANALIZ_BOLGESINDE_MI_BILINMIYOR",
                    kaynak_text_handlelari=[x["kaynak_handle"] for x in unresolved_scope_labels],
                    gerekce="Aynı katmandaki bazı KZ metinlerinin ankrajı çözülemedi; analiz bölgesi içinde olup olmadıkları belirlenemedi.",
                ))
            if considered:
                _, li, point, angle, station, offset = min(considered, key=lambda x: x[0])
                label = labels[li]
                if point is None or angle is None:
                    reasons.append(ret_record(
                        "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate, label,
                        alt_neden="TEXT_ANKRAJI_VEYA_YONU_COZULMEDI",
                        gerekce="En yakın aynı katman KZ metninin WCS ankrajı veya yönü çözülemedi; ilişki kurulmadı.",
                    ))
                else:
                    angle_diff = abs((angle - math.degrees(math.atan2(u[1], u[0])) + 90) % 180 - 90)
                    failed = []
                    if station < run_start - 1e-6 or station > run_end + 1e-6:
                        failed.append(ret_record(
                            "ETIKET_BOYLAM_DISINDA", candidate, label,
                            istasyon=station, ortak_boy_araligi=[run_start, run_end],
                            boyuna_fark=max(run_start - station, 0.0, station - run_end),
                            gerekce="Etiket ankrajı kaynak sınır çizgilerinin ortak boy aralığının dışında.",
                        ))
                    if offset > width / 2 + 1e-6:
                        failed.append(ret_record(
                            "ETIKET_SERIT_DISINDA", candidate, label,
                            dik_ofset=offset, serit_yarigenisligi=width / 2,
                            serit_farki=offset - width / 2,
                            gerekce="Etiket ankrajının kiriş eksenine dik uzaklığı geometrik şerit yarı genişliğini aşıyor.",
                        ))
                    if angle_diff > 1.0:
                        failed.append(ret_record(
                            "ETIKET_YON_UYUSMAZLIGI", candidate, label,
                            etiket_yon_acisi=angle, kiris_yon_acisi=math.degrees(math.atan2(u[1], u[0])) % 180,
                            yon_farki_derece=angle_diff, izin_verilen_yon_farki_derece=1.0,
                            gerekce="Etiket metninin yönü kiriş ekseni yönüyle mevcut 1 derece koşulunda uyuşmuyor.",
                        ))
                    reasons.extend(failed)
            if not reasons:
                scoped_labels = [label for label in labels if label["katman"] in layers and label.get("ankraj_bolge_icinde")]
                unresolved = [label for label in labels if label["katman"] in layers and label.get("etiket_ankraji_cozulemedi")]
                if unresolved:
                    if not unresolved_scope_labels:
                        reasons.append(ret_record(
                            "KAYNAK_BAGLAMI_DOGRULANAMADI", candidate,
                            alt_neden="ETIKET_ANALIZ_BOLGESINDE_MI_BILINMIYOR",
                            kaynak_text_handlelari=[x["kaynak_handle"] for x in unresolved],
                            gerekce="Aynı katmandaki bazı KZ metinlerinin ankrajı çözülemedi; analiz bölgesi içinde olup olmadıkları belirlenemedi.",
                        ))
                else:
                    reasons.append(ret_record(
                        "ETIKET_ESLESMEDI" if scoped_labels else "ETIKET_BULUNAMADI", candidate,
                        incelenen_katmanlar=sorted(layers),
                        analiz_bolgesi=list(region),
                        kaynak_modelspace_kz_etiket_sayisi=len(scoped_labels),
                        desteklenen_etiket_kapsami="dogrudan_modelspace_TEXT_MTEXT; INSERT_ici_etiketler_eslestirilmez",
                        gerekce=("Seçili kaynak katman ve analiz bölgesinde doğrudan modelspace KZ etiketi bulunamadı."
                                  if not scoped_labels else
                                  "Aynı katman ve analiz bölgesinde KZ etiketi var; kaynak geometriyle ilişki koşulları doğrulanamadı."),
                    ))
            elif any(label["katman"] in layers and label.get("bolge_kapsami_dogrulandi") for label in labels):
                # Summary code distinguishes present-but-unmatched labels from
                # the true absence case; detailed geometric rejection codes
                # above remain separate and identify only the nearest text.
                reasons.append(ret_record(
                    "ETIKET_ESLESMEDI", candidate,
                    kaynak_modelspace_kz_etiket_sayisi=sum(
                        label["katman"] in layers and label.get("bolge_kapsami_dogrulandi")
                        for label in labels
                    ),
                    gerekce="Seçili katman ve bölgede KZ etiketleri var, ancak hiçbir ilişki doğrulanmadı.",
                ))

    label_edges = {}
    for ci, lis in edges.items():
        for li in lis:
            label_edges.setdefault(li, set()).add(ci)
    for ci, candidate in enumerate(candidates):
        tag_evidence = candidate["kanitlar"]["kaynak_etiket"]
        if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI":
            continue
        lis = edges.get(ci, set())
        if len(lis) == 1:
            li = next(iter(lis))
            if len(label_edges.get(li, set())) == 1:
                label = labels[li]
                tag_evidence.update({
                    "durum": "KAYNAKTA_ESLESTI",
                    "etiket": label["etiket"],
                    "metin": label["metin"],
                    "kaynak_handle": label["kaynak_handle"],
                    "katman": label["katman"],
                    "koordinat": label["koordinat"],
                    "insert_zinciri": [],
                    "gerekce": "Aynı kaynak modelspace katmanında; yön, eksen aralığı ve kesit şeridi koşulları sağlandı, eşleşme tekil. Kesit notu ayrı kanıt olarak sınıflandırıldı.",
                    "ret_nedenleri": [],
                })
                candidate["kanitlar"]["kesit_notu"] = _kesit_notu_kaniti(
                    label, candidate_widths[ci], olcek_modeli
                )
                continue
        possible = [labels[li]["kaynak_handle"] for li in lis]
        competing_candidates = set().union(*(label_edges.get(li, set()) for li in lis)) if lis else set()
        if len(lis) > 1 or len(competing_candidates) > 1:
            related_labels = sorted(set(lis).union(*(set(edges.get(other, set())) for other in competing_candidates)))
            reasons = ret_reasons[ci]
            reasons.append(ret_record(
                "BIRDEN_FAZLA_OLASI_ESLESME", candidate,
                incelenen_text_handlelari=[labels[index]["kaynak_handle"] for index in related_labels],
                cakisan_kaynak_line_handlelari=sorted({
                    str(handle)
                    for other in competing_candidates
                    for handle in candidates[other].get("kaynak_handle", [])
                }),
                gerekce="Mevcut geometrik koşulları sağlayan etiket/geometri ilişkisi tekil değil; kaynak etiketi doğrulanmadı.",
            ))
        reason = "Birden fazla etiket/geometri olasılığı var; otomatik ilişki kurulmadı." if possible or len(competing_candidates) > 1 else tag_evidence.get("gerekce", "Tekil bir kaynak pafta etiketi eşleşmesi bulunamadı.")
        tag_evidence.update({"durum": "BELIRSIZ", "olasi_kaynak_handlelar": possible, "ret_nedenleri": ret_reasons[ci], "gerekce": reason})

    _ikinci_asama_etiket_kaniti(
        candidates, labels, candidate_frames, label_edges, region, source_doc, analysis_unit
    )


def _uc_destegi_kaniti(p, q, centers):
    distances = []
    for endpoint in (p, q):
        nearest = min((math.dist(endpoint, center) for center in centers), default=None)
        distances.append({"uc": tuple(endpoint), "en_yakin_kolon_merkezi_mesafesi": nearest})
    return {
        "durum": "BELIRSIZ",
        "kolon_merkezi_yakinligi": distances,
        "fiziksel_mesnet_dogrulandi": False,
        "gerekce": "Kolon merkezi mesafesi sınır geometrisi veya birleşim topolojisi değildir; fiziksel uç desteği doğrulanmadı.",
    }


def _hucre(pt, boyut):
    return (int(math.floor(pt[0] / boyut)), int(math.floor(pt[1] / boyut)))


def _izgara_kur(noktalar, boyut):
    izgara: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for pt in noktalar:
        izgara.setdefault(_hucre(pt, boyut), []).append(pt)
    return izgara


def _en_yakin_nokta(pt, izgara, boyut, max_mesafe):
    gx, gy = _hucre(pt, boyut)
    en_iyi = None
    en_d = max_mesafe
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for c in izgara.get((gx + dx, gy + dy), ()):
                d = math.dist(c, pt)
                if d <= en_d:
                    en_d = d
                    en_iyi = c
    return en_iyi


def _nokta_dogru_parcasi_mesafe(p, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    l2 = vx * vx + vy * vy
    if l2 == 0:
        return math.dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / l2))
    return math.dist(p, (a[0] + t * vx, a[1] + t * vy))


def _perde_segmentleri(msp, perde_katmanlari):
    if not perde_katmanlari:
        return []
    segler = []
    for pl in katmandakiler(msp, "LWPOLYLINE", perde_katmanlari):
        pts = kose_listesi(pl)
        n = len(pts)
        for i in range(n if pl.closed else n - 1):
            segler.append((pts[i], pts[(i + 1) % n]))
    for l in katmandakiler(msp, "LINE", perde_katmanlari):
        segler.append(((l.dxf.start.x, l.dxf.start.y), (l.dxf.end.x, l.dxf.end.y)))
    return segler


def _kapali_aks_sembolu_cevrimleri(source_doc, katmanlar, analiz_bolgesi=None):
    """Find source LINE cycles shaped and annotated like grid bubbles.

    This is deliberately topological: endpoints must coincide exactly, the
    component must be a simple even-sided closed polygon, opposite sides must
    be parallel and equal in length, and a single grid-like TEXT anchor must
    lie strictly inside it. It does not use a size/aspect-ratio cutoff. The
    result is evidence for a drawing symbol, not a structural classification.
    """
    if source_doc is None:
        return {}
    layers = {str(layer).upper() for layer in katmanlar or ()}
    if not layers:
        return {}
    try:
        source_msp = source_doc.modelspace()
        lines = [entity for entity in source_msp.query("LINE")
                 if str(entity.dxf.get("layer", "")).upper() in layers]
    except (AttributeError, TypeError):
        return {}

    by_handle = {}
    at_endpoint = {}
    for entity in lines:
        handle = str(entity.dxf.get("handle", ""))
        try:
            start = tuple(float(value) for value in entity.dxf.start)
            end = tuple(float(value) for value in entity.dxf.end)
        except (TypeError, ValueError, OverflowError):
            continue
        if (not handle or len(start) != 3 or len(end) != 3
                or not all(math.isfinite(value) for value in (*start, *end))
                or start == end):
            continue
        by_handle[handle] = (entity, start, end)
        at_endpoint.setdefault(start, []).append(handle)
        at_endpoint.setdefault(end, []).append(handle)

    adjacency = {handle: set() for handle in by_handle}
    for incident in at_endpoint.values():
        for handle in incident:
            adjacency[handle].update(other for other in incident if other != handle)

    def point_inside(point, polygon):
        x, y = point
        inside = False
        for index, (x1, y1) in enumerate(polygon):
            x2, y2 = polygon[(index + 1) % len(polygon)]
            cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
            if (abs(cross) <= 1e-12 * max(1.0, math.hypot(x2 - x1, y2 - y1))
                    and min(x1, x2) <= x <= max(x1, x2)
                    and min(y1, y2) <= y <= max(y1, y2)):
                return False
            if (y1 > y) != (y2 > y):
                intersection_x = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                if x < intersection_x:
                    inside = not inside
        return inside

    texts = []
    try:
        for entity in source_msp.query("TEXT MTEXT"):
            value = _etiket_metni(entity).strip()
            if not re.fullmatch(r"(?:[A-Za-z]|[0-9]{1,2})", value):
                continue
            point = _etiket_konumu(entity)
            if point is None or not all(math.isfinite(float(v)) for v in point):
                continue
            xy = (float(point[0]), float(point[1]))
            texts.append((str(entity.dxf.get("handle", "")), value, xy,
                          str(entity.dxf.get("layer", ""))))
    except (AttributeError, TypeError, ValueError):
        return {}

    detected_cycles = []
    visited = set()
    for first in by_handle:
        if first in visited:
            continue
        stack = [first]
        visited.add(first)
        component = []
        while stack:
            handle = stack.pop()
            component.append(handle)
            for other in adjacency[handle]:
                if other not in visited:
                    visited.add(other)
                    stack.append(other)
        nodes = {point for handle in component for point in by_handle[handle][1:]}
        if len(component) < 6 or len(component) != len(nodes) or len(component) % 2:
            continue
        incident = {node: [handle for handle in at_endpoint[node] if handle in component]
                    for node in nodes}
        if any(len(edges) != 2 for edges in incident.values()):
            continue

        # Deterministically walk the exact endpoint cycle.
        start_node = min(nodes)
        current = start_node
        previous_edge = None
        ordered = []
        used = set()
        for _ in range(len(component)):
            choices = sorted(edge for edge in incident[current]
                             if edge != previous_edge and edge not in used)
            if not choices:
                break
            edge_handle = choices[0]
            entity, a, b = by_handle[edge_handle]
            next_node = b if a == current else a
            ordered.append((float(current[0]), float(current[1])))
            used.add(edge_handle)
            previous_edge, current = edge_handle, next_node
        if current != start_node or used != set(component) or len(ordered) != len(component):
            continue

        # A bubble-like outline has opposite sides in matched, parallel pairs
        # and is convex. This rejects arbitrary closed beam/column outlines.
        vectors = []
        lengths = []
        convex_signs = []
        for index, point in enumerate(ordered):
            following = ordered[(index + 1) % len(ordered)]
            vector = (following[0] - point[0], following[1] - point[1])
            length = math.hypot(*vector)
            if not math.isfinite(length) or length <= 0:
                vectors = []
                break
            vectors.append((vector[0] / length, vector[1] / length))
            lengths.append(length)
            after = ordered[(index + 2) % len(ordered)]
            next_vector = (after[0] - following[0], after[1] - following[1])
            next_length = math.hypot(*next_vector)
            if not math.isfinite(next_length) or next_length <= 0:
                vectors = []
                break
            # Use normalized directions so convexity is invariant to drawing
            # scale (the WCS coordinates may be very small or very large).
            turn = vectors[-1][0] * (next_vector[1] / next_length) - vectors[-1][1] * (next_vector[0] / next_length)
            if abs(turn) > 1e-10:
                convex_signs.append(1 if turn > 0 else -1)
        if not vectors or not convex_signs or len(set(convex_signs)) != 1:
            continue
        opposite = len(ordered) // 2
        matched_sides = True
        for index in range(opposite):
            dot = vectors[index][0] * vectors[index + opposite][0] + vectors[index][1] * vectors[index + opposite][1]
            if (dot > -1.0 + 1e-8
                    or not math.isclose(lengths[index], lengths[index + opposite], rel_tol=1e-6, abs_tol=1e-12)):
                matched_sides = False
                break
        if not matched_sides:
            continue

        embedded = [text for text in texts if point_inside(text[2], ordered)]
        axis_labels = [text for text in embedded if not re.fullmatch(r"KZ?\s*\d+", text[1], re.IGNORECASE)]
        if len(axis_labels) != 1:
            continue
        label_handle, label_text, label_point, label_layer = axis_labels[0]
        evidence = {
            "durum": "KAPALI_ETIKETLI_AKS_SEMBOLU",
            "cevrim_turu": "KAPALI_KONVEKS_COKGEN",
            "kaynak_handlelar": sorted(component),
            "aks_etiketi": label_text,
            "aks_etiketi_handle": label_handle,
            "aks_etiketi_katmani": label_layer,
            "aks_etiketi_wcs": list(label_point),
            "cevrim_wcs_noktalari": [list(point) for point in ordered],
            "gerekce": "Kaynak LINE uçları kapalı, konveks ve karşılıklı kenarları eşleşen bir çevrim oluşturuyor; tek karakterli/numaralı yazı çevrimin içinde. Bu kayıt sembol çevrimidir, kiriş değildir.",
        }
        detected_cycles.append(evidence)

    # A repeated grid label in separate closed cycles is independent drawing
    # context for a grid-bubble interpretation. A lone labelled closed shape
    # remains untouched because it could be a structural outline.
    label_cycle_counts = {}
    for evidence in detected_cycles:
        key = evidence["aks_etiketi"].casefold()
        label_cycle_counts.setdefault(key, set()).add(tuple(evidence["kaynak_handlelar"]))
    cycles = {}
    for evidence in detected_cycles:
        key = evidence["aks_etiketi"].casefold()
        if len(label_cycle_counts.get(key, ())) < 2:
            continue
        evidence["tekrarlanan_aks_etiketi_cevrim_sayisi"] = len(label_cycle_counts[key])
        evidence["gerekce"] += (
            f" Aynı aks etiketi kaynak çizimde {len(label_cycle_counts[key])} ayrı kapalı çevrimde tekrar ediyor."
        )
        for handle in evidence["kaynak_handlelar"]:
            cycles[handle] = evidence
    return cycles


def _tekrarlanan_acik_cizim_sembolleri(source_doc, katmanlar, analiz_bolgesi=None,
                                       merkezler=None, tol_uc=0.0):
    """Detect repeated three-edge open frames from exact source LINE topology.

    A motif is only a review warning. It is never removed from the result:
    matched beam candidates are demoted to BELIRSIZ and retain their geometry
    and source handles. There is no absolute length or aspect-ratio cutoff.
    """
    if source_doc is None or not katmanlar:
        return {}
    layers = {str(layer).upper() for layer in katmanlar}
    try:
        entities = [entity for entity in source_doc.modelspace().query("LINE")
                    if str(entity.dxf.get("layer", "")).upper() in layers]
    except (AttributeError, TypeError):
        return {}
    endpoints, records = {}, {}
    for entity in entities:
        handle = str(entity.dxf.get("handle", ""))
        try:
            start = tuple(float(value) for value in entity.dxf.start)[:2]
            end = tuple(float(value) for value in entity.dxf.end)[:2]
        except (TypeError, ValueError, OverflowError):
            continue
        if (not handle or len(start) != 2 or len(end) != 2 or start == end
                or not all(math.isfinite(value) for value in (*start, *end))):
            continue
        records[handle] = (entity, start, end)
        endpoints.setdefault(start, []).append(handle)
        endpoints.setdefault(end, []).append(handle)
    adjacency = {handle: set() for handle in records}
    for incident in endpoints.values():
        for handle in incident:
            adjacency[handle].update(other for other in incident if other != handle)

    region = tuple(float(value) for value in analiz_bolgesi) if analiz_bolgesi is not None else None
    k_label_anchors = []
    try:
        for entity in source_doc.modelspace().query("TEXT MTEXT"):
            if str(entity.dxf.get("layer", "")).upper() not in layers:
                continue
            label = _etiket_metni(entity).strip()
            if not re.match(r"^K\s*[-]?\s*\d+\b", label, re.IGNORECASE):
                continue
            point = _etiket_konumu(entity)
            if point is None or not all(math.isfinite(float(value)) for value in point):
                continue
            point = (float(point[0]), float(point[1]))
            if region is not None and not (region[0] <= point[0] <= region[2]
                                           and region[1] <= point[1] <= region[3]):
                continue
            k_label_anchors.append({"handle": str(entity.dxf.get("handle", "")),
                                    "text": label, "point": point})
    except (AttributeError, TypeError, ValueError):
        k_label_anchors = []
    motifs = []
    visited = set()
    for first in records:
        if first in visited:
            continue
        stack, component = [first], []
        visited.add(first)
        while stack:
            current = stack.pop()
            component.append(current)
            for other in adjacency[current]:
                if other not in visited:
                    visited.add(other)
                    stack.append(other)
        nodes = {point for handle in component for point in records[handle][1:]}
        if len(component) != 3 or len(nodes) != 4:
            continue
        degree = {node: sum(node in records[handle][1:] for handle in component) for node in nodes}
        if sorted(degree.values()) != [1, 1, 2, 2]:
            continue
        # The two degree-2 vertices must share the cap edge. The other two
        # lines are the paired sides that the beam matcher may have accepted.
        shared = [node for node, count in degree.items() if count == 2]
        cap_candidates = [handle for handle in component
                          if records[handle][1] in shared and records[handle][2] in shared]
        if len(cap_candidates) != 1:
            continue
        cap = cap_candidates[0]
        sides = [handle for handle in component if handle != cap]
        (_, a, b), (_, c, d) = (records[handle] for handle in sides)
        va, vb = (b[0]-a[0], b[1]-a[1]), (d[0]-c[0], d[1]-c[1])
        la, lb = math.hypot(*va), math.hypot(*vb)
        if la <= 0 or lb <= 0 or not math.isclose(la, lb, rel_tol=1e-6, abs_tol=1e-12):
            continue
        cross = abs((va[0]*vb[1] - va[1]*vb[0]) / (la*lb))
        dot = abs((va[0]*vb[0] + va[1]*vb[1]) / (la*lb))
        if cross > 1e-6 or dot < 1.0 - 1e-6:
            continue
        cap_entity, ca, cb = records[cap]
        cap_length = math.dist(ca, cb)
        if cap_length <= 0 or not math.isfinite(cap_length):
            continue
        cap_vector = (cb[0]-ca[0], cb[1]-ca[1])
        cap_dot = abs((va[0]*cap_vector[0] + va[1]*cap_vector[1]) / (la*cap_length))
        if cap_dot > 1e-6:
            continue
        center = (sum(point[0] for point in nodes)/4.0, sum(point[1] for point in nodes)/4.0)
        if region is not None and not (region[0] <= center[0] <= region[2] and region[1] <= center[1] <= region[3]):
            continue
        ux, uy = va[0]/la, va[1]/la
        nx, ny = -uy, ux
        origin = a
        side_ranges = []
        side_offsets = []
        for start_point, end_point in ((a, b), (c, d)):
            stations = sorted(((point[0]-origin[0])*ux + (point[1]-origin[1])*uy)
                              for point in (start_point, end_point))
            offsets = [((point[0]-origin[0])*nx + (point[1]-origin[1])*ny)
                       for point in (start_point, end_point)]
            side_ranges.append(stations)
            side_offsets.append(sum(offsets)/2.0)
        start_station = (side_ranges[0][0] + side_ranges[1][0]) / 2.0
        end_station = (side_ranges[0][1] + side_ranges[1][1]) / 2.0
        axis_length = end_station - start_station
        axis_start = (origin[0] + ux*start_station + nx*sum(side_offsets)/2.0,
                      origin[1] + uy*start_station + ny*sum(side_offsets)/2.0)
        axis_end = (origin[0] + ux*end_station + nx*sum(side_offsets)/2.0,
                    origin[1] + uy*end_station + ny*sum(side_offsets)/2.0)
        half_width = abs(side_offsets[1] - side_offsets[0]) / 2.0
        label_hits = []
        for label in k_label_anchors:
            dx, dy = label["point"][0]-axis_start[0], label["point"][1]-axis_start[1]
            station = dx*ux + dy*uy
            offset = abs(dx*nx + dy*ny)
            if -tol_uc <= station <= axis_length + tol_uc and offset <= half_width + tol_uc:
                label_hits.append({"handle": label["handle"], "text": label["text"],
                                   "wcs": list(label["point"]),
                                   "station_ham": station, "offset_ham": offset})
        center_hits = []
        for endpoint in (axis_start, axis_end):
            for column_center in (merkezler or ()):
                distance = math.dist(endpoint, column_center)
                if distance <= tol_uc:
                    center_hits.append({"axis_endpoint_wcs": list(endpoint),
                                        "column_center_wcs": list(column_center),
                                        "distance_ham": distance})
        motifs.append({
            "pair": tuple(sorted(sides)), "cap": cap, "component": sorted(component),
            "center": center, "layer": str(cap_entity.dxf.get("layer", "")),
            "side_length": (la+lb)/2.0, "cap_length": cap_length,
            "cap_to_side_ratio": cap_length/((la+lb)/2.0),
            "parallel_cross": cross, "cap_perpendicular_dot": cap_dot,
            "vertices": [list(point) for point in sorted(nodes)],
            "axis_start": axis_start, "axis_end": axis_end,
            "k_label_hits": label_hits, "column_center_hits": center_hits,
        })
    by_pair = {}
    for motif in motifs:
        peers = [other for other in motifs if other["layer"].casefold() == motif["layer"].casefold()
                 and math.isclose(other["cap_to_side_ratio"], motif["cap_to_side_ratio"],
                                  rel_tol=1e-5, abs_tol=1e-9)]
        if len(peers) < 3 or motif["k_label_hits"] or motif["column_center_hits"]:
            continue
        by_pair[motif["pair"]] = {
            "durum": "TEKRAR_EDEN_ACIK_CEVRIM_TOPOLOJISI",
            "kaynak_handlelar": motif["component"],
            "eslesen_kaynak_cizgileri": list(motif["pair"]),
            "kapatma_cizgisi_handle": motif["cap"],
            "tekrarlanan_motif_sayisi": len(peers),
            "katman": motif["layer"],
            "tepe_noktalari_wcs": motif["vertices"],
            "yan_uzunlugu_ham": motif["side_length"],
            "kapak_uzunlugu_ham": motif["cap_length"],
            "kapak_yan_orani": motif["cap_to_side_ratio"],
            "paralellik_caprasi": motif["parallel_cross"],
            "kapak_diklik_caprasi": motif["cap_perpendicular_dot"],
            "olasi_k_etiketi_ankrajlari": motif["k_label_hits"],
            "kolon_merkezi_yakinliklari": motif["column_center_hits"],
            "gerekce": ("Aynı katmanda üç çizgili, açık U-çevrim topolojisi en az üç kez yineleniyor. "
                        "Aday koridorunda K etiketi ankrajı ve uçta kolon merkezi yakınlığı bulunmadı. "
                        "Kaynak çizgi çifti korunarak kesin geometrik kiriş statüsünden belirsiz incelemeye alındı; "
                        "bu topoloji tek başına kiriş olmadığını kanıtlamaz."),
        }
    return by_pair


def _kaynak_cift_aks_sembolu(handles, cycles, axis, centers, support_radius):
    """Return closed-symbol evidence only when the whole pair is one cycle."""
    source_handles = [str(handle) for handle in handles if handle]
    if len(source_handles) < 2 or not cycles:
        return None
    evidence = [cycles.get(handle) for handle in source_handles]
    if any(item is None for item in evidence):
        return None
    first = evidence[0]
    if any(item["kaynak_handlelar"] != first["kaynak_handlelar"] for item in evidence[1:]):
        return None
    # Keep a candidate if either end also has independent support proximity.
    # This is only a guard against suppressing connected geometry, not proof
    # that a column center is a physical support.
    if any(math.dist(endpoint, center) <= support_radius
           for endpoint in axis for center in centers):
        return None
    return first


def kirisleri_isle(
    doc,
    msp,
    katmanlar,
    merkezler,
    ayar,
    duzelt=True,
    eksen_uret=True,
    perde_katmanlari=None,
    kaynak_doc=None,
    analiz_bolgesi=None,
) -> KirisAnalizSonucu:
    sonuc = KirisAnalizSonucu()
    tol_uc = ayar.tol_uc
    # ``tol_uc`` is already a raw-WCS length derived by Ayar from the central
    # OlcekModeli. Keep duplicate-line suppression in that same physical-scale
    # contract; a raw-unit floor made small-scale drawings lose distinct beam
    # boundaries.
    tol_cakisma = tol_uc * 0.1
    if not math.isfinite(tol_cakisma) or tol_cakisma <= 0:
        raise ValueError("Kiriş çakışma toleransı sonlu ve pozitif olmalıdır")

    merkez_boyut = max(tol_uc, 1e-3)
    merkez_izgara = _izgara_kur(merkezler, merkez_boyut) if merkezler else {}

    def yakala(p):
        if not merkez_izgara:
            return p
        m = _en_yakin_nokta(p, merkez_izgara, merkez_boyut, tol_uc)
        return m if m is not None else p

    # A broad-phase grid only; derive its cell size from the same raw length.
    cizgi_boyut = tol_cakisma * 4.0
    gorulen_izgara = {}
    cizgiler = []
    cizgi_handle = []
    cizgi_analiz_handle = []
    source_mapping = getattr(doc, '_bolge_kaynak_handle', {})
    isolated = hasattr(doc, '_bolge_kaynak_handle')

    def source_handle(handle):
        if handle in source_mapping:
            return str(source_mapping.get(handle) or '')
        return '' if isolated else handle

    for l in katmandakiler(msp, "LINE", katmanlar):
        handle = l.dxf.handle if hasattr(l.dxf, "handle") else ""
        s0 = (l.dxf.start.x, l.dxf.start.y)
        e0 = (l.dxf.end.x, l.dxf.end.y)

        if not all(math.isfinite(float(c)) for c in (*s0, *e0)):
            sonuc.bulgular.append(Bulgu(
                "KIRIS_KOORDINAT_GECERSIZ", "UYARI",
                "Sonlu olmayan koordinat içeren LINE kiriş analizi dışında bırakıldı.",
                handle=handle,
            ))
            continue

        s, e = yakala(s0), yakala(e0)
        s_yakalandi = math.dist(s, s0) > 1e-6
        e_yakalandi = math.dist(e, e0) > 1e-6

        if s_yakalandi or e_yakalandi:
            sonuc.yakalanan_uc_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KIRIS_UC_YAKALANDI",
                    "BILGI",
                    f"Kiriş ucu kolon merkezine yakalandı (s_fark={math.dist(s, s0):.2f}, e_fark={math.dist(e, e0):.2f})",
                    konum=s if s_yakalandi else e,
                    handle=handle,
                )
            )

        if math.dist(s, e) <= tol_uc:
            if duzelt:
                msp.delete_entity(l)
            sonuc.sifir_boy_silinen_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KIRIS_SIFIR_BOY",
                    "UYARI",
                    f"Sıfır boylu ({math.dist(s, e):.2f} <= {tol_uc}) kiriş çizgisi elendi",
                    konum=s,
                    handle=handle,
                )
            )
            continue

        orta = ((s[0] + e[0]) / 2.0, (s[1] + e[1]) / 2.0)
        gx, gy = _hucre(orta, cizgi_boyut)
        cakisik = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for ms, me, existing in gorulen_izgara.get((gx + dx, gy + dy), ()):
                    d_duz = math.dist(s, ms) + math.dist(e, me)
                    d_ters = math.dist(s, me) + math.dist(e, ms)
                    if min(d_duz, d_ters) <= tol_cakisma * 2:
                        cakisik = True
                        original_handle = source_handle(handle)
                        cizgi_handle[existing].append(original_handle)
                        cizgi_analiz_handle[existing].append(handle)
                        break
                if cakisik:
                    break
            if cakisik:
                break

        if cakisik:
            if duzelt:
                msp.delete_entity(l)
            sonuc.cakisik_silinen_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KIRIS_CAKISIK",
                    "BILGI",
                    "Çakışık kiriş çizgisi elendi",
                    konum=s,
                    handle=handle,
                )
            )
            continue

        gorulen_izgara.setdefault((gx, gy), []).append((s, e, len(cizgiler)))

        aci = cizgi_acisi(s, e)
        yatay_fark = min(abs(aci - 0), abs(aci - 180))
        dusey_fark = abs(aci - 90)
        if yatay_fark > 1.0 and dusey_fark > 1.0:
            sonuc.egik_kiris_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KIRIS_EGIK",
                    "BILGI",
                    f"Eğik / açılı kiriş çizgisi ({aci:.1f}°)",
                    konum=s,
                    handle=handle,
                )
            )

        if duzelt and (s_yakalandi or e_yakalandi):
            l.dxf.start = (s[0], s[1], 0)
            l.dxf.end = (e[0], e[1], 0)

        cizgiler.append((s, e))
        cizgi_handle.append([source_handle(handle)])
        cizgi_analiz_handle.append([handle])

    # --- Kapalı 4 Köşeli LWPOLYLINE Kirişler ---
    poly_eksenler = []
    poly_handle = []
    poly_analiz_handle = []
    poly_geometrileri = []
    for pl in katmandakiler(msp, "LWPOLYLINE", katmanlar):
        geometry = _kapali_dikdortgen_poliline_ekseni(pl)
        if geometry is None:
            # Retain a traceable warning for four-or-more point outlines that
            # resemble a beam-width envelope but fail the closed-rectangle
            # check; do not turn their bbox into a beam axis or section.
            try:
                raw = [(float(point[0]), float(point[1])) for point in pl.get_points("xy")]
                if len(raw) >= 4 and all(math.isfinite(value) for point in raw for value in point):
                    xs, ys = [point[0] for point in raw], [point[1] for point in raw]
                    short = min(max(xs) - min(xs), max(ys) - min(ys))
                    long = max(max(xs) - min(xs), max(ys) - min(ys))
                    if ayar.kiris_en_min <= short <= ayar.kiris_en_max and long > short:
                        sonuc.bulgular.append(Bulgu(
                            "KIRIS_POLILINE_GEOMETRI_DESTEKLENMIYOR", "UYARI",
                            "Polyline kapalı, düz kenarlı dikdörtgen olarak doğrulanamadı; kiriş adayı üretilmedi.",
                            handle=source_handle(pl.dxf.handle),
                            detay={"analiz_handle": pl.dxf.handle, "kapali": bool(pl.closed)},
                        ))
            except (ArithmeticError, TypeError, ValueError, AttributeError, IndexError):
                pass
            continue
        kisa, uzun = geometry["genislik_ham"], geometry["uzunluk_ham"]
        if ayar.kiris_en_min <= kisa <= ayar.kiris_en_max and uzun > kisa:
            p, q = geometry["eksen"]
            p, q = yakala(p), yakala(q)
            poly_eksenler.append((p, q))
            poly_handle.append(source_handle(pl.dxf.handle))
            poly_analiz_handle.append(pl.dxf.handle)
            poly_geometrileri.append(geometry)

    sonuc.cizgiler = cizgiler

    eksenler, kaynaklar, kalan, eslesen, analiz_kaynaklari = _parcalari_ve_ciftleri_bul(
        cizgiler, cizgi_handle, ayar, merkezler, cizgi_analiz_handle
    )
    # Closed, repeatedly grid-labelled source cycles are drafting symbols,
    # not beam axes. This classification uses source topology and text
    # context, never a short-length or aspect-ratio cutoff. Ambiguous cycles
    # remain in the existing beam candidate path.
    symbol_cycles = _kapali_aks_sembolu_cevrimleri(
        kaynak_doc if kaynak_doc is not None else doc, katmanlar, analiz_bolgesi
    )
    open_symbol_motifs = _tekrarlanan_acik_cizim_sembolleri(
        kaynak_doc if kaynak_doc is not None else doc, katmanlar, analiz_bolgesi,
        merkezler=merkezler, tol_uc=tol_uc,
    )
    symbol_candidates = []
    kept_axes, kept_sources, kept_analysis_sources = [], [], []
    excluded_analysis_handles = set()
    for axis, source_handles, analysis_handles in zip(eksenler, kaynaklar, analiz_kaynaklari):
        evidence = _kaynak_cift_aks_sembolu(
            source_handles, symbol_cycles, axis, merkezler, tol_uc
        )
        if evidence is None:
            kept_axes.append(axis)
            kept_sources.append(source_handles)
            kept_analysis_sources.append(analysis_handles)
            continue
        symbol_candidates.append({
            "geometri": axis,
            "kaynak_handle": source_handles,
            "analiz_handle": analysis_handles,
            "kaynak_handle_guveni": "DOGRULANDI" if all(source_handles) else "BELIRSIZ",
            "guven": "BELIRSIZ",
            "geometri_turu": "KAPALI_AKS_BALONU_CEVRIMI",
            "geometri_noktalari": evidence["cevrim_wcs_noktalari"],
            "kaynak_topoloji_kaniti": evidence,
            "kanitlar": {
                "geometri": {
                    "durum": "KAPALI_AKS_SEMBOLU",
                    "kaynak_handlelar": list(source_handles),
                    "gerekce": "Kaynak LINE çifti tekrarlanan aks etiketi taşıyan kapalı sembol çevriminin parçası; kiriş sınıflandırılmadı.",
                },
                "kaynak_etiket": {
                    "durum": "UYGULANMAZ_SEMBOL_CEVRIMI",
                    "gerekce": "Aks etiketi kiriş etiketi olarak kullanılmadı.",
                    "ikinci_asama": {"durum": "UYGULANMAZ_SEMBOL_CEVRIMI", "oneriler": []},
                },
                "kesit_notu": {"durum": "UYGULANMAZ", "gerekce": "Kiriş adayı olarak sınıflandırılmadı."},
                "fiziksel_kiris_dogrulandi": False,
            },
        })
        excluded_analysis_handles.update(str(handle) for handle in analysis_handles if handle)
    eksenler, kaynaklar, analiz_kaynaklari = kept_axes, kept_sources, kept_analysis_sources
    eslesen = max(0, eslesen - len(excluded_analysis_handles))
    tum_eksenler = eksenler + poly_eksenler
    sonuc.eslesen_cizgi_sayisi = eslesen

    if duzelt:
        uretilenleri_temizle(msp, etiket=ISARET_KIRIS_EKSEN)
        appid_tanimla(doc)

    if duzelt and EKSEN_KATMAN not in doc.layers:
        doc.layers.add(EKSEN_KATMAN, color=2)

    nihai = []
    for index, (p, q) in enumerate(tum_eksenler):
        # Closed-outline axes are derived from the measured rectangle itself.
        # The legacy extension helper is axis-aligned and would distort an
        # oblique polygon's WCS axis.
        if index < len(kaynaklar):
            p, q = eksen_uzat(p, q, merkezler, ayar.yuz_max, ayar.tol_eksen, ayar.tol_uc)
        if eksen_uret and duzelt:
            line = msp.add_line(p, q, dxfattribs={"layer": EKSEN_KATMAN})
            isaretle(line, ISARET_KIRIS_EKSEN)
        nihai.append((p, q))
        beam_sources = kaynaklar[index] if index < len(kaynaklar) else [poly_handle[index-len(kaynaklar)]]
        beam_analysis = analiz_kaynaklari[index] if index < len(analiz_kaynaklari) else [poly_analiz_handle[index-len(kaynaklar)]]
        source_ok = bool(beam_sources) and all(bool(h) for h in beam_sources)
        open_motif = open_symbol_motifs.get(tuple(sorted(str(handle) for handle in beam_sources if handle)))
        aday = {'geometri': (p, q), 'kaynak_handle': beam_sources,
                'analiz_handle': beam_analysis,
                'kaynak_handle_guveni': 'DOGRULANDI' if source_ok else 'BELIRSIZ',
                'guven': 'GEOMETRIK' if index < len(kaynaklar) and open_motif is None else 'BELIRSIZ'}
        if open_motif is not None:
            aday.update({
                'geometri_turu': 'TEKRAR_EDEN_ACIK_CEVRIM_ADAYI',
                'kaynak_topoloji_kaniti': open_motif,
                'siniflandirma_belirsizlik_gerekcesi': open_motif['gerekce'],
            })
        if index >= len(kaynaklar):
            geometry = poly_geometrileri[index-len(kaynaklar)]
            aday.update({
                'geometri_turu': 'KAPALI_DIKDORTGEN_POLILINE',
                'geometri_guveni': 'GEOMETRIK_DIKDORTGEN',
                'fiziksel_tur': 'BELIRSIZ',
                'olcu_birimi': 'HAM_CAD_BIRIMI',
                'kesit_olculeri_ham': [geometry['genislik_ham'], geometry['uzunluk_ham']],
                'donus_acisi_derece': geometry['donus_acisi_derece'],
                'geometri_noktalari': geometry['geometri_noktalari'],
            })
        (sonuc.guvenilir_adaylar if aday['guven'] == 'GEOMETRIK' else sonuc.belirsiz_adaylar).append(aday)
        if open_motif is not None:
            sonuc.bulgular.append(Bulgu(
                'KIRIS_TEKRAR_EDEN_ACIK_CEVRIM_BELIRSIZ', 'UYARI',
                'Tekrarlanan açık kaynak çizim topolojisi nedeniyle aday kesin geometrik kiriş olarak sunulmadı; geometri ve handlelar korundu.',
                konum=p, handle=beam_sources[0] if beam_sources else '',
                detay={'kaynak_handleleri': beam_sources, 'topoloji_kaniti': open_motif},
            ))
        if not source_ok:
            sonuc.bulgular.append(Bulgu('KAYNAK_HANDLE_BELIRSIZ', 'UYARI', 'Kiriş adayı kaynak handle ile güvenilir biçimde eşleştirilemedi.', konum=p, detay={'analiz_handle':beam_analysis}))
        if index >= len(kaynaklar):
            sonuc.bulgular.append(Bulgu('KIRIS_POLIGON_BELIRSIZ', 'UYARI', 'Poligonun kiriş olduğu doğrulanamadı; aday olarak korundu.', konum=p, handle=poly_handle[index-len(kaynaklar)]))

    sonuc.eksenler = nihai
    tek = [(p,q) for p,q,_ in kalan]
    sonuc.tek_cizgiler = tek
    sonuc.nihai_kirisler = nihai + tek
    for p,q,indices in kalan:
        hs = [h for i in indices for h in cizgi_handle[i]]
        ahs = [h for i in indices for h in cizgi_analiz_handle[i]]
        source_ok = bool(hs) and all(bool(h) for h in hs)
        sonuc.belirsiz_adaylar.append({'geometri': (p,q), 'kaynak_handle': hs,
                                       'analiz_handle':ahs,
                                       'kaynak_handle_guveni':'DOGRULANDI' if source_ok else 'BELIRSIZ',
                                       'guven': 'BELIRSIZ'})
        if not source_ok:
            sonuc.bulgular.append(Bulgu('KAYNAK_HANDLE_BELIRSIZ', 'UYARI', 'Kiriş adayı kaynak handle ile güvenilir biçimde eşleştirilemedi.', konum=p, detay={'analiz_handle':ahs}))
        sonuc.bulgular.append(Bulgu('KIRIS_TEK_CIZGI_BELIRSIZ', 'UYARI', 'Tek çizginin kiriş olduğu doğrulanamadı; aday olarak korundu.', konum=p, handle=hs[0] if hs else '', detay={'kaynak_handle': hs}))

    sonuc.aks_sembolleri.extend(symbol_candidates)
    for candidate in symbol_candidates:
        sonuc.bulgular.append(Bulgu(
            "KIRIS_KAPALI_AKS_SEMBOLU",
            "BILGI",
            "Kaynak LINE çifti etiketli kapalı aks-balonu çevriminin parçası; kiriş adayı olarak sunulmadı.",
            konum=candidate["geometri"][0],
            handle=(candidate.get("kaynak_handle") or [""])[0],
            detay={"kaynak_handleleri": candidate.get("kaynak_handle", []),
                   "cevrim_handleleri": candidate["kaynak_topoloji_kaniti"]["kaynak_handlelar"],
                   "aks_etiketi_handle": candidate["kaynak_topoloji_kaniti"]["aks_etiketi_handle"]},
        ))

    # Kolon / perde dışı uç kontrolü (O(1) uzamsal ızgara ile)
    perde_seg = _perde_segmentleri(msp, perde_katmanlari)
    kolon_disi = 0
    if merkez_izgara or perde_seg:
        for p, q in sonuc.nihai_kirisler:
            for n in (p, q):
                kolonda = bool(merkez_izgara) and _en_yakin_nokta(n, merkez_izgara, merkez_boyut, 1e-6) is not None
                perdede = any(_nokta_dogru_parcasi_mesafe(n, a, b) <= tol_uc for a, b in perde_seg)
                if not kolonda and not perdede:
                    kolon_disi += 1
    sonuc.kolon_disi_uc_sayisi = kolon_disi

    # Evidence layers are additive and do not alter the established candidate
    # lists, classifications, or counts.
    adaylar = sonuc.guvenilir_adaylar + sonuc.belirsiz_adaylar
    for candidate in adaylar:
        p, q = candidate["geometri"]
        topology = candidate.get('kaynak_topoloji_kaniti')
        candidate["kanitlar"] = {
            "geometri": {
                "durum": ("KAPALI_AKS_SEMBOLU" if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI"
                          else "TEKRAR_EDEN_ACIK_CEVRIM_TOPOLOJISI" if topology
                          else "GEOMETRIK_CIFT" if candidate.get("guven") == "GEOMETRIK" else "BELIRSIZ"),
                "kaynak_handlelar": list(candidate.get("kaynak_handle", [])),
                "gerekce": (
                    "Tekil LINE çifti tekrarlanan aks etiketi taşıyan kapalı sembol çevriminin kenarlarıdır; kiriş sınıflandırılmadı."
                    if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI" else
                    topology.get('gerekce', '') if topology else
                    "Mevcut paralellik, genişlik ve örtüşme eşleştirmesi; fiziksel kiriş doğrulaması değildir."
                    if candidate.get("guven") == "GEOMETRIK" else
                    "Mevcut geometri tek başına çift sınır kanıtı sağlamadı."
                ),
            },
            "kaynak_etiket": {"durum": "UYGULANMAZ_SEMBOL_CEVRIMI" if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI" else "BELIRSIZ",
                               "gerekce": "Kaynak çevrim içindeki tekrar eden aks etiketi beam etiketi olarak kullanılmadı." if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI" else "Seçili analiz bağlamında tekil kaynak KZ etiketi eşleşmesi doğrulanamadı; INSERT içi metinler eşleştirilmedi."},
            "kesit_notu": {"durum": "UYGULANMAZ" if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI" else "KONTROL_EDILEMEDI",
                           "gerekce": "Kiriş adayı olarak sınıflandırılmadı." if candidate.get("geometri_turu") == "KAPALI_AKS_BALONU_CEVRIMI" else "Tekil kaynak KZ etiketi ilişkisi kurulmadığı için kesit notu geometrik genişlikle karşılaştırılmadı."},
            "uc_destegi": _uc_destegi_kaniti(p, q, merkezler),
            "fiziksel_kiris_dogrulandi": False,
        }
    _kaynak_etiket_eslesmeleri(
        adaylar,
        kaynak_doc if kaynak_doc is not None else doc,
        set(katmanlar or []),
        analiz_bolgesi,
        analysis_unit=ayar.birim,
        olcek_modeli=getattr(ayar, "olcek_modeli", None),
    )

    if kolon_disi > 0:
        sonuc.bulgular.append(
            Bulgu(
                "KIRIS_KOLON_DISI_UC",
                "BILGI",
                f"{kolon_disi} kiriş ucu kolon merkezine bağlanmadı",
            )
        )

    return sonuc
