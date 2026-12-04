# Support

Oikodome for Blender is a fork maintained by Jeremiah Lee, adapted from
Scenario's Blender extension. This page says where to look and whom to ask.

## Using the extension

- Start with the [user guide](docs/USER_GUIDE.md) and its
  [known limitations](docs/KNOWN_LIMITATIONS.md).
- For endpoint setup, presets and the MCP server, see the
  [MCP reference](docs/MCP.md) and [Privacy and data handling](docs/PRIVACY.md).
- There is no account, billing or API-key support channel for this fork:
  there are no accounts to bill and no hosted service. Endpoint problems
  belong to the endpoint's own provider (mlx-serve, LM Studio, Ollama,
  OpenAI, OpenRouter, or your custom host).

## Reporting a bug

Include, in this order:

1. Blender version and operating system.
2. Extension version (Preferences > Add-ons > Oikodome).
3. The endpoint preset, endpoint URL host (not your API key), and model.
4. The exact steps, what you expected, and what happened instead.
5. The panel's status text and any error line, copied exactly.

Never post an API key, a credential, or a signed URL in a report. A public
issue tracker is not open yet; until the first public release, report
through the release channel you received the build from.

## Feature requests

Describe the workflow, not just the control: what you are making, where the
current lanes stop short, and what a good outcome looks like. Requests that
need a hosted service are out of scope for this fork by design.

## Security

Do not open a public issue for a vulnerability. See [Security](SECURITY.md).
