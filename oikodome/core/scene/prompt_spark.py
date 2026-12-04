# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prompt Spark templates for the local provider. No bpy, so it is testable.

The hosted Prompt Spark service does its prompt engineering server-side:
the client sends only a mode, the prompt text, an optional model ID and a
result count. A local provider has no server side, so the engineering
lives here as plain templates that turn each mode into one chat request
for the user's own LLM. Every template shares one output contract,
because the caller writes the reply straight into a prompt field: return
only the finished prompt text - no preamble, no quotes, no explanation,
no markdown - as a single paragraph unless the mode says otherwise.

Modes, as the Blender UI uses them (blender/prompt_jobs.py):
- "completion" is Rewrite without a target model: improve the given
  prompt, keep its subject, intent and style anchors.
- "structured" is New prompt without a target model: write a complete,
  well-formed generation prompt; the given text, when present, is the
  brief, and when absent the model invents an appealing one.
- "contextual" and "contextual-v2" are the model-aware forms: rewrite
  or create the prompt for the named target generation model.
- "inventive" expands a short idea into a richer prompt with concrete
  visual detail.
- "image-editing" phrases an edit instruction. The local provider is
  text-only, so image-carrying requests are refused before this module
  is ever called; with no image attached, the mode shapes the text of
  the instruction itself.
- "camera-language" writes the camera language for a shot sequence
  from the shot data in the brief: one block per shot (shot number
  and frames, facing, lens, height, move, in-frame contents), plus
  the standing placeholder disclaimer. A brief holding a single still
  yields the single-still form instead. Faithfulness outranks
  variation here, so this mode always runs cool and never takes an
  angle instruction, whatever the result index.

