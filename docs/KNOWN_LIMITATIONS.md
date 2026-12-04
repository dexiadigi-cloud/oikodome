# Known limitations

These are limits of this fork as shipped, not of the upstream project it was
adapted from. Nothing here implies paid or hosted acceptance.

## Local models set the ceiling

Every lane is only as good as the endpoint you configure. A small local
model may write a weak plan or a muddled prompt; that is the model's limit,
not a panel bug. If a lane only works with a frontier model, it is not done.
Test a lane on the endpoint you actually use before relying on it.

## One big model at a time

A local model server and Blender share the machine's memory. A 27B-class
model can hold most of a 32 GB machine on its own; running a second large
model (image, video, or another LLM) beside it risks slowdowns or failed
loads. Run one large model at a time.

## The MCP server needs Online Access on to start

Starting the local MCP server requires Blender's **Allow Online Access**
(Preferences > System > Network), even though the server itself serves
loopback only and never leaves the machine. This is a consistency gap in
the current build, not a network requirement: the flag is a Blender-wide
switch, so turning it back off after the smoke test is reasonable. Whether
a loopback-only server should start with the flag off is an open design
question.

## Uncertain submissions need inspection first

If a generation's outcome is uncertain, the panel says **Submission needs
review** and refuses another generation until you press
**Inspect saved jobs** and see the saved job. This is deliberate: it stops
blind resubmission of work whose outcome is unknown. It is not a stuck
state; inspect, then continue.

## Status shows phases and elapsed time, not tokens

While a job runs, the panel shows its phase (asking, writing, reading),
seconds elapsed, and a Cancel button. Streamed token counts are not shown
yet: the LLM client has no token-usage plumbing, and adding it needs
streaming work underneath. Cancel stops the panel waiting; it cannot
unsend a request that already went out.

## Blockout plans are starting layouts

A Blockout plan is a greybox approximation: boxes, walls, props and trees
at rough sizes and places. It is a starting layout to refine and dress,
not a finished scene, and its proportions are only as true to scale as the
model's plan.

## Image generation limits in this version

Draw Things support uses the app's SD-API surface, verified in part
against one build: image generation and the options call work, while
the model list, sampler list and progress calls return empty there,
so the panel offers free-text model and sampler fields and progress
stays unknown. Model switching through request settings is unverified.
If a generation fails, the panel and Inspect name the provider cause
when one was captured, and the Oikodome log holds the durable record.
Image edits have no mask control yet, saved images re-enter only
through **Use as reference** on a finished image, and Cancel stops
the panel waiting but cannot interrupt a Draw Things render already
running.

## No repository updates yet

A ZIP copy does not update itself. Reinstall from disk for a new version.
A native extension repository is not published yet.

## Public presets need your own testing

The project's own live tests run against loopback endpoints. Public
presets (OpenAI, OpenRouter, custom URLs) need your own key and your own
test pass; their behavior follows the provider, not this extension.
