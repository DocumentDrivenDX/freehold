package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func testRouter(t *testing.T, upstream ...http.Handler) (*router, config) {
	t.Helper()
	key := filepath.Join(t.TempDir(), "key")
	if err := os.WriteFile(key, []byte("current-fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	cfg := config{KeyFile: key}
	for i, chat := range upstream {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			if req.URL.Path == "/v1/models" {
				fmt.Fprint(w, `{"data":[{"id":"upstream"}]}`)
				return
			}
			chat.ServeHTTP(w, req)
		}))
		t.Cleanup(server.Close)
		cfg.Backends = append(cfg.Backends, backendConfig{
			Name: fmt.Sprint(i), URL: server.URL + "/v1", Model: "upstream", Route: modelID,
			KeyFile: key, Limit: 1, Enabled: true,
		})
	}
	r, err := newRouter(cfg)
	if err != nil {
		t.Fatal(err)
	}
	for _, b := range r.backends {
		r.probe(b)
	}
	return r, cfg
}

func chatReq(id string) *http.Request {
	req := httptest.NewRequest(http.MethodPost, "/v1/chat/completions",
		strings.NewReader(`{"model":"qwen4-35b-a3b","messages":[]}`))
	req.Header.Set("Authorization", "Bearer current-fixture")
	req.Header.Set("X-Session-Id", id)
	return req
}

func TestTimeoutDoesNotRetryOrDemote(t *testing.T) {
	var second atomic.Int32
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		_, _ = io.Copy(io.Discard, req.Body)
		<-req.Context().Done()
	}), http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) { second.Add(1) }))
	r.transport = r.transport.Clone()
	r.transport.ResponseHeaderTimeout = 75 * time.Millisecond
	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("slow"))
	if w.Code != 504 || second.Load() != 0 || !r.backends[0].healthy {
		t.Fatal("header timeout retried or demoted the backend")
	}
}

func TestBadRequestDoesNotPoisonPool(t *testing.T) {
	var counts [3]atomic.Int32
	backends := make([]http.Handler, 3)
	for i := range backends {
		backends[i] = http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			counts[i].Add(1)
			w.WriteHeader(http.StatusBadGateway)
		})
	}
	r, _ := testRouter(t, backends...)
	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("bad"))
	if w.Code != 503 || counts[0].Load() != 1 || counts[1].Load() != 1 || counts[2].Load() != 0 {
		t.Fatal("request retried beyond one alternate")
	}
	for _, b := range r.backends {
		if !b.healthy {
			t.Fatal("a single request made a backend unavailable")
		}
	}
}

func TestRepeatedGateway500AndProbeThreshold(t *testing.T) {
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	b := r.backends[0]
	for i := 0; i < gatewayFailureThreshold; i++ {
		r.ServeHTTP(httptest.NewRecorder(), chatReq("gateway"))
	}
	r.probe(b)
	if b.healthy {
		t.Fatal("catalogue success bypassed the gateway circuit breaker")
	}
	b.cooldownUntil = time.Now().Add(-time.Second)
	r.probe(b)
	if !b.healthy {
		t.Fatal("successful probe did not restore a cooled-down backend")
	}
	// A reachable but incorrect catalogue is a probe failure, not a dial error.
	b.Model = "different"
	r.probe(b)
	if !b.healthy {
		t.Fatal("one probe displaced the backend")
	}
	r.probe(b)
	if b.healthy {
		t.Fatal("consecutive failed probes did not demote")
	}
}

