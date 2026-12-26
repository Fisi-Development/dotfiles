package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"path"
	"strings"
	"sync"
	"time"
)

const listen = "127.0.0.1:18317"
const connectLimit = 3 * time.Second
const lookupLimit = time.Second
const staggerDelay = 300 * time.Millisecond

type status struct {
	Primary bool   `json:"primary"`
	Standby bool   `json:"standby"`
	Chosen  string `json:"chosen"`
}

type router struct {
	hosts     [2]string
	tlsConfig *tls.Config
	lookup    func(context.Context, string) ([]string, error)
	fallback  func(context.Context, string) ([]string, error)
	pollMu    sync.Mutex
	mu        sync.RWMutex
	up        [2]bool
	active    int
	recovery  int
}

func (r *router) probe(host string) bool {
	ctx, cancel := context.WithTimeout(context.Background(), connectLimit)
	defer cancel()
	tr := &http.Transport{TLSClientConfig: r.tlsConfig, DialContext: r.dial}
	defer tr.CloseIdleConnections()
	for _, check := range []struct {
		path string
		want int
	}{{"/healthz", 200}, {"/v1/models", 401}} {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, "https://"+host+check.path, nil)
		if err != nil {
			return false
		}
		resp, err := tr.RoundTrip(req)
		if err != nil {
			return false
		}
		io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
		resp.Body.Close()
		if resp.StatusCode != check.want || ctx.Err() != nil {
			return false
		}
	}
	return true
}

func (r *router) poll() {
	r.pollMu.Lock()
	defer r.pollMu.Unlock()
	standby := make(chan bool, 1)
	go func() { standby <- r.probe(r.hosts[1]) }()
	up := [2]bool{r.probe(r.hosts[0]), <-standby}
	r.mu.Lock()
	defer r.mu.Unlock()
	r.up = up
	switch {
	case !up[0]:
		r.recovery = 0
		r.active = 1
	case r.active == 1 && up[1] && r.recovery == 0:
		r.recovery++
	default:
		r.recovery = 0
		r.active = 0
	}
}

func (r *router) snapshot() (status, string) {
	r.mu.RLock()
	defer r.mu.RUnlock()
	s := status{Primary: r.up[0], Standby: r.up[1]}
	if !r.up[r.active] {
		return s, ""
	}
	host := r.hosts[r.active]
	s.Chosen, _, _ = net.SplitHostPort(host)
	return s, host
}

func modelPath(q *http.Request) bool {
	p := q.URL.Path
	if q.URL.RawPath != "" || path.Clean(p) != p || strings.Contains(p, "\\") {
		return false
	}
	switch q.Method {
	case "GET":
		return p == "/v1/models" || strings.HasPrefix(p, "/v1/models/") || p == "/v1/responses" || p == "/backend-api/codex/responses" || p == "/v1beta/models" || strings.HasPrefix(p, "/v1beta/models/")
	case "POST":
		switch p {
		case "/v1/messages", "/v1/messages/count_tokens", "/v1/responses", "/v1/responses/compact", "/v1/chat/completions", "/v1/completions", "/v1/images/generations", "/v1/images/edits", "/backend-api/codex/responses", "/backend-api/codex/responses/compact":
			return true
		}
		return strings.HasPrefix(p, "/v1beta/models/")
	}
	return false
}

func (r *router) dial(ctx context.Context, network, addr string) (net.Conn, error) {
	d := &net.Dialer{Timeout: connectLimit}
	name, port, err := net.SplitHostPort(addr)
	if r.fallback == nil || err != nil || net.ParseIP(name) != nil {
		return d.DialContext(ctx, network, addr)
	}
	lookup := r.lookup
	if lookup == nil {
		lookup = net.DefaultResolver.LookupHost
	}
	ips, err := bounded(ctx, lookup, name)
	var dnsErr *net.DNSError
	if err != nil && errors.As(err, &dnsErr) {
		ips, err = bounded(ctx, r.fallback, name)
	}
	if err != nil {
		return nil, err
	}
	if len(ips) == 0 {
		return nil, &net.DNSError{Err: "no addresses", Name: name, IsNotFound: true}
	}
	return race(ctx, d.DialContext, network, ips, port)
}

type dialResult struct {
	conn net.Conn
	err  error
}

