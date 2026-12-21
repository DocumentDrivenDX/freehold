# Qwen4 tailnet router

Run one small Go HTTP proxy container on a dedicated routing host. LiteLLM's
current documentation describes session affinity as a pre-call check compatible
with least-busy routing. The proxy here uses Go's standard-library reverse proxy
to keep chat payloads and event streams intact across different inference
servers and to make the slot lifetime, behavior when a pinned backend is full,
and retry boundary explicit. Existing keyed LiteLLM gateways can remain in place.

## Routing

Clients use `qwen4-35b-a3b` at `http://ROUTER_TAILSCALE_IP:18440/v1`
with a bearer key. The router only exposes the models catalog and chat
completions. It substitutes the upstream model name in each chat request.
It flushes SSE as received, including tool and reasoning deltas.

Send a stable `X-Session-Id` for each agent conversation. The first turn uses the
healthy backend with the lowest fraction of router slots in use, with round robin on ties. Follow-ups return to that backend
for up to 24 hours of idle time. A full pin waits for that backend if the queue has room.
The example configuration lets up to eight requests wait, each for up to eight
seconds. A full queue or an expired wait returns HTTP 429 with Retry-After.
Set both queue values to zero to disable waiting. A failed pin moves to an available
backend and stays there. Affinity lives in memory and resets with the container.
Without a session header, each call is placed independently.

A slot is reserved atomically and held until the upstream response finishes
or the client disconnects. The cap covers traffic through this router. Leave
headroom for any traffic that goes directly to a gateway. Start at one routed
request per backend until simultaneous work is measured with the live setup.
The models catalog is polled with each backend's bearer key. A failed
dial, including a dial timeout, or two consecutive failed probes take a
backend out of rotation. Three HTTP 500 or 502–504 responses across at least
two sessions, with no intervening success or 30-second gap, give the backend
a 30-second cooldown. Three failures from one session trigger a tiny
authenticated inference probe when the backend has no active routed chats.
The router starts cooldown if that probe also returns 500 or 502–504.
After cooldown, both the model catalogue and the inference probe must
work before rejoin.

A failed dial or upstream 502–504 can use one alternate before headers.
An alternate after a transient gateway error preserves a healthy original
pin. Header timeouts return 504 without resending. A stream that breaks
after headers reaches the client as an interrupted response.

The router dials for up to two seconds. The per-model header and first body
byte deadlines default to 360 seconds. After the first body byte, 90 seconds
without upstream data ends the attempt. Individual downstream writes have
a rolling 20-second deadline. The router
admits at most 24 request bodies before reading them and caps each at 1 MiB.
It forwards OpenAI-style generation and tool fields while stripping gateway
routing overrides such as `api_base` and `fallbacks`.

## Placement and rollback

- Router host. Copy the implementation into a dedicated directory on the host.
  Run the container on the host network. The router process binds only the
  configured Tailscale address and port.
  For rollback remove only this container. Keep its config and credentials in the
  dedicated directory if needed for recovery.
- First GPU host. Use the existing keyed gateway on TCP 4000 if already reachable
  over Tailscale. If loopback-only, use a dedicated tailnet TCP listener forwarding
  to port 4000. Disable only that listener for rollback.
- Laptop GPU host. Use a dedicated tailnet TCP listener on port 18441 forwarding
  to the existing keyed loopback gateway on port 4000. For rollback disable only
  this individual listener. Leave the raw engine and existing clients alone.
- Local Mac. Use a dedicated user LaunchAgent and a separate oMLX base directory
  for Qwen4, with a safe memory guard and a single concurrent request. Bind its
  keyed service to loopback on port 18442. Use a dedicated Tailscale TCP
  listener on the same port. For rollback disable this listener, then boot out
  only this LaunchAgent.
- Fourth host. The example includes a disabled Mac entry. Its owner must grant
  a private Tailscale path from the router to its keyed model endpoint, for
  example by sharing the node and granting the needed TCP access. The owner
  must supply the port, model ID and credential securely, and provide a way to
  administer the service or start it themselves. Measure it before enabling it.

Use only owner-readable runtime files for `config.json` and keys. Generate the
router key on the router host and store upstream credentials separately from it.
Keep the local config in the ignored `local/` directory if working in this
repository. Tailnet traffic is encrypted by Tailscale.

