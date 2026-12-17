# Office SolidWorks bridge: version 1 contract

Status: specification only. No native writer exists yet. The office machine's SolidWorks version, templates, available licenses and installation have not been inspected.

## Inputs

The handoff envelope contains `format: forma-solidworks-handoff`, `version: 1`, `units: mm`, `native_export_implemented: false`, and a `document` validated by `cad.Document`. The document stores independent part definitions and referencing instances, and has a bounded set of parameters rather than executable scripts.

## Intended implementation

1. Run the SolidWorks skill preflight on the office computer and detect its version and part/assembly/drawing templates. Do not assume a model template or license.
2. Validate the complete handoff before creating any document; report unsupported operations by semantic feature name.
3. Build each supported part through the skill's verified `sw_session`, `sw_part`, hole/fillet, and document-data wrappers. Convert mm to meters at the native API boundary. Create editable sketch dimensions and named native features with a mapping back to the Forma part ID.
4. Save real native parts in a new job output directory, reopen them, force a rebuild, and verify dimensions, expected feature types, body count, volume, and validity. No neutral solid import can satisfy this feature-history acceptance gate.
5. Create an assembly with references to the saved parts. Recreate verified placements and supported mate semantics. A positioned component must not be mislabeled as a solved native mate. Keep all SolidWorks COM writes serial.
6. Create linked native drawing views and complete annotations through the verified drawing workflow. Review exported PDF/view images for complete dimensions and legibility before claiming manufacturing readiness.
7. Return a manifest of true file paths, hashes, engine version, capability results, rebuild errors/warnings, and verification evidence. Preserve failures as failures, not placeholder files.

## Initial feature scope for bridge development

| Forma operation | Intended native semantics | Current status |
|---|---|---|
| Rectangle/circle profile | Dimensioned planar sketch | Not implemented |
| Base extrusion | Boss extrusion from sketch | Not implemented |
| Rounded base corners | Native fillet feature | Not implemented |
| Upright | Sketch and merged boss extrusion | Not implemented |
| Bolt holes / center bore | Native cut features and dimensions | Not implemented |
| Shared instances | Native components referencing one saved part | Not implemented |
| Vertical stack relation | Explicit verified mate mapping or report unsupported | Not implemented |
| Review sheet | Linked native drawing views plus validated annotations | Not implemented |

## Office acceptance tests

- Save and reopen all three genuine native document types in the installed SolidWorks version.
- Edit a width dimension inside SolidWorks and rebuild the part, its assembly instances, and linked drawing views.
- Verify transferred dimensions, orientation, hole counts and positions, instance references, material metadata, and nominal mass within documented tolerances.
- Confirm no feature, mate, or annotation was silently replaced by an imported body or a picture.
- Capture isometric/front/top/right evidence and a review report using the skill before marking a capability supported.

## Broader roadmap

After the three-family foundation: free sketch UI and constraint solver; stable semantic topology references; general feature graph; assembly constraint solving; complete drawing annotation system; native bridge regression suite; installation/update packaging. Each is a separate engineering milestone, not a checkbox assumed complete by the first prototype.
