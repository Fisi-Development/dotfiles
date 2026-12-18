// Package main implements a CLIProxyAPI plugin that filters the Codex client
// model catalog (GET /v1/models?client_version=...) so it only returns models
// registered under Codex credentials, leaving OpenAI, Claude, Gemini, and Grok
// model listings and all inference endpoints untouched.
package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"sync"
)

const (
	pluginID            = "codex-models-only"
	pluginVersion       = "1.1.0"
	pluginSchemaVersion = uint32(10)

	methodPluginRegister        = "plugin.register"
	methodPluginReconfigure     = "plugin.reconfigure"
	methodPluginQuiesce         = "plugin.quiesce"
	methodPluginShutdown        = "plugin.shutdown"
	methodResponseIntercept     = "response.intercept_after"
	methodHostAuthModels        = "host.auth.models"
	methodHostLog               = "host.log"
	responseInterceptKindModels = "model_list"
)

type rpcEnvelope struct {
	OK     bool            `json:"ok"`
	Result json.RawMessage `json:"result,omitempty"`
	Error  *rpcError       `json:"error,omitempty"`
}

type rpcError struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

type pluginConfigField struct {
	Name        string   `json:"Name"`
	Type        string   `json:"Type"`
	Default     any      `json:"Default,omitempty"`
	EnumValues  []string `json:"EnumValues,omitempty"`
	Description string   `json:"Description,omitempty"`
}

type pluginMetadata struct {
	Name             string              `json:"Name"`
	Version          string              `json:"Version"`
	Author           string              `json:"Author"`
	GitHubRepository string              `json:"GitHubRepository"`
	Logo             string              `json:"Logo,omitempty"`
	ConfigFields     []pluginConfigField `json:"ConfigFields,omitempty"`
}

type pluginCapabilities struct {
	ResponseInterceptor bool `json:"response_interceptor"`
}

type pluginRegistration struct {
	SchemaVersion uint32             `json:"schema_version"`
	Metadata      pluginMetadata     `json:"metadata"`
	Capabilities  pluginCapabilities `json:"capabilities"`
}

type lifecycleRequest struct {
	ConfigYAML []byte `json:"config_yaml"`
}

type responseInterceptRequest struct {
	Kind         string `json:"Kind"`
	SourceFormat string `json:"SourceFormat"`
	Body         []byte `json:"Body"`
	StatusCode   int    `json:"StatusCode"`
}

type responseInterceptResponse struct {
	Body []byte `json:"Body,omitempty"`
}

type hostAuthModels struct {
	ID        string   `json:"id"`
	AuthIndex string   `json:"auth_index"`
	Provider  string   `json:"provider"`
	Models    []string `json:"models"`
}

type hostAuthModelsResponse struct {
	Credentials []hostAuthModels `json:"credentials"`
}

var (
	cfgMu            sync.RWMutex
	allowedProviders = map[string]struct{}{"codex": {}}

	// hostCallFn is swapped in unit tests.
	hostCallFn = invokeHostRPC
)

func handleMethod(method string, request []byte) ([]byte, error) {
	switch method {
	case methodPluginRegister, methodPluginReconfigure:
		if err := applyConfig(request); err != nil {
			return errorEnvelope("invalid_config", err.Error()), nil
		}
		return okEnvelope(buildRegistration())
	case methodPluginQuiesce, methodPluginShutdown:
		return okEnvelope(map[string]any{})
	case methodResponseIntercept:
		return interceptResponse(request)
	default:
		return errorEnvelope("unknown_method", "unknown method: "+method), nil
	}
}

func buildRegistration() pluginRegistration {
	return pluginRegistration{
		SchemaVersion: pluginSchemaVersion,
		Metadata: pluginMetadata{
			Name:             pluginID,
			Version:          pluginVersion,
			Author:           "royalaid",
			GitHubRepository: "https://github.com/royalaid/dotfiles",
			ConfigFields: []pluginConfigField{
				{
					Name:        "allowed-providers",
					Type:        "array",
					Default:     []string{"codex"},
					Description: "Provider keys kept in Codex client model catalogs (/v1/models?client_version=...).",
				},
			},
		},
		Capabilities: pluginCapabilities{
			ResponseInterceptor: true,
		},
	}
}