func race(ctx context.Context, dial func(context.Context, string, string) (net.Conn, error), network string, ips []string, port string) (net.Conn, error) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	results := make(chan dialResult, len(ips))
	failed := make(chan struct{}, len(ips))
	go func() {
		for i, ip := range ips {
			if i > 0 {
				timer := time.NewTimer(staggerDelay)
				select {
				case <-timer.C:
				case <-failed:
					timer.Stop()
				case <-ctx.Done():
					timer.Stop()
					for range ips[i:] {
						results <- dialResult{err: ctx.Err()}
					}
					return
				}
			}
			go func(addr string) {
				conn, err := dial(ctx, network, addr)
				if err != nil {
					failed <- struct{}{}
				}
				results <- dialResult{conn, err}
			}(net.JoinHostPort(ip, port))
		}
	}()
	var err error
	for n := range ips {
		res := <-results
		if res.err == nil {
			cancel()
			go func(left int) {
				for ; left > 0; left-- {
					if late := <-results; late.conn != nil {
						late.conn.Close()
					}
				}
			}(len(ips) - n - 1)
			return res.conn, nil
		}
		if err == nil || ctx.Err() == nil {
			err = res.err
		}
	}
	return nil, err
}

func bounded(ctx context.Context, lookup func(context.Context, string) ([]string, error), name string) ([]string, error) {
	ctx, cancel := context.WithTimeout(ctx, lookupLimit)
	defer cancel()
	ips, err := lookup(ctx, name)
	if err != nil && ctx.Err() != nil {
		var dnsErr *net.DNSError
		if !errors.As(err, &dnsErr) {
			err = &net.DNSError{Err: err.Error(), Name: name, IsTimeout: true}
		}
	}
	return ips, err
}

func (r *router) connect(ctx context.Context, host string) (net.Conn, error) {
	ctx, cancel := context.WithTimeout(ctx, connectLimit)
	defer cancel()
	raw, err := r.dial(ctx, "tcp", host)
	if err != nil {
		return nil, err
	}
	name, _, _ := net.SplitHostPort(host)
	config := r.tlsConfig.Clone()
	if config == nil {
		config = &tls.Config{}
	}
	if config.ServerName == "" {
		config.ServerName = name
	}
	conn := tls.Client(raw, config)
	if err := conn.HandshakeContext(ctx); err != nil {
		raw.Close()
		return nil, err
	}
	return conn, nil
}

func tailscaleLookup() func(context.Context, string) ([]string, error) {
	resolver := &net.Resolver{PreferGo: true, Dial: func(ctx context.Context, network, _ string) (net.Conn, error) {
		var d net.Dialer
		return d.DialContext(ctx, network, "100.100.100.100:53")
	}}
	return resolver.LookupHost
}

func (r *router) ServeHTTP(w http.ResponseWriter, q *http.Request) {
	if q.Host != listen && q.Host != "localhost:18317" || q.URL.IsAbs() {
		http.Error(w, "local requests only", http.StatusForbidden)
		return
	}
	s, host := r.snapshot()
	if q.Method == "GET" && q.URL.Path == "/_hub/status" {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Cache-Control", "no-store")
		json.NewEncoder(w).Encode(s)
		return
	}
	if !modelPath(q) {
		http.NotFound(w, q)
		return
	}
	if host == "" {
		http.Error(w, "no healthy hub", http.StatusServiceUnavailable)
		return
	}
	conn, err := r.connect(q.Context(), host)
	if err != nil && q.Context().Err() == nil {
		r.mu.Lock()
		if r.hosts[r.active] == host {
			r.up[r.active] = false
			r.active = 1 - r.active
			r.recovery = 0
		}
		r.mu.Unlock()
		_, next := r.snapshot()
		if next != "" && next != host {
			host = next
			conn, err = r.connect(q.Context(), next)
		}
	}
	if err != nil {
		http.Error(w, "hub unavailable", http.StatusBadGateway)
		return
	}
	defer conn.Close()
	target := &url.URL{Scheme: "https", Host: host}
	tr := &http.Transport{
		DisableKeepAlives:  true,
		DisableCompression: true,
		DialTLSContext:     func(context.Context, string, string) (net.Conn, error) { return conn, nil },
	}
	proxy := httputil.ReverseProxy{
		Rewrite:   func(p *httputil.ProxyRequest) { p.SetURL(target) },
		Transport: tr,
		ErrorLog:  log.New(io.Discard, "", 0),
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, _ error) {
			http.Error(w, "hub request failed", http.StatusBadGateway)
		},
		FlushInterval: -1,
	}
	proxy.ServeHTTP(w, q)
}

func main() {
	l, err := net.Listen("tcp4", listen)
	if err != nil {
		os.Exit(1)
	}
	r := &router{hosts: [2]string{"m6.royal-burbot.ts.net:8317", "m6-2.royal-burbot.ts.net:8317"}, fallback: tailscaleLookup()}
	r.poll()
	go func() {
		tick := time.NewTicker(10 * time.Second)
		for range tick.C {
			r.poll()
		}
	}()
	srv := http.Server{Handler: r, ReadHeaderTimeout: 10 * time.Second, IdleTimeout: 90 * time.Second, ErrorLog: log.New(io.Discard, "", 0)}
	if err := srv.Serve(l); err != nil {
		os.Exit(1)
	}
}
