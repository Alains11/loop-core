# Loop plugin marketplace spec

A Loop plugin is any Operate / Verify / Govern agent packaged as a
directory with a `loop-plugin.json` manifest. The marketplace is a
single JSON index listing plugin manifests and where each package
lives. Everything here is implemented stdlib-only in
`loop_core.plugins` with a `loop-plugins` CLI; no server is required —
an index is a file, or the same file served over http(s).

## Manifest: `loop-plugin.json`

| Field | Required | Rules |
|---|---|---|
| `name` | yes | Slug: lowercase `[a-z0-9]` and hyphens, max 64 chars. Doubles as the install directory name, so it can never contain a path separator. |
| `version` | yes | Semver-ish `X.Y.Z`, optional `-prerelease` / `+build`. |
| `description` | yes | Non-empty, max 500 chars. |
| `pillar` | yes | `operate` \| `verify` \| `govern` (same vocabulary as the trace contract). |
| `entrypoint` | yes | `module:callable`, both dotted identifier paths, e.g. `app.main:main`. |
| `capabilities` | no, default `[]` | Unique dotted slugs the plugin claims, e.g. `email.read`, `traces.emit`. Declarative today; a host may gate on them later. |
| `min_loop_core` | no, default `0.1.0` | Oldest `loop-core` the plugin works with. Checked with `is_compatible()`. |
| `author` | no, default `""` | Display name. |
| `license` | no, default `""` | SPDX-ish identifier, e.g. `MIT`. |
| `homepage` | no, default `""` | http(s) URL. |
| `source` | index entries only | Where the package lives; see below. A package's own manifest normally omits it. |

Unknown fields are rejected, so typos fail loudly instead of being
silently ignored. `validate_manifest()` returns a normalized copy with
defaults filled in and raises `ValueError` naming the exact violation.

```json
{
  "name": "ai-email-admin-agent",
  "version": "0.1.0",
  "description": "Operate agent for email and calendar workflows.",
  "pillar": "operate",
  "entrypoint": "app.main:main",
  "capabilities": ["email.read", "email.draft", "traces.emit"],
  "min_loop_core": "0.1.0",
  "author": "Al Pierre",
  "license": "MIT",
  "homepage": "https://github.com/Alains11/ai-email-admin-agent"
}
```

## Marketplace index

```json
{"version": 1, "plugins": [ <manifest + source>, ... ]}
```

`source` is one of:

- `{"type": "github", "url": "https://github.com/owner/repo", "ref": "main"}`
  (`ref` optional)
- `{"type": "local", "path": "plugins/my-agent"}` — relative to the
  index file, or absolute. Local sources install directly.
- `{"type": "url", "url": "https://…"}` — a hosted package location.

A bare string source is accepted and normalized (http(s) → `github` if
it points at github.com, else `url`; anything else → `local`).
Duplicate plugin names in one index are rejected.

The bundled sample index is [`marketplace/index.json`](../marketplace/index.json):
the three Operate agents (email, stock earnings, travel card), one
Verify agent (`ai-qa-website-tester`), and one Govern agent
(`ai-model-retrain-pipeline`), each sourced from its GitHub repo.

Loading (`load_index()`) accepts a local file, a directory containing
`index.json`, or an http(s) URL (5s timeout, 2 MB cap). With no
argument it checks `$LOOP_PLUGIN_INDEX`, then
`./marketplace/index.json`, then the index bundled beside the package.
Fetch/read/parse failures never raise: the result carries
`plugins=[]` and an `error` string, so list/search degrade gracefully.

## Install layout

```
~/.loop/plugins/            # or $LOOP_PLUGIN_DIR / --install-dir
  installed.json            # {"version": 1, "plugins": {name: record}}
  ai-email-admin-agent/     # copied package, manifest included
    loop-plugin.json
    ...
```

Each record in `installed.json` is the validated manifest plus
`installed_at` (UTC), `install_path`, and `source_path`.

Installing (`install_plugin()` / `install_from_index()` /
`loop-plugins install`) copies a **local** directory. For a
`github`/`url` index entry it refuses and names the URL: clone or
download the package yourself, then install from that directory. This
keeps the trust decision explicit and the implementation free of
download/extract attack surface until a hosted marketplace exists.

Guards:

- Names are strict slugs; the destination must resolve directly inside
  the install dir (no traversal, ever).
- Symlinks anywhere in the package are refused.
- An existing install is never overwritten without `force=True`
  (`--force`); replacement is staged in a temp dir and swapped in.
- When installing from an index, the package's own manifest must match
  the index entry on name/version/pillar/entrypoint.
- `__pycache__`, `.git`, and `*.pyc` are not copied.
- No pip installs and **no code execution on install** — nothing is
  imported. Code runs only when a host explicitly calls
  `load_plugin(name)`, which imports the entrypoint from the install
  dir. Treat installed plugins as trusted code: loading one is running
  it. There is no sandbox.

Uninstall removes the package directory and its registry record.

## CLI

```bash
loop-plugins list [--pillar operate|verify|govern] [--json]
loop-plugins search <query> [--pillar ...] [--json]
loop-plugins install <index-name | ./local-dir> [--force] [--json]
loop-plugins uninstall <name>
loop-plugins installed [--json]
loop-plugins validate <manifest.json | plugin-dir | index.json>
```

`--index` and `--install-dir` work before or after the subcommand.

## Open decisions (not in this spec yet)

- **Hosted index**: where a canonical index would live (GitHub Pages
  from this repo is the zero-infra option) and under what domain.
- **Signing/trust**: no signatures or publisher verification yet;
  trust is "you cloned it, you installed it". A hosted marketplace
  should add index signing and/or per-package checksums before any
  one-click remote install.
- **Remote install**: deliberately absent until the trust story
  exists; `github`/`url` sources are metadata for humans and future
  tooling.
