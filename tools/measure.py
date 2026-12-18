#!/usr/bin/env python3
"""Numeric measurement of a part off its STEP.

    uv run tools/measure.py models/part/part.stl [--json]

A preview shows that the part looks like what was intended; measuring answers whether
the dimensions match. A render looks right even when the geometry is wrong, so the
check goes by numbers first and by eye afterwards.

Holes, bosses, fillets and rounds are told apart by their cylindrical faces: a concave
surface (material on the outside) is a hole, a convex one is a boss, and a partial wrap
means it is not a circle but a rounded corner.
"""
import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

from build123d import Vector, import_step

from forge import find_step

# OCP is the geometry kernel of build123d itself, so there is no point declaring it as
# a separate dependency: without it build123d does not import. build123d gives the
# radius too (Face.radius), but the axis of a cylinder only comes from here.
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_SurfaceType

FULL_WRAP = math.tau - 1e-6  # radians, allowing for STEP rounding


def _through(solids, centre, direction, radial, radius, length):
    """Sample material just beyond both ends of the trimmed bore."""
    # Keep the axial step small enough to catch thin floors. At this depth a
    # 118° drill point narrows by tan(59°) * epsilon. Sampling just half an
    # epsilon in from the wall catches both the taper and narrow shoulders.
    epsilon = min(1e-4, radius / 1000, length / 1000)
    tangent = direction.cross(radial)
    for sign in (-1, 1):
        end = centre + direction * (sign * (length / 2 + epsilon))
        for side in (radial, -radial, tangent, -tangent):
            for distance in (radius * 0.75, radius - epsilon / 2):
                point = end + side * distance
                if any(body.is_inside(point, tolerance=epsilon / 10) for body in solids):
                    return False
    return True


def cylinders(shape, solids) -> list[dict]:
    """Breakdown of the cylindrical faces: what each one is, how big, and where."""
    found = []
    # STEP may also contain standalone reference surfaces. Keep the shape's
    # face order and count shared faces only once.
    solid_faces = {face for body in solids for face in body.faces()}
    for face in shape.faces():
        if face not in solid_faces:
            continue
        adaptor = BRepAdaptor_Surface(face.wrapped)
        if adaptor.GetType() != GeomAbs_SurfaceType.GeomAbs_Cylinder:
            continue
        cyl = adaptor.Cylinder()
        radius = cyl.Radius()
        origin = Vector(cyl.Axis().Location())
        direction = Vector(cyl.Axis().Direction())

        # V measures distance along the cylinder axis, even after rotation.
        # The supporting cylinder's origin may lie well outside the trimmed face.
        low, high = adaptor.FirstVParameter(), adaptor.LastVParameter()
        length = high - low
        if length <= 0 or radius <= 0:
            continue
        centre = origin + direction * ((low + high) / 2)
        offset = face.position_at(0.5, 0.5) - centre
        radial = (offset - direction * offset.dot(direction)).normalized()

        # A bore's outward face normal points towards its axis. This also
        # distinguishes the two sides of a wall thinner than a material probe.
        concave = face.normal_at(0.5, 0.5).dot(radial) < 0
        wrap = adaptor.LastUParameter() - adaptor.FirstUParameter()
        if wrap >= FULL_WRAP:
            kind = "hole" if concave else "boss"
        else:
            kind = "fillet" if concave else "round"

        # Keep the dominant coordinate for JSON compatibility. Canonicalize
        # the sign so parallel axes with opposite STEP directions group together.
        vector = [round(v, 9) for v in direction]
        dominant, component = max(zip("XYZ", vector), key=lambda pair: abs(pair[1]))
        sign = 1 if component >= 0 else -1
        found.append({
            "kind": kind,
            "diameter": round(radius * 2, 3),
            "radius": round(radius, 3),
            "length": round(length, 3),
            "axis": dominant,
            "axis_direction": [v * sign + 0.0 for v in vector],
            "through": kind == "hole" and _through(solids, centre, direction, radial, radius, length),
            "centre": [round(v, 3) + 0.0 for v in centre],
        })
    return found


def group(items: list[dict]) -> list[dict]:
    """Identical features collapse into one entry with a count."""
    buckets: dict[tuple, list[dict]] = defaultdict(list)
    for item in items:
        buckets[(item["kind"], item["diameter"], item["length"],
                 tuple(item["axis_direction"]), item["through"])].append(item)
    out = []
    for items_ in buckets.values():
        head = dict(items_[0])
        head["count"] = len(items_)
        head["centres"] = [i["centre"] for i in items_]
        head.pop("centre")
        out.append(head)
    return sorted(out, key=lambda i: (i["kind"], -i["diameter"]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("model", type=Path, help="the part's STEP or STL (the STEP is found "
                                             "on its own)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    if not args.model.exists():
        sys.exit(f"no such file: {args.model}")

    step = find_step(args.model)
    if step is None:
        sys.exit("measuring runs off the STEP — a mesh has neither faces nor hole axes, "
                 f"and no STEP was found next to {args.model.name}")

    try:
        shape = import_step(str(step))
    except Exception as exc:
        sys.exit(f"could not read {step}: {exc}")

    solids = shape.solids()
    if not solids:
        sys.exit("there is not a single solid in the file")

    bbox = shape.bounding_box()
    faces = shape.faces()
    types = defaultdict(int)
    for face in faces:
        types[str(face.geom_type).removeprefix("GeomType.")] += 1

    items = group(cylinders(shape, solids))

    if args.json:
        print(json.dumps({
            "file": str(step),
            "size": [round(bbox.size.X, 3), round(bbox.size.Y, 3), round(bbox.size.Z, 3)],
            "volume": round(shape.volume, 1),
            "solids": len(solids),
            "faces": len(faces),
            "face_types": dict(types),
            "features": items,
        }, ensure_ascii=False, indent=2))
        return

    print(f"file       {step}")
    print(f"size       {bbox.size.X:.2f} x {bbox.size.Y:.2f} x {bbox.size.Z:.2f} mm")
    print(f"volume     {shape.volume / 1000:.2f} cm³")
    print(f"solids     {len(solids)}")
    print(f"faces      {len(faces)}  ({', '.join(f'{k.lower()} {v}' for k, v in sorted(types.items()))})")

    if not items:
        print("\nno cylindrical features found")
        return

    print("\nFeatures:")
    for item in items:
        count = f"{item['count']} × " if item["count"] > 1 else ""
        vector = item["axis_direction"]
        oblique = sum(v != 0 for v in vector) > 1
        axis = item["axis"]
        if oblique:
            axis = "oblique (" + ", ".join(f"{v:.6g}" for v in vector) + ")"
        if item["kind"] in ("hole", "boss"):
            size = f"Ø{item['diameter']:.2f}"
            depth = "through" if item["through"] else f"depth {item['length']:.2f}"
            # Show all three coordinates when no coordinate axis can be omitted.
            across = [i for i, name in enumerate("XYZ") if oblique or name != axis]
            where = "; ".join(
                "(" + ", ".join(f"{c[i]:g}" for i in across) + ")"
                for c in item["centres"][:6]
            )
            more = " …" if len(item["centres"]) > 6 else ""
            labels = "".join("XYZ"[i] for i in across)
            print(f"  {count}{item['kind']} {size}, {depth}, axis {axis}")
            print(f"      centres ({labels}): {where}{more}")
        else:
            print(f"  {count}{item['kind']} R{item['radius']:.2f}, length {item['length']:.2f}, axis {axis}")


if __name__ == "__main__":
    main()
