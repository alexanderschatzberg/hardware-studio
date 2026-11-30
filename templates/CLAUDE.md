# Hardware project

Versioned with hardrev (`hr`), not git. Commit with the `hardrev` MCP tools or `hr commit -m`.

## Tools
- **kicad** (MCP): schematics, libraries, ERC/DRC and exports need no window. Placing, routing and
  editing the board live needs KiCad's PCB editor open: ask the user to run `hstudio kicad`, then
  look for `pcb_*` tools. With no display, write a pcbnew script and run `hstudio pcb script.py`.
- **solidcraft** (MCP): parametric CAD. One server process holds one design. It opens `.kicad_pcb` and STEP.
  Save `.sc` and export the STEP named in `interfaces.yaml`. Name bodies and drive sizes from parameters.
- `hstudio run <tool> ...`: ngspice, gmsh, ccx (CalculiX), OpenFOAM, openEMS (`python3`), renode, freerouting.
  They run in a container with no network that sees only this project.
- `build123d`, `trimesh`, `coacd` and `mujoco` are in hstudio's Python: `hstudio python script.py`. `hstudio pio` runs PlatformIO.
- `hstudio check` is the gate. Work is not done until it passes. Never edit a check to make it pass.

## Rules
- `interfaces.yaml` comes first. Agree on outlines, connectors, pins, power and mass there before parallel work.
- One writer per file. hardrev does not merge KiCad or CAD files.
- Do not let an agent edit a board file on disk while the user has it open in KiCad.
- Say what was simulated, with what boundary conditions, and what was not. Check solver results against a hand
  calculation, and a mesh result against a finer mesh, before relying on them.
- Passing ERC and DRC does not show that a circuit works. A person must review before anything is fabricated.

## Working in parallel
Use the agents in `.claude/agents` for independent pieces: `pcb`, `mechanical-1` to `mechanical-4`, `firmware`,
`simulation`. Give each the files it owns. Finish with `integrator`.
- Never run the same `mechanical-N` twice at once, and do not use the main `solidcraft` server for a part an agent is
  modelling: agents that share a server share one open design.
- Run one `pcb` agent at a time. All agents share the `kicad` server and its active project.