func applyConfig(request []byte) error {
	providers := []string{"codex"}
	if len(request) > 0 {
		var lifecycle lifecycleRequest
		if err := json.Unmarshal(request, &lifecycle); err != nil {
			return err
		}
		if parsed := parseAllowedProvidersYAML(string(lifecycle.ConfigYAML)); len(parsed) > 0 {
			providers = parsed
		}
	}

	next := make(map[string]struct{}, len(providers))
	for _, p := range providers {
		if norm := strings.ToLower(strings.TrimSpace(p)); norm != "" {
			next[norm] = struct{}{}
		}
	}
	if len(next) == 0 {
		next["codex"] = struct{}{}
	}

	cfgMu.Lock()
	allowedProviders = next
	cfgMu.Unlock()
	return nil
}

// parseAllowedProvidersYAML extracts an optional `allowed-providers` string
// list from the plugin's YAML config block without pulling in external deps.
// Supports both inline YAML arrays (`allowed-providers: [codex]`) and block
// lists (`allowed-providers:\n  - codex`).
func parseAllowedProvidersYAML(raw string) []string {
	lines := strings.Split(raw, "\n")
	var out []string
	inBlock := false
	keyIndent := 0

	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		if trimmed == "" || strings.HasPrefix(trimmed, "#") {
			continue
		}
		indent := len(line) - len(strings.TrimLeft(line, " \t"))

		if inBlock {
			if strings.HasPrefix(trimmed, "-") && indent >= keyIndent {
				item := strings.TrimSpace(strings.TrimPrefix(trimmed, "-"))
				item = unquoteScalar(stripInlineComment(item))
				if item != "" {
					out = append(out, item)
				}
				continue
			}
			inBlock = false
		}

		colon := strings.IndexByte(trimmed, ':')
		if colon <= 0 {
			continue
		}
		key := strings.TrimSpace(trimmed[:colon])
		if key != "allowed-providers" {
			continue
		}
		rest := strings.TrimSpace(stripInlineComment(trimmed[colon+1:]))
		if rest == "" {
			inBlock = true
			keyIndent = indent
			continue
		}
		if strings.HasPrefix(rest, "[") && strings.HasSuffix(rest, "]") {
			inner := strings.TrimSpace(rest[1 : len(rest)-1])
			if inner == "" {
				continue
			}
			for _, part := range strings.Split(inner, ",") {
				if val := unquoteScalar(strings.TrimSpace(part)); val != "" {
					out = append(out, val)
				}
			}
		} else if val := unquoteScalar(rest); val != "" {
			out = append(out, val)
		}
	}
	return out
}

func stripInlineComment(s string) string {
	inSingle := false
	inDouble := false
	for i := 0; i < len(s); i++ {
		switch s[i] {
		case '\'':
			if !inDouble {
				inSingle = !inSingle
			}
		case '"':
			if !inSingle {
				inDouble = !inDouble
			}
		case '#':
			if !inSingle && !inDouble {
				return strings.TrimSpace(s[:i])
			}
		}
	}
	return s
}

func unquoteScalar(s string) string {
	s = strings.TrimSpace(s)
	if len(s) >= 2 && ((s[0] == '"' && s[len(s)-1] == '"') || (s[0] == '\'' && s[len(s)-1] == '\'')) {
		return strings.TrimSpace(s[1 : len(s)-1])
	}
	return s
}

func interceptResponse(request []byte) ([]byte, error) {
	var req responseInterceptRequest
	if err := json.Unmarshal(request, &req); err != nil {
		return okEnvelope(responseInterceptResponse{})
	}
	if req.Kind != responseInterceptKindModels || req.SourceFormat != "openai" {
		return okEnvelope(responseInterceptResponse{})
	}
	if req.StatusCode != 0 && req.StatusCode != http.StatusOK {
		return okEnvelope(responseInterceptResponse{})
	}
	if len(req.Body) == 0 {
		return okEnvelope(responseInterceptResponse{})
	}

	// Only touch Codex client model catalogs: {"models": [...]}.
	// Standard OpenAI /v1/models uses {"object": "list", "data": [...]}.
	var top map[string]json.RawMessage
	if err := json.Unmarshal(req.Body, &top); err != nil {
		return okEnvelope(responseInterceptResponse{})
	}
	if _, hasData := top["data"]; hasData {
		return okEnvelope(responseInterceptResponse{})
	}
	rawModels, hasModels := top["models"]
	if !hasModels {
		return okEnvelope(responseInterceptResponse{})
	}

	var entries []json.RawMessage
	if err := json.Unmarshal(rawModels, &entries); err != nil {
		return okEnvelope(responseInterceptResponse{})
	}

	allowedSlugs, err := fetchAllowedModelSlugs()
	if err != nil {
		logHostWarning(fmt.Sprintf("%s: host.auth.models failed, leaving catalog unfiltered: %v", pluginID, err))
		return okEnvelope(responseInterceptResponse{})
	}

	filtered := make([]json.RawMessage, 0, len(entries))
	for _, entry := range entries {
		var meta struct {
			Slug string `json:"slug"`
		}
		if err := json.Unmarshal(entry, &meta); err != nil {
			continue
		}
		if _, keep := allowedSlugs[strings.TrimSpace(meta.Slug)]; keep {
			filtered = append(filtered, advertisePersistent(entry))
		}
	}

	encodedModels, err := json.Marshal(filtered)
	if err != nil {
		return okEnvelope(responseInterceptResponse{})
	}
	top["models"] = encodedModels

	encodedBody, err := json.Marshal(top)
	if err != nil {
		return okEnvelope(responseInterceptResponse{})
	}

	return okEnvelope(responseInterceptResponse{Body: encodedBody})
}

