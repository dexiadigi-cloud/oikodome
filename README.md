<p align="center">
  <a href="https://oikodome.si/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/images/oikodome-wordmark-white.png">
      <img src="docs/images/oikodome-wordmark-black.png" height="80" alt="Oikodome">
    </picture>
  </a>
</p>
<h1 align="center">Oikodome for Blender</h1>
<p align="center">
  <a href="LICENSE"><img alt="Licence GPL-3.0-or-later" src="https://img.shields.io/badge/license-GPL--3.0--or--later-blue"></a>
  <img alt="Blender 5.0 and later" src="https://img.shields.io/badge/Blender-5.0%2B-orange">
</p>

**Experimental.** Oikodome for Blender runs AI scene blockout and prompt tools
on your own AI endpoint: a local model on your machine (mlx-serve, LM Studio,
Ollama) or any OpenAI-compatible API (OpenAI, OpenRouter, a custom base URL).
There is no Oikodome account, no hosted service and no credit system. Jobs on
a local endpoint run free on that endpoint. This is a Python extension,
licensed GPL-3.0-or-later. Read the
[known limitations](docs/KNOWN_LIMITATIONS.md) before relying on a workflow.

## Requirements

- Blender 5.0 or later, as declared in the [extension manifest](oikodome/blender_manifest.toml).
- An OpenAI-compatible endpoint. Presets cover mlx-serve ("Our stack (mlx-serve
  on this machine)"), LM Studio, Ollama, OpenAI, OpenRouter and Custom.
  Loopback and private-LAN endpoints work with Blender's **Allow Online
  Access** off; public endpoints respect that setting.
- A local endpoint needs no API key. Hosted presets need your own key, kept in
  the extension's preferences.

## Install

1. Get `oikodome-<version>.zip` from a release and keep it zipped.
2. Drag the ZIP onto a Blender window, or use Edit > Preferences >
   Get Extensions > Install from Disk.
3. Open Edit > Preferences > Add-ons > Oikodome. Pick a preset, set the
   endpoint and model, press **Test connection**, and choose an Output Folder.
4. A ZIP copy does not update itself. Reinstall from disk for a new version.
   A native extension repository is not published yet.

## Quick start

In the 3D viewport, press **N** and open **Oikodome**.

- **Blockout:** describe a scene and press **Design blockout**. When the quote
  is ready, **Generate plan** approves it (on a public endpoint, Oikodome
  charges nothing but your endpoint bills externally), then
  **Build plan** applies the plan to the scene. **Refine blockout** revises
  the current plan in words. See the [user guide](docs/USER_GUIDE.md#blockout).
- **Prompt Spark:** write a prompt, then **New**, **Rewrite** or **Translate**.
  When the quote is ready, **Run** generates the prompt into the same field.
  See the [user guide](docs/USER_GUIDE.md#prompt-spark).
- **Jobs:** the Jobs panel lists saved local jobs. **Inspect saved jobs**
  re-reads them from local storage, including jobs left needing review.
  See the [user guide](docs/USER_GUIDE.md#jobs).
- **Agents (MCP):** the Agents panel starts the local MCP server. See
  [Agents (MCP)](#agents-mcp).

While a job runs, the panel shows its phase (asking, writing, reading),
seconds elapsed, and a **Cancel** button. Cancel stops the panel waiting; it
cannot unsend a request that already went out.

## Agents (MCP)

The local `oikodome-blender` server connects an authorized agent to the open
scene. The default endpoint is `http://127.0.0.1:9876/mcp`. It needs no
credential, so any program on this computer can connect, and it never leaves
this machine. Connected agents can read the scene and use the extension's
tools; arbitrary Python execution is a separate opt-in permission, disabled
by default.

**Agents (MCP)** shows its status. Its **Connect** buttons write the server
into Claude Code, Codex, Cursor or Claude Desktop, and **Any MCP client**
copies the generic setup (Streamable HTTP, no auth) for any other client,
including free ones such as Opencode, Goose and MCP Inspector. Starting the
server needs **Allow Online Access** on (Preferences > System > Network);
the server itself still serves loopback only.

Use the [MCP reference](docs/MCP.md) for complete client setup, tool
contracts, security controls and headless configuration. The headless entry
point is:

```sh
blender --background scene.blend --command oikodome_blender
```

## What leaves your machine

Prompts and scene data go to your configured endpoint, and nowhere else the
extension chooses. A loopback endpoint never leaves your machine. A public
endpoint follows that provider's handling; use a provider you trust with the
prompts you send. Saved prompts, job state and media remain in Blender
preferences, extension storage or output files. Read
[Privacy and data handling](docs/PRIVACY.md) for destinations, storage and
current limits.

## Documentation

Start with the [user guide](docs/USER_GUIDE.md),
[known limitations](docs/KNOWN_LIMITATIONS.md) and
[changelog](CHANGELOG.md). A standalone HTML handbook ships with each
release. The [storyboard playbook](docs/STORYBOARD.md) covers the
blockout-first storyboard workflow.

## Support

Use [Support](SUPPORT.md) for bug reports and feature requests, and the
information to include. There is no Scenario support channel for this fork:
Scenario is the upstream project this fork was adapted from, not its
operator. Report vulnerabilities privately as [Security](SECURITY.md)
describes; do not open a public issue.

## Development

Read [Contributing](CONTRIBUTING.md) for the pinned environment, local checks
and the isolated Blender test loop. [AGENTS.md](AGENTS.md) is the canonical
conventions contract for humans and agents. Offline tests need no account.
Live smoke tests need a running endpoint and explicit authorization.

## Licence

First-party extension code is free software: you can redistribute it and/or
modify it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or (at your
option) any later version. It is distributed WITHOUT ANY WARRANTY; see
[LICENSE](LICENSE) for the full text. Upstream source headers keep their
original Scenario Inc. copyright as attribution for the adapted code; they
do not make this fork a Scenario product. Bundled dependencies and assets
retain their original licences and notices; see [LICENSES](oikodome/LICENSES).

The GPL grants no trademark rights: "Oikodome", its logo and wordmark belong
to Jeremiah Lee, and Blender is a registered trademark of the Blender
Foundation; this extension is not affiliated with or endorsed by the Blender
Foundation. See [TRADEMARKS.md](TRADEMARKS.md).

### Acknowledgements

The local MCP design acknowledges
[Blender Lab's blender_mcp project](https://projects.blender.org/lab/blender_mcp)
(GPL-3.0-or-later, Blender Authors) as a design reference.
Its [project page](https://www.blender.org/lab/mcp-server/) describes
the upstream implementation, which uses a separate stdio MCP server and TCP
connection to its Blender add-on. This extension implements loopback HTTP,
main-thread tool dispatch and an opt-in Python gate.

The [SPZ reader](oikodome/core/scene/spz.py) reads
[Niantic's SPZ Gaussian splat format](https://github.com/nianticlabs/spz).
The [MCP protocol module](oikodome/mcp/protocol.py) supports protocol revisions
2025-06-18, 2025-03-26 and 2024-11-05.