func waitAttempt(t *testing.T, r *router) {
	t.Helper()
	start := time.Now()
	for time.Since(start) < 4*time.Second {
		r.mu.Lock()
		done := r.backends[0].telemetry.total.count != 0 && r.backends[0].active == 0
		r.mu.Unlock()
		if done {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("chat attempt did not release its slot")
}

func TestStalledUpstreamReleasesSlotAfterHeaders(t *testing.T) {
	var secondary atomic.Int32
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		_, _ = io.Copy(io.Discard, req.Body)
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprintln(w, "data: {}")
		w.(http.Flusher).Flush()
		<-req.Context().Done()
	}), http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) { secondary.Add(1) }))
	r.upstreamIdle = 75 * time.Millisecond
	s := httptest.NewServer(r)
	defer s.Close()
	req := chatReq("stall")
	req.URL.Scheme, req.URL.Host = "http", strings.TrimPrefix(s.URL, "http://")
	req.RequestURI = ""
	resp, err := s.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if _, err := io.ReadAll(resp.Body); err == nil {
		t.Fatal("incomplete stream appeared successful")
	}
	waitAttempt(t, r)
	if secondary.Load() != 0 || !r.backends[0].healthy {
		t.Fatal("stalled stream retried or demoted")
	}
}

func TestStalledClientReleasesSlot(t *testing.T) {
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		_, _ = io.Copy(io.Discard, req.Body)
		w.Header().Set("Content-Type", "text/event-stream")
		chunk := bytes.Repeat([]byte("x"), 32<<10)
		for req.Context().Err() == nil {
			if _, err := w.Write(chunk); err != nil {
				return
			}
		}
	}))
	r.clientWriteIdle = 100 * time.Millisecond
	s := httptest.NewServer(r)
	defer s.Close()
	conn, err := net.Dial("tcp", strings.TrimPrefix(s.URL, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	if err := conn.(*net.TCPConn).SetReadBuffer(1024); err != nil {
		t.Fatal(err)
	}
	req := chatReq("reader")
	req.URL.Scheme, req.URL.Host = "http", strings.TrimPrefix(s.URL, "http://")
	if err := req.Write(conn); err != nil {
		t.Fatal(err)
	}
	waitAttempt(t, r)
}

func TestBufferedAdmissionAndDualKey(t *testing.T) {
	r, cfg := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {}))
	r.buffering = make(chan struct{}, 1)
	r.buffering <- struct{}{}
	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("buffered"))
	if w.Code != 429 {
		t.Fatalf("full body budget returned %d", w.Code)
	}
	<-r.buffering
	w = httptest.NewRecorder()
	req := chatReq("oversized")
	req.Body = io.NopCloser(strings.NewReader(strings.Repeat("x", maxBodyBytes+1)))
	r.ServeHTTP(w, req)
	if w.Code != 413 {
		t.Fatalf("oversized body returned %d", w.Code)
	}

	old := filepath.Join(filepath.Dir(cfg.KeyFile), "old")
	if err := os.WriteFile(old, []byte("old-fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	cfg.PreviousKeyFile = old
	overlap, err := newRouter(cfg)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		router *router
		key    string
		status int
	}{{overlap, "old-fixture", 200}, {overlap, "current-fixture", 200}, {r, "old-fixture", 401}} {
		w := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodGet, "/v1/status", nil)
		req.Header.Set("Authorization", "Bearer "+tc.key)
		tc.router.ServeHTTP(w, req)
		if w.Code != tc.status {
			t.Fatalf("rotation status %d, expected %d", w.Code, tc.status)
		}
	}

	cfg.Backends[0].Route = ""
	if _, err := newRouter(cfg); err == nil {
		t.Fatal("accepted a backend without a route")
	}
}

func TestGatewaySteeringExcluded(t *testing.T) {
	var decoded map[string]any
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if err := json.NewDecoder(req.Body).Decode(&decoded); err != nil {
			t.Error(err)
		}
		w.WriteHeader(200)
	}))
	req := chatReq("override")
	req.Body = io.NopCloser(strings.NewReader(`{"model":"qwen4-35b-a3b","messages":[],"fallbacks":["elsewhere"],"api_base":"elsewhere","temperature":0.4}`))
	r.ServeHTTP(httptest.NewRecorder(), req)
	if len(decoded) != 3 || decoded["model"] != "upstream" || decoded["temperature"] != 0.4 {
		t.Fatal("gateway routing fields survived or ordinary generation fields were removed")
	}
}
