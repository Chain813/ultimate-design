"""UltimateDESIGN Harness L5-B — Unified CityJSON 2.0 3D Scene IR, Trimesh 3D Physics & Bidirectional AutoCAD DXF.

Note: `ezdxf` and `trimesh` are strictly lazy-imported inside function calls so package import
has zero startup overhead.
"""
from __future__ import annotations

from desktop.backend.harness_modeling.cad_dxf import (
    CAD_2D_LAYERS,
    CAD_3D_LAYERS,
    build_cad_zip_bundle,
    export_cad_2d_dxf,
    export_cad_3d_dxf,
    import_and_audit_dxf,
)
from desktop.backend.harness_modeling.mesh_3d import (
    RAYTRACE_3D_REV,
    build_trimesh_scene,
    compile_collada_dae,
    compile_glb_bytes,
    compile_obj_mtl,
    raytrace_scene_3d,
    render_scene_preview_png,
)
from desktop.backend.harness_modeling.scene_ir import (
    ALLOWED_BUILDING_ROLES,
    ALLOWED_ROOF_TYPES,
    ALLOWED_SEMANTIC_OPS,
    MATERIAL_PALETTE,
    SCENE_IR_SCHEMA_VERSION,
    SceneIRError,
    SceneIRStore,
    UrbanDesignSceneIR,
    apply_semantic_edit,
    build_scene_ir_from_geometries,
    build_scene_ir_from_project,
    normalize_scene_ir,
    recompute_scene_metrics,
    scene_ir_to_wgs84_overlay,
)

__all__ = [
    "ALLOWED_BUILDING_ROLES",
    "ALLOWED_ROOF_TYPES",
    "ALLOWED_SEMANTIC_OPS",
    "CAD_2D_LAYERS",
    "CAD_3D_LAYERS",
    "MATERIAL_PALETTE",
    "RAYTRACE_3D_REV",
    "SCENE_IR_SCHEMA_VERSION",
    "SceneIRError",
    "SceneIRStore",
    "UrbanDesignSceneIR",
    "apply_semantic_edit",
    "build_cad_zip_bundle",
    "build_scene_ir_from_geometries",
    "build_scene_ir_from_project",
    "build_trimesh_scene",
    "compile_collada_dae",
    "compile_glb_bytes",
    "compile_obj_mtl",
    "export_cad_2d_dxf",
    "export_cad_3d_dxf",
    "import_and_audit_dxf",
    "normalize_scene_ir",
    "raytrace_scene_3d",
    "recompute_scene_metrics",
    "render_scene_preview_png",
    "scene_ir_to_wgs84_overlay",
]
