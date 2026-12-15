package main

import (
	"bufio"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

type hub struct {
	server    *httptest.Server
	down      atomic.Bool
	anonymous atomic.Bool
	requests  atomic.Int32
}

func newHub(t *testing.T, name string) *hub {
	h := &hub{}
	h.server = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, q *http.Request) {
		switch q.URL.Path {
		case "/healthz":
			if h.down.Load() {
				w.WriteHeader(503)
			}
			return
		case "/v1/models":
			if q.Header.Get("Authorization") == "" {
				if h.anonymous.Load() {
					return
				}
				w.WriteHeader(401)
				return
			}
		}
		h.requests.Add(1)
		if q.Host != q.TLS.ServerName && q.Host != h.server.Listener.Addr().String() {
			t.Error("wrong destination")
		}
		if q.Header.Get("Authorization") != "Bearer synthetic" {
			t.Error("lost auth")
		}
		if q.URL.Query().Has("drop") {
			io.Copy(io.Discard, q.Body)
			c, _, _ := w.(http.Hijacker).Hijack()
			c.Close()
			return
		}
		if q.URL.Query().Has("sse") {
			w.Header().Set("Content-Type", "text/event-stream")
			fmt.Fprint(w, "data: first\n\n")
			w.(http.Flusher).Flush()
			<-q.Context().Done()
			return
		}
		if q.Header.Get("Upgrade") == "websocket" {
			c, b, err := w.(http.Hijacker).Hijack()
			if err != nil {
				t.Error(err)
				return
			}
			defer c.Close()
			fmt.Fprint(c, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
			msg, err := b.ReadString('\n')
			if err == nil {
				fmt.Fprint(c, msg)
			}
			return
		}
		fmt.Fprint(w, name)
	}))
	t.Cleanup(h.server.Close)
	return h
}

func pair(t *testing.T) (*router, *hub, *hub) {
	a, b := newHub(t, "a"), newHub(t, "b")
	roots := x509.NewCertPool()
	roots.AddCert(a.server.Certificate())
	roots.AddCert(b.server.Certificate())
	r := &router{hosts: [2]string{a.server.Listener.Addr().String(), b.server.Listener.Addr().String()}, tlsConfig: &tls.Config{RootCAs: roots}}
	r.poll()
	return r, a, b
}

func request(method, uri string) *http.Request {
	req := httptest.NewRequest(method, uri, strings.NewReader("example"))
	req.Host = listen
	req.Header.Set("Authorization", "Bearer synthetic")
	return req
}

func check(t *testing.T, r *router, expected string) {
	t.Helper()
	w := httptest.NewRecorder()
	r.ServeHTTP(w, request("POST", "/v1/messages"))
	if w.Code != 200 || w.Body.String() != expected {
		t.Fatalf("want %s, got %d %s", expected, w.Code, w.Body)
	}
}

func TestFailoverAndRecovery(t *testing.T) {
	r, a, b := pair(t)
	check(t, r, "a")
	a.down.Store(true)
	r.poll()
	check(t, r, "b")
	a.down.Store(false)
	r.poll()
	check(t, r, "b")
	r.poll()
	check(t, r, "a")
	a.down.Store(true)
	b.anonymous.Store(true)
	r.poll()
	w := httptest.NewRecorder()
	r.ServeHTTP(w, request("GET", "/_hub/status"))
	var s status
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &s) != nil || s != (status{}) {
		t.Fatal(w.Body.String())
	}
	w = httptest.NewRecorder()
	r.ServeHTTP(w, request("POST", "/v1/responses"))
	if w.Code != 503 {
		t.Fatal(w.Code)
	}
}

func TestPreconnectOutage(t *testing.T) {
	r, a, _ := pair(t)
	a.server.Close()
	check(t, r, "b")
	check(t, r, "b")
}

func TestNoReplay(t *testing.T) {
	r, a, b := pair(t)
	w := httptest.NewRecorder()
	r.ServeHTTP(w, request("POST", "/v1/responses?drop"))
	if w.Code != 502 || a.requests.Load() != 1 || b.requests.Load() != 0 {
		t.Fatal("unexpected delivery")
	}
}

func TestLocalOnly(t *testing.T) {
	r, a, b := pair(t)
	for _, uri := range []string{"/v0/management", "/v8/management/config.yaml", "/v1/tunnel", "/v1/models/../../management", "https://example.com/v1/models"} {
		w := httptest.NewRecorder()
		r.ServeHTTP(w, request("GET", uri))
		if w.Code < 400 {
			t.Error(uri)
		}
	}
	q := request("GET", "/v1/models")
	q.Host = "elsewhere"
	w := httptest.NewRecorder()
	r.ServeHTTP(w, q)
	if w.Code != 403 || a.requests.Load()+b.requests.Load() != 0 {
		t.Fatal("request escaped")
	}
}

func TestSSE(t *testing.T) {
	r, _, _ := pair(t)
	srv := httptest.NewServer(r)
	defer srv.Close()
	q, _ := http.NewRequest("POST", srv.URL+"/v1/messages?sse", nil)
	q.Host = listen
	q.Header.Set("Authorization", "Bearer synthetic")
	resp, err := srv.Client().Do(q)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	line, err := bufio.NewReader(resp.Body).ReadString('\n')
	if err != nil || line != "data: first\n" {
		t.Fatal(line, err)
	}
}

func TestWebsocket(t *testing.T) {
	r, _, _ := pair(t)
	srv := httptest.NewServer(r)
	defer srv.Close()
	c, err := net.Dial("tcp", srv.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	fmt.Fprintf(c, "GET /v1/responses HTTP/1.1\r\nHost: %s\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nAuthorization: Bearer synthetic\r\n\r\n", listen)
	reader := bufio.NewReader(c)
	response, err := http.ReadResponse(reader, nil)
	if err != nil || response.StatusCode != 101 {
		t.Fatal(response, err)
	}
	fmt.Fprint(c, "frame\n")
	if data, err := reader.ReadString('\n'); err != nil || data != "frame\n" {
		t.Fatal(data, err)
	}
}
