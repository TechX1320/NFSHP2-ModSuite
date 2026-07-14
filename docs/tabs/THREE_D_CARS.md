# 3D Cars

The **3D Cars** tab combines car `GEOMETRY.BIN/LZC` inspection, component export/import, assembled preview tools, GLOBALB wheel placement, and ongoing cross-game conversion research.

## Geometry inspection and export

1. Select a car folder from the active workspace or open a standalone `GEOMETRY.BIN/LZC` pair.
2. Select a named component.
3. Inspect decoded model metadata.
4. Export an OBJ, editable OBJ, raw component, or complete supported set as needed.
5. Keep generated manifests beside exported files when sharing them.

## Controlled OBJ replacement

The safe importer is deliberately restrictive.

1. Export an **editable OBJ** from the exact component you plan to replace.
2. Edit positions and supported UV data while preserving:
   - Vertex count
   - Vertex order
   - Triangle connectivity
   - One-UV-per-vertex layout
3. Re-select the same component.
4. Import the edited OBJ.
5. Run **Verify GEOMETRY round trip**.
6. Save/replace the verified source pair.
7. Create a separate ISO and test in PCSX2.

The importer preserves the original PS2 draw packets, strips, material slots, component identity, and container size. It is not a general arbitrary-model converter.

## Raw replacement

Raw replacement accepts only a compatible exact-size component/container with matching identity checks. Use it for controlled binary experiments, not as a shortcut around the OBJ validation rules.

## Assembly preview

The assembled preview places known components together for inspection. **Fast wireframe while moving** reduces interaction cost and restores the filled view after input stops. Preview performance and visual assembly do not prove the model is safe to save.

## Wheel fitment

The GLOBALB wheel-fitment area edits mapped wheel placement values such as:

- Front and rear axle X center
- Z height
- Track width
- Radius
- Full wheel width
- Per-wheel fine adjustment
- Optional mirrored adjustment for the opposite side

Save GLOBALB through its guarded pair workflow after staging wheel changes.

## Conversion research

UG1-to-HP2 conversion tooling remains research-oriented. A complete car conversion involves more than extracting a visible mesh: textures, component roles, wheel coordinates, target-slot compatibility, binary packet constraints, and vehicle-data mapping all matter. Treat wizard output as a staged research project and review every generated report.
