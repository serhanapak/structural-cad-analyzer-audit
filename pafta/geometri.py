"""Paylaşılan, dar kapsamlı geometri ölçüm yardımcıları."""

import math


def ortogonal_poligon_ozellikleri(noktalar, kapali=True):
    """Describe a simple straight-edged orthogonal polygon in its local frame.

    The returned dimensions describe raw CAD geometry only. They do not
    identify a physical structural element or establish a drawing unit.
    Curved, open, self-intersecting, non-orthogonal and degenerate contours
    are rejected rather than approximated by their bounding box.
    """
    if not kapali:
        return None
    try:
        points = [(float(point[0]), float(point[1])) for point in noktalar]
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if len(points) < 4 or not all(math.isfinite(value) for point in points for value in point):
        return None

    extent = max(
        max(point[0] for point in points) - min(point[0] for point in points),
        max(point[1] for point in points) - min(point[1] for point in points),
    )
    coordinate_scale = max(1.0, *(abs(value) for point in points for value in point))
    tolerance = max(extent * 1e-10, math.ulp(coordinate_scale) * 8)
    if extent <= tolerance:
        return None

    # Remove only repeated points and same-direction collinear vertices.
    normalized = []
    for point in points:
        if not normalized or math.dist(normalized[-1], point) > tolerance:
            normalized.append(point)
    if len(normalized) > 1 and math.dist(normalized[0], normalized[-1]) <= tolerance:
        normalized.pop()
    changed = True
    while changed and len(normalized) >= 3:
        changed = False
        for index, current in enumerate(normalized):
            previous = normalized[index - 1]
            following = normalized[(index + 1) % len(normalized)]
            incoming = (current[0] - previous[0], current[1] - previous[1])
            outgoing = (following[0] - current[0], following[1] - current[1])
            len_in, len_out = math.hypot(*incoming), math.hypot(*outgoing)
            if min(len_in, len_out) <= tolerance:
                return None
            cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
            dot = incoming[0] * outgoing[0] + incoming[1] * outgoing[1]
            if dot >= 0 and abs(cross) <= tolerance * (len_in + len_out):
                normalized.pop(index)
                changed = True
                break
    if len(normalized) < 4:
        return None

    # Use the first edge as a local axis; all other edges must be parallel or
    # perpendicular to it. This accepts rotated orthogonal contours without
    # treating an axis-aligned bounding box as their section dimensions.
    first = (normalized[1][0] - normalized[0][0], normalized[1][1] - normalized[0][1])
    first_length = math.hypot(*first)
    if first_length <= tolerance:
        return None
    u = (first[0] / first_length, first[1] / first_length)
    v = (-u[1], u[0])
    origin = normalized[0]
    local = [
        ((point[0] - origin[0]) * u[0] + (point[1] - origin[1]) * u[1],
         (point[0] - origin[0]) * v[0] + (point[1] - origin[1]) * v[1])
        for point in normalized
    ]
    edges = []
    for index, point in enumerate(local):
        following = local[(index + 1) % len(local)]
        dx, dy = following[0] - point[0], following[1] - point[1]
        length = math.hypot(dx, dy)
        if length <= tolerance:
            return None
        if min(abs(dy), abs(dx)) > length * 1e-9:
            return None
        edges.append((point, following))
    for index, current in enumerate(local):
        previous, following = local[index - 1], local[(index + 1) % len(local)]
        incoming = (current[0] - previous[0], current[1] - previous[1])
        outgoing = (following[0] - current[0], following[1] - current[1])
        cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
        dot = incoming[0] * outgoing[0] + incoming[1] * outgoing[1]
        if abs(cross) <= tolerance * (math.hypot(*incoming) + math.hypot(*outgoing)) and dot < 0:
            return None

    # A simple polygon cannot have intersections between non-adjacent edges.
    # In the local orthogonal frame this axis-aligned segment check is exact
    # to the scale-relative floating-point tolerance above.
    def intersects(a, b, c, d):
        ax, ay = a; bx, by = b; cx, cy = c; dx, dy = d
        if abs(ay - by) <= tolerance and abs(cy - dy) <= tolerance:
            return abs(ay - cy) <= tolerance and max(min(ax, bx), min(cx, dx)) <= min(max(ax, bx), max(cx, dx)) + tolerance
        if abs(ax - bx) <= tolerance and abs(cx - dx) <= tolerance:
            return abs(ax - cx) <= tolerance and max(min(ay, by), min(cy, dy)) <= min(max(ay, by), max(cy, dy)) + tolerance
        if abs(ay - by) <= tolerance:
            return min(ax, bx) - tolerance <= cx <= max(ax, bx) + tolerance and min(cy, dy) - tolerance <= ay <= max(cy, dy) + tolerance
        return min(cx, dx) - tolerance <= ax <= max(cx, dx) + tolerance and min(ay, by) - tolerance <= cy <= max(ay, by) + tolerance

    count = len(edges)
    for i in range(count):
        for j in range(i + 1, count):
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            if intersects(*edges[i], *edges[j]):
                return None

    signed_twice_area = sum(
        local[i][0] * local[(i + 1) % count][1]
        - local[(i + 1) % count][0] * local[i][1]
        for i in range(count)
    )
    area = abs(signed_twice_area) / 2
    if not math.isfinite(area) or area <= tolerance * tolerance:
        return None
    orientation = 1 if signed_twice_area > 0 else -1
    reflex = 0
    interior_angles = []
    for index, current in enumerate(local):
        previous, following = local[index - 1], local[(index + 1) % count]
        incoming = (current[0] - previous[0], current[1] - previous[1])
        outgoing = (following[0] - current[0], following[1] - current[1])
        cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
        if orientation * cross < -tolerance * (math.hypot(*incoming) + math.hypot(*outgoing)):
            reflex += 1
            interior_angles.append(270.0)
        else:
            interior_angles.append(90.0)

    def distinct_axis_values(axis):
        values = sorted(point[axis] for point in local)
        unique = []
        for value in values:
            if not unique or value - unique[-1] > tolerance:
                unique.append(value)
        return unique

    u_values, v_values = distinct_axis_values(0), distinct_axis_values(1)
    if len(u_values) < 2 or len(v_values) < 2:
        return None
    slab_interval_counts = []
    slab_profiles = []
    for lower, upper in zip(v_values, v_values[1:]):
        if upper - lower <= tolerance:
            continue
        y = (lower + upper) / 2
        crossings = []
        for (x1, y1), (x2, y2) in edges:
            if (y1 <= y < y2) or (y2 <= y < y1):
                crossings.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        crossings.sort()
        if len(crossings) % 2:
            return None
        intervals = [(crossings[i], crossings[i + 1]) for i in range(0, len(crossings), 2)]
        if any(end - start <= tolerance for start, end in intervals):
            return None
        slab_interval_counts.append(len(intervals))
        slab_profiles.append((lower, upper, tuple(end - start for start, end in intervals)))
    if not slab_interval_counts:
        return None

    if reflex == 0 and count == 4:
        shape = "DIKDORTGEN"
    elif reflex == 1 and count == 6:
        shape = "L"
    elif reflex == 2 and max(slab_interval_counts) == 2:
        shape = "U"
    elif reflex == 2 and max(slab_interval_counts) == 1:
        widths = [profile[2][0] for profile in slab_profiles]
        levels = []
        for width in widths:
            if not levels or abs(width - levels[-1]) > tolerance:
                levels.append(width)
        # A T-like orthogonal outline has one wide flange band and one narrow
        # stem band. Other two-reflex profiles remain generic compound shapes.
        widest = max(widths)
        wide_indices = [index for index, width in enumerate(widths) if abs(width - widest) <= tolerance]
        if len(levels) == 2 and (wide_indices == list(range(len(wide_indices))) or wide_indices == list(range(len(widths) - len(wide_indices), len(widths)))):
            shape = "T"
        else:
            shape = "BILESIK"
    else:
        shape = "BILESIK"

    u_gaps = [b - a for a, b in zip(u_values, u_values[1:])]
    v_gaps = [b - a for a, b in zip(v_values, v_values[1:])]
    u_span, v_span = u_values[-1] - u_values[0], v_values[-1] - v_values[0]
    if v_span > u_span + tolerance:
        major_axis = v
        angle_confidence = "KESIN_GEOMETRI"
    elif u_span > v_span + tolerance:
        major_axis = u
        angle_confidence = "KESIN_GEOMETRI"
    else:
        major_axis = u
        angle_confidence = "YON_BELIRSIZ"
    arm_thicknesses = None
    arm_thickness_confidence = "BELIRSIZ"
    if shape == "L" and len(u_gaps) == 2 and len(v_gaps) == 2:
        arm_thicknesses = (min(u_gaps), min(v_gaps))
        arm_thickness_confidence = "KESIN_GEOMETRI"
    elif shape == "U" and all(count in (1, 2) for count in slab_interval_counts):
        one_indices = [index for index, count in enumerate(slab_interval_counts) if count == 1]
        two_indices = [index for index, count in enumerate(slab_interval_counts) if count == 2]
        if one_indices and two_indices and (
            one_indices == list(range(len(one_indices)))
            or one_indices == list(range(len(slab_interval_counts) - len(one_indices), len(slab_interval_counts)))
        ) and two_indices == list(range(min(two_indices), max(two_indices) + 1)):
            left_right = slab_profiles[two_indices[0]][2]
            base = sum(slab_profiles[index][1] - slab_profiles[index][0] for index in one_indices)
            arm_thicknesses = (left_right[0], left_right[1], base)
            arm_thickness_confidence = "KESIN_GEOMETRI"
    elif shape == "T":
        widest = max(profile[2][0] for profile in slab_profiles)
        wide_thickness = sum(
            profile[1] - profile[0]
            for profile in slab_profiles
            if abs(profile[2][0] - widest) <= tolerance
        )
        stem_width = min(profile[2][0] for profile in slab_profiles)
        arm_thicknesses = (stem_width, wide_thickness)
        arm_thickness_confidence = "KESIN_GEOMETRI"

    return {
        "sekil": shape,
        "koseler": tuple(normalized),
        "yerel_boyutlar": (u_values[-1] - u_values[0], v_values[-1] - v_values[0]),
        "alan": area,
        "cevre": sum(math.dist(local[i], local[(i + 1) % count]) for i in range(count)),
        "icbukey_kose_sayisi": reflex,
        "ic_acilar_derece": tuple(interior_angles),
        "donus_acisi_derece": math.degrees(math.atan2(major_axis[1], major_axis[0])) % 180.0,
        "donus_acisi_guveni": angle_confidence,
        "kol_kalinliklari": arm_thicknesses,
        "kol_kalinlik_guveni": arm_thickness_confidence,
        "olcu_guveni": "GEOMETRI_KESIN",
        "geometri_aciklamasi": "Kapalı, düz kenarlı, basit ortogonal sınır; değerler ham çizim birimindedir",
    }


