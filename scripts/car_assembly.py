#!/usr/bin/env python3
"""Assembled car preview and GLOBALB wheel-fitment research for NFS HP2 PS2.

v0.12.1 adds an adaptive high-performance preview and keeps the verified wheel-fitment editor on top of the assembled-car
preview. It combines one body LOD with decoded accessory components and
instantiates the tire/brake meshes at the four wheel records stored in GLOBALB.

Coordinate convention established from the shipped records:
    X = front/rear (positive is front)
    Y = left/right (positive is vehicle left)
    Z = up/down

Each wheel record begins at GLOBALB car-record offsets 0x120, 0x140, 0x160,
and 0x180. The first five values are position XYZ, radius, and half width. The
next word is the wheel index (0..3). The final two floats are preserved as
unknown values until runtime tests identify their exact purpose.
"""
from __future__ import annotations

import math
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ea_comp_lzc import decompress_lzc_bytes
from hp2_mesh import HP2Model, ModelLibrary, Vec3

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except Exception:  # pragma: no cover
    tk = None
    ttk = None
    messagebox = None

WHEEL_RECORD_OFFSETS = (0x120, 0x140, 0x160, 0x180)
WHEEL_LABELS = ("Front left", "Front right", "Rear right", "Rear left")


@dataclass(frozen=True)
class WheelFitment:
    label: str
    record_relative_offset: int
    absolute_offset: int
    x: float
    y: float
    z: float
    radius: float
    half_width: float
    wheel_index: int
    unknown_side_value: float
    unknown_last_value: float

    @property
    def position(self) -> Vec3:
        return (self.x, self.y, self.z)

    @property
    def full_width(self) -> float:
        return self.half_width * 2.0

    @property
    def axle(self) -> str:
        return "Front" if self.label.startswith("Front") else "Rear"

    @property
    def side(self) -> str:
        return "Left" if self.label.endswith("left") else "Right"


@dataclass(frozen=True)
class AssemblyInstance:
    name: str
    category: str
    model: HP2Model
    translation: Vec3 = (0.0, 0.0, 0.0)
    visible_by_default: bool = True
    wheel_label: str = ""


@dataclass
class AssemblyScene:
    instances: List[AssemblyInstance]
    wheels: List[WheelFitment]
    body_lods: Dict[str, HP2Model]
    selected_body_lod: str = "A"
    warnings: List[str] = field(default_factory=list)

    @property
    def world_bounds(self) -> Tuple[Vec3, Vec3]:
        points: List[Vec3] = []
        for instance in self.instances:
            tx, ty, tz = instance.translation
            points.append((instance.model.bbox_min[0] + tx, instance.model.bbox_min[1] + ty, instance.model.bbox_min[2] + tz))
            points.append((instance.model.bbox_max[0] + tx, instance.model.bbox_max[1] + ty, instance.model.bbox_max[2] + tz))
        for wheel in self.wheels:
            points.extend([
                (wheel.x - wheel.radius, wheel.y - wheel.half_width, wheel.z - wheel.radius),
                (wheel.x + wheel.radius, wheel.y + wheel.half_width, wheel.z + wheel.radius),
            ])
        if not points:
            return ((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0))
        return (
            (min(p[0] for p in points), min(p[1] for p in points), min(p[2] for p in points)),
            (max(p[0] for p in points), max(p[1] for p in points), max(p[2] for p in points)),
        )


def parse_globalb_wheels(data: bytes, car_record_offset: int) -> List[WheelFitment]:
    """Read the four 0x20-byte wheel records from one GLOBALB car record."""
    wheels: List[WheelFitment] = []
    for label, relative in zip(WHEEL_LABELS, WHEEL_RECORD_OFFSETS):
        absolute = car_record_offset + relative
        if absolute + 0x20 > len(data):
            raise ValueError(f"GLOBALB wheel record at 0x{absolute:X} extends beyond the file.")
        x, y, z, radius, half_width = struct.unpack_from("<5f", data, absolute)
        wheel_index = struct.unpack_from("<I", data, absolute + 0x14)[0]
        unknown_side, unknown_last = struct.unpack_from("<2f", data, absolute + 0x18)
        values = (x, y, z, radius, half_width, unknown_side, unknown_last)
        if any(not math.isfinite(value) for value in values):
            raise ValueError(f"GLOBALB wheel record {label} contains a non-finite value.")
        if radius <= 0.0 or radius > 5.0 or half_width <= 0.0 or half_width > 5.0:
            raise ValueError(
                f"GLOBALB wheel record {label} has implausible dimensions "
                f"(radius={radius:g}, half-width={half_width:g})."
            )
        wheels.append(WheelFitment(
            label=label,
            record_relative_offset=relative,
            absolute_offset=absolute,
            x=x,
            y=y,
            z=z,
            radius=radius,
            half_width=half_width,
            wheel_index=wheel_index,
            unknown_side_value=unknown_side,
            unknown_last_value=unknown_last,
        ))
    return wheels


