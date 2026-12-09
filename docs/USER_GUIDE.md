# Oikodome for Blender: user guide

![The Oikodome wordmark: stacked blocks with an orange cap block above the lowercase wordmark](images/oikodome-wordmark-black.png)

Oikodome runs AI scene blockout and prompt tools on your own AI endpoint. There
is no account, no hosted service and no credit system. This guide covers the
lanes that exist in this fork: Blockout, Prompt Spark, local Jobs, and the
local MCP server.

## Install

You need Blender 5.0 or later.

1. Get `oikodome-<version>.zip` from a release and keep it zipped.
2. Drag the ZIP onto a Blender window, or use Edit > Preferences >
   Get Extensions > Install from Disk.
3. Open Edit > Preferences > Add-ons > Oikodome. Pick a preset, set the
   endpoint and model, press **Test connection**, and choose an Output Folder.
4. A ZIP copy does not update itself. Reinstall from disk for a new version.

Loopback and private-LAN endpoints work with Blender's **Allow Online
Access** off. Public endpoints respect that setting: turn it on (Preferences
> System > Network) before using one. A local endpoint needs no API key;
hosted presets need your own key.

## Endpoints: local or any API

Oikodome has no account and no subscription, and it never bills you. You
either point it at a model on your own machine, or at a provider's API with
your own key. The choice lives in Edit > Preferences > Add-ons > Oikodome,
under Preset, Endpoint, Model and API Key.

### Local: a model on your machine

Pick the Our stack, LM Studio or Ollama preset, or Custom with a loopback
or private-LAN address. The preset fills the endpoint: Our stack uses
http://127.0.0.1:11234/v1, LM Studio uses http://127.0.0.1:1234/v1 and
Ollama uses http://127.0.0.1:11434/v1. Leave the API key blank. Type the
model name exactly as your server serves it, or press Test connection to
see the first few names it offers. Local endpoints work with Blender's
Allow Online Access off, and they bill nothing: the quote of 0 is real,
and the preferences say so.

### Any API: OpenAI, OpenRouter or a custom endpoint

Pick the OpenAI, OpenRouter or Custom preset. You need an account with
that provider and your own API key, pasted into the API Key field; there
is no Oikodome account in the middle. Type the model ID exactly as the
provider lists it (Test connection shows only the first few names an
endpoint returns, so take the exact ID from the provider when needed).
Turn Blender's Allow Online Access on first: Preferences > System >
Network. Public endpoints respect that setting and will not connect
while it is off.

Billing for an API endpoint sits entirely with the provider, per its own
pricing, and Oikodome does not see or show that price. The panel quote of
0 is not a price, and on a public endpoint the approve button and the
ready label say "endpoint bills externally" instead of promising free.
If you do not want to be billed, stay local, or choose a model your
provider marks free (on OpenRouter, models whose IDs end in :free) and
confirm on the provider's pricing page before running a paid model.

## Blockout

Blockout turns a scene description into a greybox layout, then lets you refine
it in words and rebuild it. It is the starting layout of a scene, not a
finished set.

1. In the 3D viewport sidebar (**N** panel, **Oikodome** tab), write a scene
   description and pick the scene type and scale.
2. Press **Design blockout**. The extension asks your endpoint for a quote
   first; nothing is generated yet.
3. When the quote is ready, press **Generate plan**. On a local endpoint
   the quote is free; on a public endpoint, Oikodome charges nothing but
   your endpoint bills externally per its own pricing.
4. When the plan lands, press **Build plan**. Geometry appears as a
   Blockout collection in the scene. Building again rebuilds it from the
   current plan without calling the endpoint again.
