# Security Policy

## Reporting a vulnerability

Do not report security vulnerabilities through public issues or pull
requests. Public reports can expose other users before a fix is available,
and copies may remain accessible after deletion.

There is no published security contact yet. Until the first public release
opens a tracker and a contact, hold the report: do not post exploit
details publicly, and pass it through the release channel you received
the build from. A published contact replaces this paragraph at release.

## What to include

Blender version, extension version, the endpoint preset involved (never an
API key), the exact steps, and the impact as you understand it. A minimal
reproduction is worth more than a severity label.

## Design notes that shape reports

- The local MCP server has no authentication by design: it binds loopback
  only (`127.0.0.1`), so only programs on the same machine can connect. Do
  not forward its port beyond loopback, and do not run it on a shared or
  untrusted machine as if it were authenticated.
- Arbitrary Python execution by connected agents is a separate opt-in,
  disabled by default. Turning it on hands the connected agent the same
  power as a script in your Blender.
- Prompts and scene data go to the endpoint you configure. A loopback
  endpoint never leaves the machine; a public endpoint follows that
  provider's handling. See [Privacy and data handling](docs/PRIVACY.md).
- Saved API keys live in the extension's preferences. Never paste one into
  a report, a screenshot, or a shared file.