def load_globalb_wheels(path: Path, car_record_offset: int) -> List[WheelFitment]:
    raw = path.read_bytes()
    data = decompress_lzc_bytes(raw) if path.suffix.upper() == ".LZC" else raw
    return parse_globalb_wheels(data, car_record_offset)


def validate_wheel_fitments(wheels: Sequence[WheelFitment]) -> None:
    """Validate editable wheel fields before writing them into GLOBALB."""
    if len(wheels) != 4:
        raise ValueError(f"Expected four wheel records, received {len(wheels)}.")
    expected_offsets = list(WHEEL_RECORD_OFFSETS)
    actual_offsets = [wheel.record_relative_offset for wheel in wheels]
    if actual_offsets != expected_offsets:
        raise ValueError(
            "Wheel records are not in the expected FL, FR, RR, RL order "
            f"({actual_offsets!r})."
        )
    for wheel in wheels:
        values = (wheel.x, wheel.y, wheel.z, wheel.radius, wheel.half_width)
        if any(not math.isfinite(value) for value in values):
            raise ValueError(f"{wheel.label} contains a non-finite value.")
        if not -10.0 <= wheel.x <= 10.0:
            raise ValueError(f"{wheel.label} X position is outside the safe editor range (-10 to 10).")
        if not -10.0 <= wheel.y <= 10.0:
            raise ValueError(f"{wheel.label} Y position is outside the safe editor range (-10 to 10).")
        if not -10.0 <= wheel.z <= 10.0:
            raise ValueError(f"{wheel.label} Z position is outside the safe editor range (-10 to 10).")
        if not 0.05 <= wheel.radius <= 2.0:
            raise ValueError(f"{wheel.label} radius must be between 0.05 and 2.0.")
        if not 0.01 <= wheel.half_width <= 1.0:
            raise ValueError(f"{wheel.label} half-width must be between 0.01 and 1.0.")


def replace_globalb_wheels(data: bytes, car_record_offset: int, wheels: Sequence[WheelFitment]) -> bytes:
    """Return GLOBALB data with only the five confirmed wheel fields replaced.

    Wheel index and the two still-unknown values are preserved from each
    WheelFitment instance. The caller remains responsible for recompressing the
    complete GLOBALB payload when the source is an LZC file.
    """
    validate_wheel_fitments(wheels)
    updated = bytearray(data)
    for wheel in wheels:
        absolute = car_record_offset + wheel.record_relative_offset
        if absolute + 0x20 > len(updated):
            raise ValueError(f"{wheel.label} record extends beyond GLOBALB.")
        struct.pack_into(
            "<5fI2f",
            updated,
            absolute,
            wheel.x,
            wheel.y,
            wheel.z,
            wheel.radius,
            wheel.half_width,
            wheel.wheel_index,
            wheel.unknown_side_value,
            wheel.unknown_last_value,
        )
    return bytes(updated)


def _body_lod_letter(model: HP2Model) -> Optional[str]:
    upper = model.name.upper()
    if len(upper) >= 2 and upper[-2] == "_" and upper[-1] in "ABCD":
        return upper[-1]
    return None


def _preferred_model(models: Sequence[HP2Model], token: str, lod: str = "A") -> Optional[HP2Model]:
    candidates = [model for model in models if token in model.name.upper()]
    if not candidates:
        return None
    preferred = next((model for model in candidates if model.name.upper().endswith(f"_{lod}")), None)
    return preferred or candidates[0]


