# Track Extractor

The **Track extractor** is a read-only workflow for exporting usable geometry and research data from `TRACKB##.LZC/BUN` sources.

## Normal export workflow

1. Open a supported track bundle from the active workspace.
2. Confirm the embedded track identity and companion texture information.
3. Select an output parent folder.
4. Keep the normal handoff options enabled:
   - Individual named models
   - Streaming sections
   - Complete flattened track
   - Decoded textures
5. Leave low-level raw research options disabled unless needed.
6. Click the usable-asset export action.

## Output organization

A normal export contains organized model, scene, texture, material, manifest, section, and route/spline reference folders. The most convenient broad scene is typically the complete OBJ under `03_Track_Scene`, while slower systems should import individual section OBJs.

## Importing into a 3D package

- HP2 track coordinates are already Z-up.
- Recalculate normals in the destination application when shading appears incorrect.
- Keep the generated MTL and decoded textures at their expected relative paths.
- Missing material images can indicate an unsupported or not-yet-decoded source texture.
- Very large flattened OBJ files may be slow to open; section exports are the practical alternative.

## Limitations

Track export does not currently write modified tracks back into the game. Route, corridor, spline, and material outputs are research/reference assets rather than a complete in-game track authoring pipeline.