Variation: result counts above one ask for genuinely different takes,
not re-rolls. Each index steps the temperature up a fixed ladder and,
past the first result, adds an angle instruction (composition, lighting,
mood, era, palette) so repeated calls diverge on purpose.
"""

# (system, user template) per mode; {prompt} and {model} are filled by
# spark_messages. The user template for an empty brief differs per mode,
# so each mode carries both forms explicitly instead of branching later.
_SYSTEM = (
    "You are Prompt Spark, a prompt-writing assistant for image and video "
    "generation models. Reply with only the finished prompt text: no "
    "preamble, no quotation marks, no explanation, no markdown, no list. "
    "Write one flowing paragraph of concrete, visual language."
)

_EMPTY = "No brief was given; invent an appealing, original scene yourself."

_TEMPLATES = {
    "completion": (
        "Rewrite the following generation prompt to be clearer, richer and "
        "more effective, keeping its subject, intent, composition and style "
        "anchors. Fix vague wording, add the visual specifics a generation "
        "model needs (materials, lighting, atmosphere), and keep it about "
        "the same length.\n\nPrompt: {prompt}",
        "There is no prompt to rewrite. Write a complete, effective "
        "generation prompt for an appealing scene of your choosing.",
    ),
    "structured": (
        "Write a complete generation prompt from this brief. Structure it "
        "as subject first, then setting, materials, lighting, mood and "
        "rendering style, in one flowing paragraph.\n\nBrief: {prompt}",
        _EMPTY + " Structure it as subject first, then setting, materials, "
        "lighting, mood and rendering style.",
    ),
    "contextual": (
        "Rewrite the following prompt so it is optimised for the {model} "
        "generation model: favour the concrete visual vocabulary that model "
        "responds to, keep the subject and intent, and drop wording that "
        "does not change the image.\n\nPrompt: {prompt}",
        "Write a complete generation prompt for the {model} generation "
        "model, for an appealing scene of your choosing, using the concrete "
        "visual vocabulary that model responds to.",
    ),
    "contextual-v2": (
        "Rewrite the following prompt so it is optimised for the {model} "
        "generation model: favour the concrete visual vocabulary that model "
        "responds to, keep the subject and intent, and drop wording that "
        "does not change the image.\n\nPrompt: {prompt}",
        "Write a complete generation prompt for the {model} generation "
        "model, for an appealing scene of your choosing, using the concrete "
        "visual vocabulary that model responds to.",
    ),
    "inventive": (
        "Expand this short idea into a rich, imaginative generation prompt. "
        "Keep the core idea recognisable, and add concrete visual detail: "
        "setting, materials, lighting, atmosphere and one unexpected twist "
        "that makes the scene memorable.\n\nIdea: {prompt}",
        _EMPTY + " Make it imaginative, with one unexpected twist that makes the scene memorable.",
    ),
    "image-editing": (
        "Turn the following into one precise image-edit instruction: what "
        "changes, what stays exactly as it is, and the style the result "
        "should match. Keep it a single instruction a generation model can "
        "follow directly.\n\nEdit: {prompt}",
        "There is no edit to phrase. Write one precise image-edit "
        "instruction for a common, useful edit of your choosing.",
    ),
    "camera-language": (
        "Write the camera language for this shot sequence, straight from "
        "the shot data given. For each shot, write one block with: shot "
        "number and frames, facing, lens, height, move, what is in frame "
        "and where. Cover every shot in the brief, in order, and do not "
        "stop after the first shot. Use only the shot data given; do not "
        "invent shots, lenses, heights, or moves. After the last shot, add "
        "this standing line: 'Stand-ins and grey shapes are blocking "
        "placeholders; the look comes from the references.' If the brief "
        "describes a single still instead of a sequence, write the "
        "single-still form: the still description, then its camera "
        "language underneath, then the standing line.\n\nShot data: {prompt}",
        "No shot data was given. Invent a simple three-shot sequence for "
        "an original scene and write its camera language for all three "
        "shots, in order: for each shot, shot number and frames, facing, "
        "lens, height, move, what is in frame and where, then the standing "
        "line: 'Stand-ins and grey shapes are blocking placeholders; the "
        "look comes from the references.'",
    ),
}

# Angle instructions for results past the first, cycled by index.
_ANGLES = (
    "Take a clearly different angle on it: change the composition and viewpoint.",
    "Take a clearly different angle on it: change the lighting and time of day.",
    "Take a clearly different angle on it: change the mood and atmosphere.",
    "Take a clearly different angle on it: change the era and colour palette.",
)

_TEMPERATURES = (0.7, 0.9, 1.0, 1.1, 1.2)

# Camera language keeps the shared output contract's honesty but not
# its shape: structured blocks, not one flowing paragraph, and a
# faithful temperature that never varies by result index.
_CAMERA_SYSTEM = (
    "You are Prompt Spark, a prompt-writing assistant for image and video "
    "generation models. Reply with only the finished camera language: no "
    "preamble, no quotation marks, no explanation. Keep every shot "
    "faithful to the shot data given: never invent a shot, lens, height, "
    "or move."
)
_CAMERA_TEMPERATURE = 0.3

MODES = frozenset(_TEMPLATES)


def spark_messages(mode, prompt, *, model_id=None, index=0):
    """One chat request for one Spark result: (system, user, temperature).

    `index` is the result's position within its request (0-based); it
    drives the temperature ladder and, from the second result on, the
    angle instruction. An empty prompt is legitimate for the creation
    modes and uses their invent-a-scene form.
    """
    if mode not in _TEMPLATES:
        raise ValueError("Choose a supported Prompt Spark mode")
    if not isinstance(prompt, str):
        raise ValueError("Prompt must be text")
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ValueError("Result index must be a nonnegative integer")
    with_brief, without_brief = _TEMPLATES[mode]
    template = with_brief if prompt.strip() else without_brief
    user = template.format(prompt=prompt.strip(), model=model_id or "the target")
    if mode == "camera-language":
        return _CAMERA_SYSTEM, user, _CAMERA_TEMPERATURE
    if index > 0:
        user += "\n\n" + _ANGLES[(index - 1) % len(_ANGLES)]
    temperature = _TEMPERATURES[min(index, len(_TEMPERATURES) - 1)]
    return _SYSTEM, user, temperature


def translate_messages(text):
    """One chat request translating `text` into English: (system, user, temperature)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Provide only the nonempty prompt to translate")
    system = (
        "You are a translator. Reply with only the English translation: "
        "no preamble, no quotation marks, no explanation. Preserve names, "
        "numbers and formatting exactly."
    )
    return system, text, 0.3
