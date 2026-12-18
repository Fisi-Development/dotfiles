package main

import (
	"encoding/json"
	"errors"
	"net/http"
	"reflect"
	"testing"
)

func mockHostAuthModels(creds []hostAuthModels) func() {
	prev := hostCallFn
	hostCallFn = func(method string, payload []byte) ([]byte, error) {
		if method == methodHostAuthModels {
			return okEnvelope(hostAuthModelsResponse{Credentials: creds})
		}
		return okEnvelope(map[string]any{})
	}
	return func() { hostCallFn = prev }
}

func callIntercept(t *testing.T, req responseInterceptRequest) responseInterceptResponse {
	t.Helper()
	reqBytes, err := json.Marshal(req)
	if err != nil {
		t.Fatalf("marshal request: %v", err)
	}
	raw, err := handleMethod(methodResponseIntercept, reqBytes)
	if err != nil {
		t.Fatalf("handleMethod: %v", err)
	}
	var env rpcEnvelope
	if err := json.Unmarshal(raw, &env); err != nil {
		t.Fatalf("unmarshal envelope: %v", err)
	}
	if !env.OK {
		t.Fatalf("expected ok envelope, got error: %+v", env.Error)
	}
	var resp responseInterceptResponse
	if err := json.Unmarshal(env.Result, &resp); err != nil {
		t.Fatalf("unmarshal result: %v", err)
	}
	return resp
}

func TestCodexCatalogFiltersNonCodexModels(t *testing.T) {
	restore := mockHostAuthModels([]hostAuthModels{
		{
			ID:       "codex-active.json",
			Provider: "codex",
			Models:   []string{"gpt-6.2-sol", "gpt-6.2-astra", "codex-auto-review", "gpt-image-2"},
		},
		{
			ID:       "claude-active.json",
			Provider: "claude",
			Models:   []string{"claude-opus-5-5", "claude-3-5-haiku-20241022"},
		},
		{
			ID:       "antigravity-active.json",
			Provider: "antigravity",
			Models:   []string{"gemini-4-neon-xhigh", "gpt-oss-120b-medium", "claude-opus-5-5-high"},
		},
	})
	defer restore()

	// Reset config to default.
	if _, err := handleMethod(methodPluginRegister, nil); err != nil {
		t.Fatalf("register: %v", err)
	}

	catalog := []byte(`{"models":[` +
		`{"slug":"gpt-6.2-sol","display_name":"GPT 6.2 Sol","priority":2,"visibility":"list"},` +
		`{"slug":"gpt-6.2-astra","display_name":"GPT 6.2 Astra","priority":3,"visibility":"list"},` +
		`{"slug":"codex-auto-review","display_name":"Codex Auto Review","priority":13,"visibility":"hide"},` +
		`{"slug":"claude-3-5-haiku-20241022","display_name":"Claude 3.5 Haiku","priority":113,"visibility":"list"},` +
		`{"slug":"claude-opus-5-5","display_name":"Claude Opus 5.5","priority":1813,"visibility":"list"},` +
		`{"slug":"claude-opus-5-5-high","display_name":"Claude Opus 5.5 (High)","priority":1913,"visibility":"list"},` +
		`{"slug":"gemini-4-neon-xhigh","display_name":"Gemini 4 Neon","priority":3213,"visibility":"list"},` +
		`{"slug":"gpt-image-2","display_name":"GPT Image 2","priority":3413,"visibility":"hide"},` +
		`{"slug":"gpt-oss-120b-medium","display_name":"GPT-OSS 120B (Medium)","priority":4113,"visibility":"list"}` +
		`]}`)

	resp := callIntercept(t, responseInterceptRequest{
		Kind:         responseInterceptKindModels,
		SourceFormat: "openai",
		StatusCode:   http.StatusOK,
		Body:         catalog,
	})

	if len(resp.Body) == 0 {
		t.Fatalf("expected rewritten body")
	}

	var parsed struct {
		Models []struct {
			Slug       string `json:"slug"`
			Visibility string `json:"visibility"`
			Priority   int    `json:"priority"`
		} `json:"models"`
	}
	if err := json.Unmarshal(resp.Body, &parsed); err != nil {
		t.Fatalf("unmarshal filtered catalog: %v", err)
	}

	got := make([]string, len(parsed.Models))
	for i, m := range parsed.Models {
		got[i] = m.Slug
	}
	want := []string{"gpt-6.2-sol", "gpt-6.2-astra", "codex-auto-review", "gpt-image-2"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("filtered slugs = %v, want %v", got, want)
	}
	if parsed.Models[0].Priority != 2 || parsed.Models[2].Visibility != "hide" {
		t.Fatalf("entry metadata was mutated: %+v", parsed.Models)
	}
}