func fetchAllowedModelSlugs() (map[string]struct{}, error) {
	raw, err := hostCallFn(methodHostAuthModels, []byte("{}"))
	if err != nil {
		return nil, err
	}
	var env rpcEnvelope
	if err := json.Unmarshal(raw, &env); err != nil {
		return nil, fmt.Errorf("decode host.auth.models envelope: %w", err)
	}
	if !env.OK {
		msg := "host.auth.models returned error"
		if env.Error != nil && env.Error.Message != "" {
			msg = env.Error.Message
		}
		return nil, fmt.Errorf("%s", msg)
	}
	var payload hostAuthModelsResponse
	if err := json.Unmarshal(env.Result, &payload); err != nil {
		return nil, fmt.Errorf("decode host.auth.models result: %w", err)
	}

	cfgMu.RLock()
	providers := allowedProviders
	cfgMu.RUnlock()

	slugs := make(map[string]struct{})
	for _, cred := range payload.Credentials {
		prov := strings.ToLower(strings.TrimSpace(cred.Provider))
		if _, ok := providers[prov]; !ok {
			continue
		}
		for _, m := range cred.Models {
			if id := strings.TrimSpace(m); id != "" {
				slugs[id] = struct{}{}
			}
		}
	}
	return slugs, nil
}

func logHostWarning(msg string) {
	payload, err := json.Marshal(map[string]any{
		"level":   "warn",
		"message": msg,
	})
	if err != nil {
		return
	}
	_, _ = hostCallFn(methodHostLog, payload)
}

func okEnvelope(result any) ([]byte, error) {
	raw, err := json.Marshal(result)
	if err != nil {
		return nil, err
	}
	return json.Marshal(rpcEnvelope{
		OK:     true,
		Result: raw,
	})
}

func errorEnvelope(code, message string) []byte {
	raw, err := json.Marshal(rpcEnvelope{
		OK: false,
		Error: &rpcError{
			Code:    code,
			Message: message,
		},
	})
	if err != nil {
		return []byte(`{"ok":false,"error":{"code":"marshal_error","message":"failed to marshal error"}}`)
	}
	return raw
}

// Codex activates native persistent mode when the client selects this effort.
// Only expose it when the model provides the corresponding instructions.
func advertisePersistent(entry json.RawMessage) json.RawMessage {
	var m struct {
		Messages struct {
			Instructions string `json:"persistent_instructions"`
		} `json:"model_messages"`
		Levels []json.RawMessage `json:"supported_reasoning_levels"`
	}
	if json.Unmarshal(entry, &m) != nil || strings.TrimSpace(m.Messages.Instructions) == "" || len(m.Levels) == 0 {
		return entry
	}
	for _, raw := range m.Levels {
		var level struct {
			Effort string `json:"effort"`
		}
		if json.Unmarshal(raw, &level) != nil || level.Effort == "" || level.Effort == "persistent" {
			return entry
		}
	}
	var fields map[string]json.RawMessage
	if json.Unmarshal(entry, &fields) != nil {
		return entry
	}
	levels, err := json.Marshal(append(m.Levels, json.RawMessage(`{"effort":"persistent","description":"Persistent mode for long-running tasks"}`)))
	if err != nil {
		return entry
	}
	fields["supported_reasoning_levels"] = levels
	result, err := json.Marshal(fields)
	if err != nil {
		return entry
	}
	return result
}