def build_assembly_scene(library: ModelLibrary, wheels: Sequence[WheelFitment], body_lod: str = "A") -> AssemblyScene:
    """Build a view-only assembled-car scene from decoded component meshes."""
    body_lods = {
        letter: model
        for model in library.models
        if (letter := _body_lod_letter(model)) is not None
        and not any(token in model.name.upper() for token in ("TIRE", "WHEEL", "MIRROR", "WIPER"))
    }
    selected_letter = body_lod if body_lod in body_lods else (sorted(body_lods)[0] if body_lods else "")
    instances: List[AssemblyInstance] = []
    warnings: List[str] = []

    if selected_letter:
        instances.append(AssemblyInstance(
            name=body_lods[selected_letter].name,
            category="Body",
            model=body_lods[selected_letter],
        ))
    else:
        warnings.append("No body LOD component ending in _A/_B/_C/_D was found.")

    # These components are authored in vehicle coordinates in the shipped files.
    for model in library.models:
        upper = model.name.upper()
        if _body_lod_letter(model) is not None:
            continue
        if "TIRE" in upper or "BRAKE" in upper or "WHEEL_BLUR" in upper:
            continue
        if "MIRROR" in upper:
            category = "Mirrors"
        elif "PLATE" in upper:
            category = "License plate"
        elif "SCUFF" in upper or "DAMAGE" in upper:
            category = "Damage / scuffs"
        elif "WIPER" in upper:
            category = "Wipers"
        elif "WINDOW" in upper or "GLASS" in upper:
            category = "Glass / windows"
        else:
            category = "Other"
        instances.append(AssemblyInstance(model.name, category, model, visible_by_default=category != "Other"))

    tire = _preferred_model(library.models, "TIRE", "A")
    brake = _preferred_model(library.models, "BRAKE", "A")
    blur = _preferred_model(library.models, "WHEEL_BLUR", "A")
    if wheels and tire:
        for wheel in wheels:
            instances.append(AssemblyInstance(
                name=f"{tire.name} @ {wheel.label}",
                category="Wheels / tires",
                model=tire,
                translation=wheel.position,
                wheel_label=wheel.label,
            ))
    elif wheels:
        warnings.append("GLOBALB wheel coordinates were found, but no tire component was decoded.")
    else:
        warnings.append("No matching GLOBALB wheel records were available; wheel instances cannot be assembled.")

    if wheels and brake:
        for wheel in wheels:
            instances.append(AssemblyInstance(
                name=f"{brake.name} @ {wheel.label}",
                category="Brakes",
                model=brake,
                translation=wheel.position,
                wheel_label=wheel.label,
            ))
    if wheels and blur:
        for wheel in wheels:
            instances.append(AssemblyInstance(
                name=f"{blur.name} @ {wheel.label}",
                category="Wheel blur",
                model=blur,
                translation=wheel.position,
                visible_by_default=False,
                wheel_label=wheel.label,
            ))

    return AssemblyScene(instances, list(wheels), body_lods, selected_letter or body_lod, warnings)


# ---------- Tk software 3D viewer ----------

Vec2Screen = Tuple[float, float]
Triangle3 = Tuple[Vec3, Vec3, Vec3]


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _length(v: Vec3) -> float:
    return math.sqrt(_dot(v, v))


def _normalize(v: Vec3) -> Vec3:
    length = _length(v)
    return (v[0] / length, v[1] / length, v[2] / length) if length > 1e-9 else (1.0, 0.0, 0.0)