func TestLeavesNonCodexModelListsUntouched(t *testing.T) {
	restore := mockHostAuthModels([]hostAuthModels{
		{ID: "codex.json", Provider: "codex", Models: []string{"gpt-6.2-sol"}},
	})
	defer restore()

	cases := []struct {
		name string
		req  responseInterceptRequest
	}{
		{
			name: "standard openai /v1/models",
			req: responseInterceptRequest{
				Kind:         responseInterceptKindModels,
				SourceFormat: "openai",
				StatusCode:   http.StatusOK,
				Body:         []byte(`{"object":"list","data":[{"id":"claude-opus-5-5"},{"id":"gpt-6.2-sol"}]}`),
			},
		},
		{
			name: "claude /v1/models",
			req: responseInterceptRequest{
				Kind:         responseInterceptKindModels,
				SourceFormat: "claude",
				StatusCode:   http.StatusOK,
				Body:         []byte(`{"data":[{"id":"claude-opus-5-5"}]}`),
			},
		},
		{
			name: "gemini /v1beta/models",
			req: responseInterceptRequest{
				Kind:         responseInterceptKindModels,
				SourceFormat: "gemini",
				StatusCode:   http.StatusOK,
				Body:         []byte(`{"models":[{"name":"models/gemini-4-neon-xhigh"}]}`),
			},
		},
		{
			name: "execution response",
			req: responseInterceptRequest{
				Kind:         "execution",
				SourceFormat: "openai",
				StatusCode:   http.StatusOK,
				Body:         []byte(`{"models":[{"slug":"unrelated"}]}`),
			},
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			resp := callIntercept(t, tc.req)
			if len(resp.Body) != 0 {
				t.Fatalf("expected untouched response (empty Body), got %s", string(resp.Body))
			}
		})
	}
}

func TestEmptyCodexPoolReturnsEmptyModelsArray(t *testing.T) {
	restore := mockHostAuthModels([]hostAuthModels{
		{ID: "claude.json", Provider: "claude", Models: []string{"claude-opus-5-5"}},
	})
	defer restore()

	resp := callIntercept(t, responseInterceptRequest{
		Kind:         responseInterceptKindModels,
		SourceFormat: "openai",
		StatusCode:   http.StatusOK,
		Body:         []byte(`{"models":[{"slug":"claude-opus-5-5"}]}`),
	})
	if string(resp.Body) != `{"models":[]}` {
		t.Fatalf("got %s, want {\"models\":[]}", string(resp.Body))
	}
}

func TestHostCallbackFailureFailsOpen(t *testing.T) {
	prev := hostCallFn
	hostCallFn = func(method string, payload []byte) ([]byte, error) {
		if method == methodHostAuthModels {
			return nil, errors.New("boom")
		}
		return okEnvelope(map[string]any{})
	}
	defer func() { hostCallFn = prev }()

	resp := callIntercept(t, responseInterceptRequest{
		Kind:         responseInterceptKindModels,
		SourceFormat: "openai",
		StatusCode:   http.StatusOK,
		Body:         []byte(`{"models":[{"slug":"gpt-6.2-sol"},{"slug":"claude-opus-5-5"}]}`),
	})
	if len(resp.Body) != 0 {
		t.Fatalf("expected fail-open empty Body, got %s", string(resp.Body))
	}
}

func TestParseAllowedProvidersYAML(t *testing.T) {
	block := "enabled: true\npriority: 10\nallowed-providers:\n  - codex # primary\n  - \"custom-codex\"\n"
	if got := parseAllowedProvidersYAML(block); !reflect.DeepEqual(got, []string{"codex", "custom-codex"}) {
		t.Fatalf("block YAML = %v", got)
	}
	inline := "allowed-providers: [codex, 'openai-codex']\n"
	if got := parseAllowedProvidersYAML(inline); !reflect.DeepEqual(got, []string{"codex", "openai-codex"}) {
		t.Fatalf("inline YAML = %v", got)
	}
}

func TestPersistent(t *testing.T) {
	original := json.RawMessage(`{"model_messages":{"persistent_instructions":"native"},"supported_reasoning_levels":[{"effort":"high","extra":1}],"default_reasoning_level":"high"}`)
	result := advertisePersistent(original)
	var got map[string]any
	if json.Unmarshal(result, &got) != nil || got["default_reasoning_level"] != "high" {
		t.Fatal(string(result))
	}
	levels := got["supported_reasoning_levels"].([]any)
	if len(levels) != 2 || levels[0].(map[string]any)["extra"] != float64(1) || levels[1].(map[string]any)["effort"] != "persistent" {
		t.Fatal(string(result))
	}
	for _, raw := range []json.RawMessage{result, json.RawMessage(`{"supported_reasoning_levels":[{"effort":"high"}]}`), json.RawMessage(`{"model_messages":{"persistent_instructions":" "},"supported_reasoning_levels":[{"effort":"high"}]}`), json.RawMessage(`{"model_messages":{"persistent_instructions":"native"}}`)} {
		if string(advertisePersistent(raw)) != string(raw) {
			t.Fatal(string(raw))
		}
	}
}
