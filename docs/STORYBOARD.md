# Storyboard playbook: blockout first

Credit: this method adapts the "Nexus Blender Storyboard Workflow" (public
guide, October 2026; workflow led by director Theo Dudley). The guide is a
method document, not code or assets; nothing is copied from it here. The
steps below are rewritten against Oikodome's own tools: the Blockout lane,
Prompt Spark, and the local `oikodome-blender` MCP server.

## The idea

AI image and video models are good at look and weak at spatial logic: sizes
drift, screen direction flips, people move. A true-scale 3D blockout fixes
that. The blockout is the source of truth for staging, and the storyboard
is the blockout photographed. Build the scene, plan the cameras, shoot the
board, then write the camera language. The model carries the judgement;
deterministic tools carry the discipline.

## 1. Build the scene at true scale

Use Blockout for the greybox, then dress it by hand where the plan stops
short.

- Metres, Z up, one fixed orientation for the whole scene: a compass
  outdoors, named walls indoors. Write the orientation down; every camera
  decision refers to it.
- A written scale sheet: people, furniture, vehicles, props, architecture
  at real sizes. People are simple coloured stand-ins at real heights, one
  colour per character. Stand-ins mark position only, never performance.
- Walls and set dressing blocked in so every direction reads on camera.
- A plain-language geography note: "the table is in the centre; she sits
  on the window side facing the door."
- Animate only what moves, and simply.
- Save as new versions. Never overwrite a version that a board refers to.

Blockout plans are starting layouts, not finished sets. Check proportions
against the scale sheet before shooting anything from them.

## 2. Plan the cameras

One camera per shot, named for the shot (`CAM_01_WIDE`, `CAM_02_CU_HER`),
each bound to a timeline marker so playback cuts between shots like an
edit. Record per camera, in its name or in a shot list beside the file:

- Shot size and lens in millimetres.
- Facing, in the scene's fixed directions.
- Height and angle.
- Move: static, push in, dolly, pan, keyframed.

Keep the 180-degree rule and one-way screen direction across the cut.
Set the delivery aspect ratio and compose inside it. Look through every
camera and check faith, logic and composition before moving on. A
Workbench previz render of the cut is a cheap check at this stage.

Guided camera tools (named cameras from a shot list, marker binding,
delivery presets, a screen-direction check) are planned, not shipped.
Until they land, create cameras by hand and keep the shot list as the
record; the MCP server's scene tools can read cameras back for
verification.

## 3. Shoot the board

Several lettered frames per shot (1A, 1B, 1C: start, key moment, end),
rendered only through the real shot cameras, never from a free viewport
angle. Lay them out on storyboard pages at 3300 x 2550:

- Page 1 opens with the layout note.
- Each shot gets a title, a camera line (facing, lens, height, move), its
  frames with one-line captions, and an in-frame note of where everything
  sits as seen from that camera.
- A footer key explains the stand-ins and that each new shot number is a
  cut.

Save the pages as a new version under the Output Folder. A page builder
that composes these from shot cameras is planned, not shipped; until it
lands, compose pages by hand from Workbench stills.

## 4. Write the camera language

This is where Prompt Spark earns its place: the text machinery, not free
prose, carries the shot data.

For a video model, attach the pages and write per shot, straight from the
board: shot number and frames, facing, lens, height, move, what is in
frame and where. Add the standing line that stand-ins and grey shapes are
blocking placeholders and the look comes from the references.

For an image model, send one still plus its camera language underneath
it, then the references.

A Prompt Spark "camera language" mode that emits this per-shot block from
camera data is planned, not shipped. Until it lands, write the block from
the shot list and check every number against the camera before sending.

## What Oikodome already covers

Blockout (step 1's greybox), Prompt Spark (step 4's text machinery), the
local MCP server (scene reads, viewport screenshots, still renders,
preference-gated Python), and the Output Folder discipline. What is
missing is the workflow layer: the camera kit, the page builder, and the
camera-language mode. The playbook works today with those steps done by
hand; the tools will carry more of the discipline as they land.

## Non-goals

No hosted video or image model integration. The hand-off text and the
pages are the product boundary: Oikodome stages and describes, and the
model you choose renders the look.