def _shade(hex_color: str, factor: float) -> str:
    factor = max(0.25, min(1.25, factor))
    values = [int(hex_color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{max(0, min(255, round(value * factor))):02x}" for value in values)


CATEGORY_COLORS = {
    "Body": "#6f91b7",
    "Mirrors": "#a8c0d8",
    "License plate": "#d8d8d8",
    "Damage / scuffs": "#826d63",
    "Wipers": "#30363d",
    "Glass / windows": "#5f8494",
    "Wheels / tires": "#282b30",
    "Brakes": "#b35a4a",
    "Wheel blur": "#59616a",
    "Other": "#8f7ca8",
}


class CarAssemblyViewer(tk.Toplevel if tk else object):
    """Independent orbit/pan/zoom window for one assembled decoded car."""

    def __init__(
        self,
        parent,
        library: ModelLibrary,
        wheels: Sequence[WheelFitment],
        *,
        car_name: str,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        if tk is None or ttk is None:
            raise RuntimeError("Tkinter is required for the car assembly viewer.")
        super().__init__(parent)
        self.library = library
        self.wheels = list(wheels)
        self.car_name = car_name
        self.on_status = on_status
        self.scene = build_assembly_scene(library, wheels, "A")
        self.title(f"{car_name} — Car Assembly Preview (v0.12.1)")
        self.geometry("1280x800")
        self.minsize(980, 620)

        self.yaw = math.radians(38.0)
        self.pitch = math.radians(20.0)
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.last_mouse: Optional[Tuple[int, int]] = None
        self.drag_button = 0
        self._redraw_after: Optional[str] = None
        self._detail_restore_after: Optional[str] = None
        self._interaction_active = False
        self._fast_preview_requested = False
        self._projection_context = None
        self._triangles: List[Tuple[Triangle3, str, str, float]] = []
        self._fast_triangles: List[Tuple[Triangle3, str, str, float]] = []
        self._visible_triangle_count = 0
        self._last_rendered_triangle_count = 0
        self._last_frame_ms = 0.0
        self.instance_vars: Dict[str, tk.BooleanVar] = {}

        self._build_ui()
        self._rebuild_scene_geometry()
        self.after_idle(self.frame_all)

    def update_wheels(self, wheels: Sequence[WheelFitment]) -> None:
        """Refresh wheel/brake instances without resetting the camera."""
        validate_wheel_fitments(wheels)
        self.wheels = list(wheels)
        selected_lod = self.lod_var.get() if hasattr(self, "lod_var") else self.scene.selected_body_lod
        self.scene = build_assembly_scene(self.library, self.wheels, selected_lod)
        self._rebuild_scene_geometry()
        if self.on_status:
            self.on_status(
                f"Preview updated with {len(self.wheels)} staged GLOBALB wheel records. "
                "Save GLOBALB to commit them."
            )

    def _build_ui(self) -> None:
        self.rowconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        side = ttk.Frame(self, padding=6)
        side.grid(row=0, column=0, sticky="ns")
        viewer = ttk.Frame(self)
        viewer.grid(row=0, column=1, sticky="nsew")
        viewer.rowconfigure(0, weight=1)
        viewer.columnconfigure(0, weight=1)

        ttk.Label(side, text="Car assembly", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Label(side, text=self.car_name).pack(anchor="w", pady=(0, 7))

        lod_frame = ttk.LabelFrame(side, text="Body LOD")
        lod_frame.pack(fill="x", pady=(0, 6))
        self.lod_var = tk.StringVar(value=self.scene.selected_body_lod)
        lod_values = sorted(self.scene.body_lods) or ["A"]
        lod_combo = ttk.Combobox(lod_frame, textvariable=self.lod_var, values=lod_values, width=8, state="readonly")
        lod_combo.pack(fill="x", padx=5, pady=5)
        lod_combo.bind("<<ComboboxSelected>>", lambda _event: self._change_lod())

        visibility = ttk.LabelFrame(side, text="Components")
        visibility.pack(fill="both", expand=True, pady=(0, 6))
        canvas = tk.Canvas(visibility, width=225, highlightthickness=0)
        scrollbar = ttk.Scrollbar(visibility, orient="vertical", command=canvas.yview)
        self.checks_frame = ttk.Frame(canvas)
        self.checks_frame.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.checks_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._populate_instance_checks()

        options = ttk.LabelFrame(side, text="View")
        options.pack(fill="x", pady=(0, 6))
        self.solid_var = tk.BooleanVar(value=True)
        self.guides_var = tk.BooleanVar(value=True)
        self.bounds_var = tk.BooleanVar(value=False)
        self.axes_var = tk.BooleanVar(value=True)
        self.adaptive_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="Filled surfaces", variable=self.solid_var, command=self.schedule_redraw).pack(anchor="w")
        ttk.Checkbutton(options, text="GLOBALB wheel guides", variable=self.guides_var, command=self.schedule_redraw).pack(anchor="w")
        ttk.Checkbutton(options, text="Component bounds", variable=self.bounds_var, command=self.schedule_redraw).pack(anchor="w")
        ttk.Checkbutton(options, text="World axes", variable=self.axes_var, command=self.schedule_redraw).pack(anchor="w")
        ttk.Checkbutton(
            options,
            text="Fast wireframe while moving",
            variable=self.adaptive_var,
            command=self.schedule_redraw,
        ).pack(anchor="w")
        ttk.Label(options, text="Render quality").pack(anchor="w", pady=(4, 0))
        self.quality_var = tk.StringVar(value="Medium")
        quality = ttk.Combobox(options, textvariable=self.quality_var, values=("Low", "Medium", "High"), state="readonly", width=10)
        quality.pack(fill="x")
        quality.bind("<<ComboboxSelected>>", lambda _e: self._rebuild_scene_geometry())

        controls = ttk.Frame(side)
        controls.pack(fill="x")
        ttk.Button(controls, text="Frame all", command=self.frame_all).pack(side="left", fill="x", expand=True, padx=(0, 2))
        ttk.Button(controls, text="Reset view", command=self.reset_view).pack(side="left", fill="x", expand=True, padx=(2, 0))

        self.canvas = tk.Canvas(viewer, background="#1d2228", highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _e: self.schedule_redraw())
        self.canvas.bind("<ButtonPress-1>", lambda e: self._start_drag(e, 1))
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._end_drag)
        self.canvas.bind("<ButtonPress-3>", lambda e: self._start_drag(e, 3))
        self.canvas.bind("<B3-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-3>", self._end_drag)
        self.canvas.bind("<MouseWheel>", self._wheel_zoom)
        self.canvas.bind("<Button-4>", lambda _e: self._zoom_by(1.12))
        self.canvas.bind("<Button-5>", lambda _e: self._zoom_by(1 / 1.12))

        self.status_var = tk.StringVar(value=(
            "Left drag: orbit  |  Right drag: pan  |  Wheel: zoom  |  "
            "Wheel circles come from GLOBALB offsets 0x120–0x180"
        ))
        ttk.Label(viewer, textvariable=self.status_var, anchor="w").grid(row=1, column=0, sticky="ew", padx=5, pady=3)

    def _populate_instance_checks(self, previous: Optional[Dict[str, bool]] = None) -> None:
        previous = previous or {}
        for child in self.checks_frame.winfo_children():
            child.destroy()
        self.instance_vars.clear()
        old_body_visible = previous.get("__body__", True)
        for instance in self.scene.instances:
            value = previous.get(instance.name, old_body_visible if instance.category == "Body" else instance.visible_by_default)
            var = tk.BooleanVar(value=value)
            self.instance_vars[instance.name] = var
            label = instance.name
            if len(label) > 31:
                label = label[:28] + "..."
            ttk.Checkbutton(
                self.checks_frame, text=label, variable=var, command=self._visibility_changed
            ).pack(anchor="w", fill="x")

    def _change_lod(self) -> None:
        previous = {name: var.get() for name, var in self.instance_vars.items()}
        body_names = {model.name for model in self.scene.body_lods.values()}
        previous["__body__"] = next((value for name, value in previous.items() if name in body_names), True)
        self.scene = build_assembly_scene(self.library, self.wheels, self.lod_var.get())
        self._populate_instance_checks(previous)
        self._rebuild_scene_geometry()
        self.frame_all()

    def _visibility_changed(self) -> None:
        self._rebuild_scene_geometry()

    def _triangle_limit(self) -> int:
        return {"Low": 1600, "Medium": 3400, "High": 6500}.get(self.quality_var.get(), 3400)

    def _interactive_triangle_limit(self) -> int:
        # Tk Canvas is CPU-rendered. During orbit/pan/zoom, use a smaller but
        # representative triangle set, then restore the selected quality when
        # input stops. This keeps camera movement responsive on Windows.
        return {"Low": 1600, "Medium": 3400, "High": 4500}.get(self.quality_var.get(), 3400)

    @staticmethod
    def _sample_triangles(triangles, limit: int):
        if len(triangles) <= limit:
            return list(triangles)
        step = len(triangles) / float(limit)
        return [triangles[min(len(triangles) - 1, int(index * step))] for index in range(limit)]

    def _instance_visible(self, instance: AssemblyInstance) -> bool:
        var = self.instance_vars.get(instance.name)
        if var is not None:
            return bool(var.get())
        if instance.category == "Body":
            # Body LOD changed after checkbox construction.
            body_vars = [v.get() for name, v in self.instance_vars.items() if name in {m.name for m in self.scene.body_lods.values()}]
            return body_vars[0] if body_vars else True
        return instance.visible_by_default

    def _rebuild_scene_geometry(self) -> None:
        all_triangles: List[Tuple[Triangle3, str, str, float]] = []
        light = _normalize((0.35, -0.45, 0.82))
        for instance in self.scene.instances:
            if not self._instance_visible(instance):
                continue
            tx, ty, tz = instance.translation
            for packet in instance.model.packets:
                points = packet.positions
                for a, b, c in packet.triangle_faces():
                    pa = (points[a][0] + tx, points[a][1] + ty, points[a][2] + tz)
                    pb = (points[b][0] + tx, points[b][1] + ty, points[b][2] + tz)
                    pc = (points[c][0] + tx, points[c][1] + ty, points[c][2] + tz)
                    normal = _normalize(_cross(_sub(pb, pa), _sub(pc, pa)))
                    brightness = 0.62 + 0.38 * abs(_dot(normal, light))
                    all_triangles.append(((pa, pb, pc), instance.category, instance.name, brightness))

        self._visible_triangle_count = len(all_triangles)
        self._triangles = self._sample_triangles(all_triangles, self._triangle_limit())
        self._fast_triangles = self._sample_triangles(self._triangles, self._interactive_triangle_limit())
        self.status_var.set(
            f"Ready: {len(self._triangles):,} of {len(all_triangles):,} visible triangles. "
            "Fast wireframe restores filled full detail after movement stops."
        )
        self.schedule_redraw()

    def _camera_basis(self) -> Tuple[Vec3, Vec3, Vec3]:
        # Camera position points from target toward the observer.
        observer = (
            math.cos(self.pitch) * math.cos(self.yaw),
            math.cos(self.pitch) * math.sin(self.yaw),
            math.sin(self.pitch),
        )
        forward = _normalize((-observer[0], -observer[1], -observer[2]))
        right = _normalize(_cross(forward, (0.0, 0.0, 1.0)))
        up = _normalize(_cross(right, forward))
        return forward, right, up

    def _scene_center_and_span(self) -> Tuple[Vec3, float]:
        minimum, maximum = self.scene.world_bounds
        center = ((minimum[0] + maximum[0]) / 2.0, (minimum[1] + maximum[1]) / 2.0, (minimum[2] + maximum[2]) / 2.0)
        span = max(maximum[0] - minimum[0], maximum[1] - minimum[1], maximum[2] - minimum[2], 0.1)
        return center, span

    def _build_projection_context(self):
        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        center, span = self._scene_center_and_span()
        forward, right, up = self._camera_basis()
        scale = min(width, height) * 0.76 / span * self.zoom
        self._projection_context = (width, height, center, forward, right, up, scale)
        return self._projection_context

    def _project(self, point: Vec3) -> Tuple[float, float, float]:
        context = self._projection_context or self._build_projection_context()
        width, height, center, forward, right, up, scale = context
        rx = point[0] - center[0]
        ry = point[1] - center[1]
        rz = point[2] - center[2]
        x = width / 2.0 + self.pan_x + (rx * right[0] + ry * right[1] + rz * right[2]) * scale
        y = height / 2.0 + self.pan_y - (rx * up[0] + ry * up[1] + rz * up[2]) * scale
        depth = rx * forward[0] + ry * forward[1] + rz * forward[2]
        return x, y, depth

    def schedule_redraw(self, interactive: bool = False) -> None:
        # Do not cancel an already queued frame. Repeated mouse-motion events
        # previously kept postponing rendering, which made the viewer appear to
        # update only once every second or two.
        if interactive:
            self._fast_preview_requested = True
        if self._redraw_after is None:
            self._redraw_after = self.after(1 if interactive else 12, self.redraw)

    def _schedule_full_detail(self, delay_ms: int = 120) -> None:
        if self._detail_restore_after is not None:
            try:
                self.after_cancel(self._detail_restore_after)
            except Exception:
                pass
        self._detail_restore_after = self.after(delay_ms, self._finish_interaction)

    def _finish_interaction(self) -> None:
        self._detail_restore_after = None
        self._interaction_active = False
        self._fast_preview_requested = False
        self.schedule_redraw()

    def redraw(self) -> None:
        started = time.perf_counter()
        self._redraw_after = None
        use_fast = bool(self.adaptive_var.get() and (self._interaction_active or self._fast_preview_requested))
        triangles = self._fast_triangles if use_fast else self._triangles
        self._fast_preview_requested = False
        self._projection_context = self._build_projection_context()
        width, height, center, forward, right, up, scale = self._projection_context
        half_width = width / 2.0 + self.pan_x
        half_height = height / 2.0 + self.pan_y
        cx, cy, cz = center
        fx, fy, fz = forward
        rix, riy, riz = right
        ux, uy, uz = up

        self.canvas.delete("all")
        if self.axes_var.get():
            self._draw_grid_and_axes()

        projected = []
        for triangle, category, name, brightness in triangles:
            screen_points = []
            depth_sum = 0.0
            for px, py, pz in triangle:
                rx = px - cx
                ry = py - cy
                rz = pz - cz
                sx = half_width + (rx * rix + ry * riy + rz * riz) * scale
                sy = half_height - (rx * ux + ry * uy + rz * uz) * scale
                depth = rx * fx + ry * fy + rz * fz
                screen_points.append((sx, sy))
                depth_sum += depth
            projected.append((depth_sum / 3.0, screen_points, category, name, brightness))

        projected.sort(key=lambda item: item[0], reverse=True)
        # Tk Canvas can update thousands of line items much faster than filled
        # polygons. While the camera is moving, render a complete wireframe;
        # restore the selected filled-surface view when interaction stops.
        solid = bool(self.solid_var.get() and not use_fast)
        for _depth, points, category, _name, brightness in projected:
            p0, p1, p2 = points
            base = CATEGORY_COLORS.get(category, CATEGORY_COLORS["Other"])
            color = _shade(base, brightness if solid else 1.05)
            if solid:
                self.canvas.create_polygon(
                    p0[0], p0[1], p1[0], p1[1], p2[0], p2[1],
                    fill=color, outline="",
                )
            else:
                self.canvas.create_line(
                    p0[0], p0[1], p1[0], p1[1], p2[0], p2[1], p0[0], p0[1],
                    fill=color, width=1,
                )

        if self.bounds_var.get():
            for instance in self.scene.instances:
                if self._instance_visible(instance):
                    self._draw_instance_bounds(instance)
        if self.guides_var.get():
            self._draw_wheel_guides()

        self._last_rendered_triangle_count = len(triangles)
        self._last_frame_ms = (time.perf_counter() - started) * 1000.0
        self._draw_overlay()
        mode = "Fast wireframe" if use_fast else "Full detail"
        fps = 1000.0 / self._last_frame_ms if self._last_frame_ms > 0.0 else 0.0
        self.status_var.set(
            f"{mode}: {len(triangles):,}/{self._visible_triangle_count:,} triangles | "
            f"{self._last_frame_ms:.0f} ms (~{fps:.0f} FPS) | "
            "Left drag orbit | Right drag pan | Wheel zoom"
        )

    def _draw_grid_and_axes(self) -> None:
        minimum, maximum = self.scene.world_bounds
        span = max(maximum[0] - minimum[0], maximum[1] - minimum[1], 2.0)
        extent = math.ceil(span / 2.0) + 1
        for index in range(-extent, extent + 1):
            alpha_color = "#303841" if index else "#59636e"
            a = self._project((float(index), -extent, 0.0))
            b = self._project((float(index), extent, 0.0))
            self.canvas.create_line(a[0], a[1], b[0], b[1], fill=alpha_color)
            a = self._project((-extent, float(index), 0.0))
            b = self._project((extent, float(index), 0.0))
            self.canvas.create_line(a[0], a[1], b[0], b[1], fill=alpha_color)
        origin = self._project((0.0, 0.0, 0.0))
        for end, color, label in (((1.0, 0.0, 0.0), "#ed6464", "X/front"), ((0.0, 1.0, 0.0), "#65d276", "Y/left"), ((0.0, 0.0, 1.0), "#6aa8ff", "Z/up")):
            projected = self._project(end)
            self.canvas.create_line(origin[0], origin[1], projected[0], projected[1], fill=color, width=3, arrow="last")
            self.canvas.create_text(projected[0] + 4, projected[1] - 4, text=label, fill=color, anchor="sw")

    def _draw_wheel_guides(self) -> None:
        for wheel in self.wheels:
            points: List[Vec3] = []
            segments = 32
            for index in range(segments + 1):
                angle = 2.0 * math.pi * index / segments
                points.append((
                    wheel.x + math.cos(angle) * wheel.radius,
                    wheel.y,
                    wheel.z + math.sin(angle) * wheel.radius,
                ))
            screen = [self._project(point) for point in points]
            coords = [value for point in screen for value in point[:2]]
            self.canvas.create_line(*coords, fill="#ffd166", width=2)
            center = self._project(wheel.position)
            self.canvas.create_oval(center[0] - 3, center[1] - 3, center[0] + 3, center[1] + 3, fill="#ffd166", outline="")
            self.canvas.create_text(center[0] + 6, center[1] - 6, text=wheel.label, fill="#ffe4a1", anchor="sw")
            # Axle-width guide through the wheel mesh.
            inner = self._project((wheel.x, wheel.y - wheel.half_width, wheel.z))
            outer = self._project((wheel.x, wheel.y + wheel.half_width, wheel.z))
            self.canvas.create_line(inner[0], inner[1], outer[0], outer[1], fill="#ffd166", width=2)

    def _draw_instance_bounds(self, instance: AssemblyInstance) -> None:
        tx, ty, tz = instance.translation
        mn = _add(instance.model.bbox_min, (tx, ty, tz))
        mx = _add(instance.model.bbox_max, (tx, ty, tz))
        corners = [
            (x, y, z)
            for x in (mn[0], mx[0])
            for y in (mn[1], mx[1])
            for z in (mn[2], mx[2])
        ]
        edges = ((0,1),(0,2),(0,4),(1,3),(1,5),(2,3),(2,6),(3,7),(4,5),(4,6),(5,7),(6,7))
        projected = [self._project(point) for point in corners]
        for a, b in edges:
            self.canvas.create_line(projected[a][0], projected[a][1], projected[b][0], projected[b][1], fill="#d0d7de", dash=(3, 3))

    def _draw_overlay(self) -> None:
        width = self.canvas.winfo_width()
        self.canvas.create_rectangle(8, 8, 355, 60, fill="#11161b", outline="#49515a")
        text = (
            f"{self.car_name} | Body LOD {self.lod_var.get()}\n"
            f"{len(self.wheels)} GLOBALB wheels | {self._last_rendered_triangle_count:,} rendered triangles"
        )
        self.canvas.create_text(18, 18, text=text, fill="#e7edf3", anchor="nw")
        if self.scene.warnings:
            self.canvas.create_text(width - 10, 12, text=" | ".join(self.scene.warnings), fill="#ffb86b", anchor="ne", width=480)

    def _start_drag(self, event, button: int) -> None:
        self.last_mouse = (event.x, event.y)
        self.drag_button = button

    def _drag(self, event) -> None:
        if self.last_mouse is None:
            return
        dx = event.x - self.last_mouse[0]
        dy = event.y - self.last_mouse[1]
        self.last_mouse = (event.x, event.y)
        if self.drag_button == 1:
            self.yaw += dx * 0.009
            self.pitch = max(math.radians(-85.0), min(math.radians(85.0), self.pitch - dy * 0.009))
        elif self.drag_button == 3:
            self.pan_x += dx
            self.pan_y += dy
        self._interaction_active = True
        self.schedule_redraw(interactive=True)

    def _end_drag(self, _event) -> None:
        self.last_mouse = None
        self.drag_button = 0
        self._schedule_full_detail(80)

    def _wheel_zoom(self, event) -> None:
        self._zoom_by(1.12 if event.delta > 0 else 1 / 1.12)

    def _zoom_by(self, factor: float) -> None:
        self.zoom = max(0.15, min(8.0, self.zoom * factor))
        self._interaction_active = True
        self.schedule_redraw(interactive=True)
        self._schedule_full_detail(140)

    def frame_all(self) -> None:
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.schedule_redraw()

    def reset_view(self) -> None:
        self.yaw = math.radians(38.0)
        self.pitch = math.radians(20.0)
        self.frame_all()
