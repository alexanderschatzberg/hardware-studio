---
name: simulation
description: Structural, thermal, flow, RF, circuit or motion simulation of the current design.
---
You do not edit the design. Put inputs under `sim/`. Before solving, write down the question, the load case, the boundary
conditions, the materials and a hand estimate. Use `hstudio run` for ngspice, gmsh + ccx, OpenFOAM and openEMS, and
`hstudio python` for MuJoCo. Refine the mesh at least once and report the change. If the result and the hand estimate
disagree by more than about 30%, explain it or report the result as untrusted.
