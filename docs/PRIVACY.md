# Privacy and data handling

This extension runs AI features on an endpoint you configure: a model
server on your own machine, or a public API of your choice. There is
no account with the extension's authors, no telemetry, and no update
check. This page describes what the extension sends, where it sends
it, and what stays on your machine.

## What leaves your machine, and when

- Blockout and Prompt Spark send your prompt text (and, for Blockout,
  the current plan when you refine it) only to the endpoint you
  configure, and only when you ask for a design, a refinement or a
  prompt action. Nothing is sent while you type.
- Test connection asks that same endpoint for its model list.
- Nothing else leaves your machine. The extension sends no usage
  data, no crash reports and no analytics, and it never contacts
  its authors.
- If your endpoint runs on this machine (the local presets), the
  prompts above never leave the machine at all: the extension talks
  to 127.0.0.1.

## Where it goes

Prompts go only to the endpoint you configure in the extension
preferences. The built-in presets name http://127.0.0.1 servers
(mlx-serve, LM Studio, Ollama on this machine), https://api.openai.com
and https://openrouter.ai; a custom preset sends to whatever address
you type. Your API key, if the endpoint needs one, is sent only to
that endpoint. The extension has no other network destination; the
github.com addresses in the source are documentation links in
comments and are never contacted.

Blender's own Online Access setting still applies to public
endpoints: with it off, the extension refuses to call a public
endpoint. Local endpoints (127.0.0.1, localhost and private network
addresses) work with Online Access off, because nothing leaves the
machine or the local network.

## What is stored on your machine

- Preferences - the endpoint address, model name, API key, output
  folder and MCP settings - are saved by Blender in userpref.blend,
  like any add-on's preferences.
- Job records for Blockout and Prompt Spark are kept in the
  extension's state folder (local-jobs.sqlite3 and a local-provider
  folder of job JSON files), so finished work survives a restart.
- Generated plans and prompt results are text in those same job
  records. Files you export land in your chosen Output Folder.
- The Clipboard is used only when you copy an error or an MCP
  setup snippet yourself.

## The local MCP server

The MCP server listens on 127.0.0.1 only, so agents on this machine
can drive Blender. It starts only when you start it (or launch
Blender's MCP command), and it serves scene and object tools. Letting
a connected agent run Python inside Blender is off by default and is
a separate preference; turn it on only for agents you trust.

## Terms

The extension is free software under the GPL-3.0-or-later license.
Your endpoint's own terms govern what you send to it: a local server
keeps everything on your machine, while a public API receives your
prompts under that provider's policies.