References for [LiteLLM routing](https://docs.litellm.ai/docs/routing) and
[Tailscale TCP Serve](https://tailscale.com/docs/reference/tailscale-cli/serve).

## Run the container

Choose a private, owner-only directory on the router host. Copy `router.go`,
`Dockerfile`, `.dockerignore`, and `config.example.json` into it. Create a
`runtime/` subdirectory and use the example to write `runtime/config.json`
with the host's actual Tailscale IP and keyed gateway endpoints. Keep the
`/run/router/` paths in that config for the read-only container mount.

```sh
umask 077
mkdir -p runtime
test -s runtime/router.key || openssl rand -hex 32 > runtime/router.key
cp /etc/ssl/certs/ca-certificates.crt ca-certificates.crt
CGO_ENABLED=0 GOTOOLCHAIN=local go build -trimpath -ldflags='-s -w' -o router router.go
docker build -t freehold-qwen4-router:1.3.0 .
docker run -d --name freehold-qwen4-router --network host --restart unless-stopped \
  --user "$(id -u):$(id -g)" --read-only --cap-drop ALL \
  --security-opt no-new-privileges --cpus 1 --memory 256m --memory-swap 256m \
  --pids-limit 64 --env GOMEMLIMIT=192MiB \
  --log-opt max-size=5m --log-opt max-file=2 \
  --mount "type=bind,src=$PWD/runtime,dst=/run/router,readonly" \
  freehold-qwen4-router:1.3.0
```

Provision the upstream key files for enabled entries before launching the
container. Verify a secured client can reach `/v1/models` and that the same
request without a key receives HTTP 401. Roll back with
`docker rm -f freehold-qwen4-router`.

On the laptop, use `tailscale serve --bg --tcp=18441 tcp://127.0.0.1:4000`.
Roll back this listener with `tailscale serve --tcp=18441 off`.

On macOS, run `python3 install-mac-backend.py /path/to/installed/model`, then
`tailscale serve --bg --tcp=18442 tcp://127.0.0.1:18442`. The installer creates
`~/.local/share/freehold-qwen4-backend/backend.key` and stores the same key
in its private oMLX settings. The default oMLX process memory ceiling is 64 GB,
with idle unload after five minutes. If the local checkpoint requires its
bundled Python code, pass `--trust-model-code` only after approving that
code for the specific checkpoint. Roll back with these commands.

```sh
tailscale serve --tcp=18442 off
launchctl bootout "gui/$(id -u)/org.freehold.qwen4-backend"
rm "$HOME/Library/LaunchAgents/org.freehold.qwen4-backend.plist"
```

## Try the router in Pi

For a separate test profile, set `PI_CODING_AGENT_DIR` to a private directory
with the following `models.json`. Replace the example address. Set
`QWEN4_ROUTER_KEY` from the owner-only key file in the environment of the Pi
process. Pass `-e /path/to/pi-affinity.ts` so Pi 0.66 sends its session ID per
turn. The extension applies to the `freehold-router` provider.

```json
{
  "providers": {
    "freehold-router": {
      "baseUrl": "http://ROUTER_TAILSCALE_IP:18440/v1",
      "api": "openai-completions",
      "apiKey": "QWEN4_ROUTER_KEY",
      "models": [
        {
          "id": "qwen4-35b-a3b",
          "name": "Qwen4 router",
          "reasoning": true,
          "contextWindow": 114688,
          "maxTokens": 8192,
          "compat": {
            "supportsDeveloperRole": false,
            "thinkingFormat": "qwen-chat-template",
            "maxTokensField": "max_tokens"
          }
        }
      ]
    }
  }
}
```

Run the local stand-in suite with `python3 test_router.py`. Run
`python3 benchmark.py CONFIG PROMPT` from a trusted client with direct and
routed access. Use an owner-only config copy with key-file paths resolved on
that client. The benchmark warms each path, alternates direct and routed
samples, and reports median time to first generated token and decode rate.

To set the Pi default after validating the router and checking that the
machine's active Pi sessions have finished, run the installer with a 0600
client key file. It preserves existing providers and backs up changed profile
files. Pi reads its key at request time from owner-only local state outside the Pi
profile, so a Git-backed profile does not hold credentials or snapshots. A
tracked `models.json` can still include the private endpoint and a local
key-file path, so exclude those values from public commits. Use the rollback
directory printed by the installer.

```sh
python3 install-pi-router.py install http://ROUTER_TAILSCALE_IP:18440/v1 /path/to/router.key
python3 install-pi-router.py rollback /path/to/private/state/router-backups/before-router-EXAMPLE
```

Update an existing Qwen4 router catalog without rewriting the default,
credential, affinity extension, or other provider entries:

```sh
python3 install-pi-router.py update-qwen4-limits
```

The catalog advertises 114,688 context tokens and reserves 8,192 output
tokens. That leaves headroom below the smallest verified engine window of
131,072 for token-estimation error. Pi's project settings can override
the global default configured by the installer. On a host without Pi, the installer exits before editing the
profile.

## Restrict any raw QEngine listener

If a GPU host already publishes the raw engine on all interfaces, the router
can use the keyed gateway while the raw port is tightened in a maintenance
window. In the active Compose service, change the raw engine port mapping
from `8232:8080` to `127.0.0.1:8232:8080`. Check the keyed gateway's upstream
path first. A gateway in another container can use the engine's name and
port 8080 on their shared Docker network. Keep the keyed gateway reachable on
its existing route.

Recreate only the engine service after direct sessions have drained and
restart approval is granted. Verify raw port 8232 responds from localhost
and is unreachable from both a LAN peer and a tailnet peer. Verify the keyed
gateway still serves the model. Restore the previous mapping and recreate
only the engine service if rollback is needed.

## Measure concurrent capacity

With existing clients idle, permit the candidate concurrency on the router and
run one wave for each prompt size. Run on a trusted client with the router
configuration and its owner-only bearer key accessible. A wave pins to the
selected backend, starts requests together, and reports each request's prompt
and output tokens, time to first generated token, and decode rate. The overall
rate includes prefill and is total output tokens divided by wave duration.
The long workload uses a unique prefix and verifies at least 16,384 input
tokens from the upstream usage report.

```sh
python3 load_benchmark.py CONFIG BACKEND short 1
python3 load_benchmark.py CONFIG BACKEND long 1
```

Repeat at 2, 4, and 8 while both shapes pass without errors and every
request decodes at 60 tokens/sec or faster. Sample GPU memory on the
inference host during each wave. Set the production cap to the highest
concurrency that passed both shapes.

## Read backend telemetry

Send `GET /v1/status` with the same bearer key as a chat request. The response
includes `started_at` and `observed_at`. Counters start over with each router
process, and intentionally sleeping or powered-off backends appear as down.

The top-level `queue` object reports slot-wait timings and router-only
rejection counts. `queue.wait` has `samples`, `total_ms`, and `max_ms` for
requests that parked waiting for a backend slot, including failed waits.
`queue.rejections` reports `admission_full`, `queue_timeout`, `queue_full`,
`pin_busy`, and `no_backend` counts for HTTP 429/503 responses. Each rejection
also logs `chat rejected status=<code> reason=<reason> model=<handle>`.

For each enabled backend the endpoint reports:

- Up status, last successful model probe, current down interval start, and
  cumulative unavailable milliseconds including the current interval. Initial
  startup counts as unavailable until the first successful probe.
- Probe counts for success, timeout, unreachable, model missing, and other
  failures such as a rejected key or invalid model catalog response.
- Chat attempt counts for success, timeout, unreachable, upstream HTTP
  502–504, and other failures. Each attempted backend gets its own count
  when a request fails over. Router-only queue rejections are excluded.
- First upstream body byte and total attempt timings, each with a sample
  count, sum, and maximum in milliseconds. Attempts that receive no body
  are excluded from first-byte timings. Queue time is excluded from both and
  reported separately under the top-level `queue.wait` timings.
- Prompt, output, and total token counts from successful responses with
  reported usage. When present, `prompt_tokens_details.cached_tokens` is
  summed separately. The snapshot counts known and unknown cache reports
  and returns a null total until a response reports a value. An explicit
  zero is a known sample. Output tokens per second divides the output tokens by
  the summed request time for those samples, including prefill. The
  collector observes OpenAI-style SSE data lines up to 256 KiB or a
  non-streamed JSON response up to 1 MiB. Requests can still stream or
  receive larger responses while the collector skips the oversized sample.

Telemetry stays in memory. The endpoint does not return credentials,
prompts, completion text, session IDs, or upstream error bodies.

## Route Qwen3.5-9B separately

The router selects a pool by the exact public model handle. Every backend
requires an explicit `route` and a `model` for the upstream ID. A backend
endpoint can belong to one pool. To migrate a Qwen4-only config, set each
backend's `route` to `qwen4-35b-a3b` and retain its upstream `model`.
A Qwen4 entry in `models` carries its own queue configuration. Move the
top-level queue values into that entry during migration. The router rejects
a mix of top-level queue settings and an explicit Qwen4 policy. `/v1/models` lists known handles, and `/v1/status`
labels each backend with its handle.

Pins, queue slots, concurrency selection, and failover stay within a pool.
The same session ID can have a different pin for each model. Unknown models
return 404, all slots occupied can return 429, and an unavailable pool returns
503. Pins and counters reset when the router restarts.

The example below puts the light model handle, context, output limit and backend concurrency in configuration. Use the deployment’s selected model and limits.

| Setting | Value |
| --- | ---: |
| Concurrent requests | 2 |
| Waiting requests | 4 |
| Queue deadline | 8 seconds |
| Upstream attempt deadline | 480 seconds |
| Context enforced by the engine | 65,536 tokens |
| Output limit | 8,192 tokens |

The attempt deadline includes prefill and streaming. The default HTTP response-header and first body byte deadlines are
360 seconds. Together these leave room for a
measured cold prefill of about 75 seconds and subsequent generation. On the
configured pool, the router validates output limits and sends the lower of
any supplied OpenAI output limits as `max_tokens`. The llama.cpp service
retains its server-side reasoning budget. Keep its bearer key in a separate
owner-only file on the router host.

After the router advertises the model, update an idle Pi profile with the
following commands. The installation retains the existing Qwen4 default
and provider settings, and updates the affinity extension in the same pass.
The request hook stamps the session ID on each provider request.
[Pi provider hook documentation](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md#before_provider_headers)

```sh
python3 install-pi-router.py add-model qwen3.5-9b --name "Qwen3.5 9B router" \
  --context-window 65536 --max-tokens 8192 --thinking-format qwen-chat-template
pi --model freehold-router/qwen3.5-9b --thinking low
```

Use the printed snapshot with `install-pi-router.py rollback SNAPSHOT` to
restore the model list and prior extension. Running the command again is
idempotent.

During the live check, send both handles with the same session header and
verify each response header names a backend from the requested pool. Verify
an unknown handle gets 404. The local suite forces both pools full or down
independently and verifies no cross-model attempts. For cache verification,
compare three successive turns from one pinned session with an equally long
fresh prompt if an engine does not report cached tokens.

## Rotate the client key

Build and validate the new image and configuration with
`router --check-config CONFIG.json` before an idle maintenance window.
Deploy first with the existing key. Verify health and chat requests before
changing credentials. Keep a mode-0600 copy of the exact legacy config
known to start on the old image. Preserve the legacy image tag and image ID
before building the release under a new tag.

Generate a fresh owner-only key on the router host. Before migrating Pi
clients, make a separate rollback config from that legacy copy by replacing
only its `keyFile` with the new key path. Keep its original schema, image,
published endpoint, and upstream key paths. Validate that legacy image
and config with the new key on an isolated loopback listener so the rollback
continues to authenticate migrated clients.

On the new image, set `keyFile` to the new file and `previousKeyFile` to the
old file during migration. Check the config again before restart. Both keys
work during this interval. While clients are split between keys, keep a
known-good dual-key image and config for rollback. Version 1.2.0 accepts
one key, so a rollback to that version is available after every client has
switched to the new key, or before the first client switches.

Transfer the new key over an encrypted channel without displaying it.
On each idle Pi machine, use `install-pi-router.py rotate-key KEY_FILE`
and verify the profile with a real request. The installer replaces the
router credential and its file reference, preserving the model list and
settings. Leave the overlap in place while a client is unreachable. After all clients pass, remove `previousKeyFile` from the router
config during an idle restart. Verify a request with the retired key gets
401 and a request with the new key succeeds. Use `retire-profile-key`
with the retired key's SHA-256 to remove any matching legacy profile copy.

Rollbacks preserve existing symlinks by writing to their targets. New
snapshots record the original mode and presence of each file. Rollback
stops when the snapshot is incomplete or the live files have changed.
Undo newer catalog updates first if restoring an older snapshot. For
an older snapshot, verify missing entries were absent before passing
`--legacy-missing-was-absent`. If a rollback predates key rotation, restore
the approved current credential before using the profile.