5. To change the layout, write a refinement ("move the well two metres east
   and add a bench") and press **Refine blockout**, then **Build plan**
   again to apply the new plan.

The plan travels with the `.blend` file: reopening the file shows the
current plan. While a job runs, the panel shows its phase (asking, writing,
reading), seconds elapsed, and a **Cancel** button. Cancel stops the panel
waiting; it cannot unsend a request that already went out.

People are first-class plan elements: a **figure** is one person as a
stand-in, named for the character, and each character keeps its own
viewport colour across design and refine. The design instruction
carries a fixed scale sheet (person 1.7 metres, door 2.1 metres, one
storey 3 metres), so models size elements to real sizes instead of
guessing. The **Orientation** field records a fixed orientation at
design time ("north wall at +Y, gate faces south"), and Refine
respects it. **Copy geography note** copies a prose note drafted
from the finished plan, for storyboard boards and prompts.

If a plan step fails, the panel names the cause and the
next step. When a public endpoint fails, the next step
also suggests trying the local setup. A failed step can be run again for a fresh
try; an uncertain submission still needs
**Inspect saved jobs** in the Jobs panel first, since
the panel refuses blind resubmission until you have
seen it. Failures are also recorded in the local
Oikodome log, opened from the Jobs panel.

## Prompt Spark

Prompt Spark writes, rewrites and translates prompts with your endpoint, in
the same quote-then-run pattern as Blockout.

1. Write a prompt in the Prompt Spark field.
2. Press **New**, **Rewrite** or **Translate**. The extension quotes first;
   nothing is generated yet.
3. When the quote is ready, press **Run**. The generated prompt replaces the
   field's text.

**Run** stays disabled while the field's prompt or model differs from the
quoted ones: the run is bound to the exact quote you saw. The same
needs-review rule as Blockout applies to uncertain submissions.

**Camera** writes the camera language for a shot sequence from the
shot data in the field: one block per shot (shot number and frames,
facing, lens, height, move, in-frame contents) plus the standing
line that stand-ins are blocking placeholders. A single still in
the field yields the single-still form instead. The mode stays
faithful to the shot data given and never invents shots.

## Image

Generate images on Draw Things (local) or an Images API, in the same
quote-then-run pattern as Blockout.

1. Pick a backend. Draw Things needs its endpoint (the app's local
   server) and no key; the Images API needs its endpoint and the key
   in Preferences, which the extension holds in memory only.
2. Write a prompt, size and settings. The steps and guidance defaults
   (8 and 1.0) suit Z-Image-Turbo; other models may want different
   values. Add reference slots: a file, a
   viewport or camera capture, or a finished image via **Use as
   reference**. Draw Things takes one reference; the Images API takes
   up to sixteen.
3. Press **Generate image**. The extension quotes first; nothing is
   generated yet.
4. When the quote is ready, press **Generate image** again to run it.
   Finished images offer **Show** (loads the image into the Image
   Editor; if no Image Editor area is open, switch to the UV Editing
   workspace to view it), **Texture** (on the active mesh object as
   its Base Color; blockout pieces built before this version have no
   UV map, so rebuild the plan first if the picture does not show)
   and **Plane** (a textured plane at the 3D cursor, framed in the
   viewport; if you do not see it, it may sit inside another object,
   so raise it or move the cursor).

Billing follows the endpoint: local runs charge nothing, and public
endpoints bill externally, as the panel label says. The panel quote
of 0 is not a price.

## Jobs

The Jobs panel lists saved local jobs: what ran, on which endpoint, and
whether it finished, failed, or still needs review. **Inspect saved jobs**
re-reads them from local storage, so a job left needing review stays
visible across restarts once inspected. Failed jobs show their cause in
the Jobs panel for an hour after the attempt, then clear, and
**Open Oikodome log** reveals the local log file
where failures record their detail. Jobs live in the extension's user
state directory, under local storage; nothing about them goes to a hosted
service.

## Agents (MCP)

The Agents panel starts the local `oikodome-blender` MCP server on
`http://127.0.0.1:9876/mcp`. It needs no credential and serves loopback
only, so any program on this computer can connect and nothing leaves the
machine through it. **Connect** buttons write the server into Claude Code,
Codex, Cursor or Claude Desktop; **Any MCP client** copies the generic
setup (Streamable HTTP, no auth) for any other client, including free ones
such as Opencode, Goose and MCP Inspector. Arbitrary Python execution by
connected agents is a separate opt-in, disabled by default. Starting the
server needs **Allow Online Access** on, even though the server itself
serves loopback only. See the [MCP reference](MCP.md) for the full tool
contracts and headless use. The headless entry point is:

```sh
blender --background scene.blend --command oikodome_blender
```

<!-- tool-map:start -->

<!-- Generated by tools/gen_mcp_docs.py; run make mcp-docs instead of editing. -->
<div class="tool-map">
<div class="tool-family f-scene">
<p class="tool-family-head"><b>11</b> Scene</p>
<ul>
<li tabindex="0"><code>scene_summary</code></li>
<li tabindex="0"><code>object_detail</code></li>
<li tabindex="0"><code>execute_python</code></li>
<li tabindex="0"><code>select_objects</code></li>
<li tabindex="0"><code>set_frame</code></li>
<li tabindex="0"><code>screenshot_viewport</code></li>
<li tabindex="0"><code>camera_path</code></li>
<li tabindex="0"><code>render_still</code></li>
<li tabindex="0"><code>capture_views</code></li>
<li tabindex="0"><code>blender_api_help</code></li>
<li tabindex="0"><code>datablocks_summary</code></li>
</ul>
<p class="tool-family-note">Read, select, frame, capture, render, run Python.</p>
</div>
<div class="tool-family f-jobs">
<p class="tool-family-head"><b>3</b> Jobs &amp; recovery</p>
<ul>
<li tabindex="0"><code>discard_quote</code></li>
<li tabindex="0"><code>list_local_jobs</code></li>
<li tabindex="0"><code>job_status</code></li>
</ul>
<p class="tool-family-note">Pick up jobs after a crash or restart.</p>
</div>
<div class="tool-family f-blockout">
<p class="tool-family-head"><b>7</b> Blockout &amp; Prompt Spark</p>
<ul>
<li tabindex="0"><code>estimate_blockout</code></li>
<li tabindex="0"><code>approve_blockout</code></li>
<li tabindex="0"><code>estimate_prompt</code></li>
<li tabindex="0"><code>approve_prompt</code></li>
<li tabindex="0"><code>prepare_blockout_plan</code></li>
<li tabindex="0"><code>blockout_plan_status</code></li>
<li tabindex="0"><code>apply_blockout_plan</code></li>
</ul>
<p class="tool-family-note">Prompt to grey layout and prompt writing, priced and approved.</p>
</div>
</div>

<!-- tool-map:end -->

## What leaves your machine

Prompts and scene data go to your configured endpoint, and nowhere else the
extension chooses. A loopback endpoint never leaves your machine. A public
endpoint follows that provider's handling. Endpoint, model and key are saved
in Blender's userpref.blend. See
[Privacy and data handling](PRIVACY.md) for destinations, storage and
current limits.

## Lane index

The extension still registers the upstream lane names below. Only Blockout
and the Prompt Spark field are shipped lanes in this fork; the rest are
recorded here so a user looking for one finds the truth instead of a gap.

### Image

In this fork, the image lane holds only Prompt Spark's scratch prompt
field. There is no image generation lane; see [Prompt Spark](#prompt-spark).

### Blockout

The shipped greybox lane. See [Blockout](#blockout).

### Video

Removed in this fork. The hosted video generation lane is gone, with the
hosted provider. Nothing in this fork generates video.

### 3D

Removed in this fork. The hosted mesh generation and mesh edit lanes are
gone, with the hosted provider. Blockout is the shipped scene-building
lane.

### Materials

Removed in this fork. The hosted PBR material lane is gone, with the
hosted provider.

### Audio

Removed in this fork. The hosted speech, music and sound-effect lane is
gone, with the hosted provider.

### Render Image

Removed in this fork. The hosted still-render lane is gone, with the
hosted provider. Render stills with Blender itself.

### Render Video

Removed in this fork. The hosted clip-render lane is gone, with the
hosted provider. Render clips with Blender itself.

### Environment

Removed in this fork. The hosted panorama and HDRI lane is gone, with the
hosted provider.

## Storyboards

The [storyboard playbook](STORYBOARD.md) covers the blockout-first
storyboard workflow: true-scale blockout, named shot cameras on timeline
markers, lettered frames, and camera-language text for image and video
models. It is a method document; the guided tools it describes beyond
Blockout and Prompt Spark are planned, not shipped.
