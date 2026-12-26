package main

import (
	"bufio"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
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

func namedServer(t *testing.T, name string, seen *atomic.Value) (*httptest.Server, *x509.Certificate) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: name}, DNSNames: []string{name}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), KeyUsage: x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, IsCA: true, BasicConstraintsValid: true}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := x509.ParseCertificate(der)
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, q *http.Request) {
		seen.Store(q.TLS.ServerName)
		switch q.URL.Path {
		case "/healthz":
			return
		case "/v1/models":
			if q.Header.Get("Authorization") == "" {
				w.WriteHeader(401)
				return
			}
		}
		fmt.Fprint(w, name)
	}))
	srv.TLS = &tls.Config{Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}}}
	srv.StartTLS()
	t.Cleanup(srv.Close)
	return srv, cert
}

func TestFallbackResolver(t *testing.T) {
	var seenA, seenB atomic.Value
	a, certA := namedServer(t, "a.hub.invalid", &seenA)
	b, certB := namedServer(t, "b.hub.invalid", &seenB)
	_, portA, _ := net.SplitHostPort(a.Listener.Addr().String())
	_, portB, _ := net.SplitHostPort(b.Listener.Addr().String())
	roots := x509.NewCertPool()
	roots.AddCert(certA)
	roots.AddCert(certB)
	r := &router{hosts: [2]string{"a.hub.invalid:" + portA, "b.hub.invalid:" + portB}, tlsConfig: &tls.Config{RootCAs: roots}}
	r.poll()
	if s, _ := r.snapshot(); s.Primary || s.Standby {
		t.Fatal("system lookup unexpectedly resolved test names")
	}
	r.fallback = func(_ context.Context, name string) ([]string, error) {
		if strings.HasSuffix(name, ".hub.invalid") {
			return []string{"127.0.0.1"}, nil
		}
		return nil, &net.DNSError{Err: "no such host", Name: name, IsNotFound: true}
	}
	r.poll()
	if s, _ := r.snapshot(); !s.Primary || !s.Standby {
		t.Fatalf("fallback did not mark hubs up: %+v", s)
	}
	check(t, r, "b.hub.invalid")
	r.poll()
	check(t, r, "a.hub.invalid")
	if seenA.Load() != "a.hub.invalid" || seenB.Load() != "b.hub.invalid" {
		t.Fatal(seenA.Load(), seenB.Load())
	}
	r.hosts[1] = "c.hub.invalid:" + portB
	r.poll()
	if s, _ := r.snapshot(); !s.Primary || s.Standby {
		t.Fatalf("certificate for another name was accepted: %+v", s)
	}
	r.mu.Lock()
	r.active = 1
	r.up[1] = true
	r.mu.Unlock()
	w := httptest.NewRecorder()
	r.ServeHTTP(w, request("POST", "/v1/messages"))
	if w.Code == 200 && w.Body.String() == "b.hub.invalid" {
		t.Fatal("request reached a hub whose certificate does not match")
	}
}

func TestStalledSystemResolver(t *testing.T) {
	var seenA, seenB atomic.Value
	a, certA := namedServer(t, "a.hub.invalid", &seenA)
	b, certB := namedServer(t, "b.hub.invalid", &seenB)
	_, portA, _ := net.SplitHostPort(a.Listener.Addr().String())
	_, portB, _ := net.SplitHostPort(b.Listener.Addr().String())
	roots := x509.NewCertPool()
	roots.AddCert(certA)
	roots.AddCert(certB)
	r := &router{hosts: [2]string{"a.hub.invalid:" + portA, "b.hub.invalid:" + portB}, tlsConfig: &tls.Config{RootCAs: roots}}
	r.lookup = func(ctx context.Context, _ string) ([]string, error) {
		<-ctx.Done()
		return nil, ctx.Err()
	}
	r.fallback = func(_ context.Context, _ string) ([]string, error) {
		return []string{"127.0.0.1"}, nil
	}
	r.poll()
	if s, _ := r.snapshot(); !s.Primary || !s.Standby {
		t.Fatalf("stalled system lookup left hubs down: %+v", s)
	}
	check(t, r, "a.hub.invalid")
}

func TestRaceSkipsStalledAddress(t *testing.T) {
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	_, port, _ := net.SplitHostPort(l.Addr().String())
	released := make(chan struct{})
	var d net.Dialer
	dial := func(ctx context.Context, network, addr string) (net.Conn, error) {
		if strings.HasPrefix(addr, "[fd7a:") {
			<-ctx.Done()
			close(released)
			return nil, ctx.Err()
		}
		return d.DialContext(ctx, network, addr)
	}
	ctx, cancel := context.WithTimeout(context.Background(), connectLimit)
	defer cancel()
	conn, err := race(ctx, dial, "tcp", []string{"fd7a:115c:a1e0::1", "127.0.0.1"}, port)
	if err != nil {
		t.Fatal(err)
	}
	conn.Close()
	<-released
	if ctx.Err() != nil {
		t.Fatal("race used the whole connect budget")
	}
}
