# codex-models-only

Local CLIProxyAPI v8 response-interceptor plugin for `cliproxyapi-personal` on `m6` and `m6-2`.

## Behavior

- Intercepts only `response.intercept_after` where `Kind == "model_list"` and `SourceFormat == "openai"` and the JSON payload has a top-level `"models"` array without `"data"` (i.e. Codex client catalog requests `GET /v1/models?client_version=...` and `GET /v1/models/<id>?client_version=...`).
- Calls the CLIProxyAPI host callback `host.auth.models` and keeps only entries whose `slug` is registered under an allowed provider (`allowed-providers`, default `["codex"]`).
- Preserves the upstream effort list. A model can include Persistent instructions even when its proxy route rejects the mode.
- Leaves standard OpenAI `GET /v1/models`, Anthropic/Claude `GET /v1/models`, Gemini `GET /v1beta/models`, Grok model listings, and all inference endpoints untouched.
- Fails open (logs a warning via `host.log` and leaves the catalog unfiltered) if the host callback fails.

## Build and test

```sh
cd tools/codex-models-only
CGO_ENABLED=1 go test -v .
CGO_ENABLED=1 go build -buildmode=c-shared -o ./codex-models-only.so .
rm -f ./codex-models-only.h
# Install the verified build on each hub, standby first.
install -m 0600 ./codex-models-only.so ~/cliproxyapi/personal/plugins/linux/amd64/codex-models-only.so.new
mv ~/cliproxyapi/personal/plugins/linux/amd64/codex-models-only.so{.new,}
# Restart only after draining active streams.
systemctl --user restart cliproxyapi-personal.service
```