def dikdortgen_koselerini_normalize_et(polyline):
    """Gereksiz doğrusal köşeleri ayıklayıp doğrulanmış dört köşeyi döndür.

    Açık, eğri, sonlu olmayan, dörtgene indirgenemeyen veya dikdörtgen olmayan
    sınırlar için ``None`` döner. Yalnız art arda yinelenen noktalar ve aynı
    yönde doğrusal ara köşeler kaldırılır.
    """
    if not polyline.closed:
        return None

    vertices = list(polyline.get_points("xyb"))
    if any(
        not all(math.isfinite(float(value)) for value in point[:3])
        or abs(float(point[2])) > 1e-12
        for point in vertices
    ):
        return None

    points = [(float(point[0]), float(point[1])) for point in vertices]
    if len(points) < 4:
        return None

    extent = max(
        max(point[0] for point in points) - min(point[0] for point in points),
        max(point[1] for point in points) - min(point[1] for point in points),
        1.0,
    )
    duplicate_tolerance = extent * 1e-12

    # Bazı DXF üreticileri kapanış noktasını veya doğru kenardaki ara
    # köşeleri saklar. Yalnız bu gösterim fazlalıklarını sadeleştir.
    normalized = []
    for point in points:
        if not normalized or math.dist(normalized[-1], point) > duplicate_tolerance:
            normalized.append(point)
    if len(normalized) > 1 and math.dist(normalized[0], normalized[-1]) <= duplicate_tolerance:
        normalized.pop()
    points = normalized

    changed = True
    while changed and len(points) > 3:
        changed = False
        for index in range(len(points)):
            previous = points[index - 1]
            current = points[index]
            following = points[(index + 1) % len(points)]
            incoming = (current[0] - previous[0], current[1] - previous[1])
            outgoing = (following[0] - current[0], following[1] - current[1])
            incoming_length = math.hypot(*incoming)
            outgoing_length = math.hypot(*outgoing)
            if min(incoming_length, outgoing_length) <= duplicate_tolerance:
                points.pop(index)
                changed = True
                break
            cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
            dot = incoming[0] * outgoing[0] + incoming[1] * outgoing[1]
            if dot >= 0 and abs(cross) <= incoming_length * outgoing_length * 1e-12:
                points.pop(index)
                changed = True
                break
    if len(points) != 4:
        return None

    edges = [
        (
            points[(index + 1) % 4][0] - points[index][0],
            points[(index + 1) % 4][1] - points[index][1],
        )
        for index in range(4)
    ]
    lengths = [math.hypot(*edge) for edge in edges]
    scale = max(lengths)
    if scale == 0 or min(lengths) <= scale * 1e-12:
        return None

    # Karşılıklı kenarlar eşit ve zıt yönlü olmalıdır.
    vector_tolerance = scale * 1e-9
    for first, opposite in ((edges[0], edges[2]), (edges[1], edges[3])):
        if math.hypot(first[0] + opposite[0], first[1] + opposite[1]) > vector_tolerance:
            return None

    # Komşu kenarlar dik olmalıdır.
    dot = edges[0][0] * edges[1][0] + edges[0][1] * edges[1][1]
    if abs(dot) > lengths[0] * lengths[1] * 1e-9:
        return None

    return tuple(points)


def dikdortgen_kenar_olculeri(polyline):
    """Doğrulanmış, kapalı dikdörtgenin kısa ve uzun kenarını döndür.

    Dikdörtgen olmayan, açık, eğri veya geçersiz sınırlar için ``None`` döner;
    böylece çevreleyen kutu doğrulanmış kesit ölçüsü sanılmaz.
    """
    points = dikdortgen_koselerini_normalize_et(polyline)
    if points is None:
        return None

    lengths = [
        math.dist(points[index], points[(index + 1) % 4])
        for index in range(4)
    ]
    side_a = (lengths[0] + lengths[2]) / 2.0
    side_b = (lengths[1] + lengths[3]) / 2.0
    return (min(side_a, side_b), max(side_a, side_b))
