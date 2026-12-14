package main

import (
	"bytes"
	"context"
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
	r.models[modelID].transport.ResponseHeaderTimeout = 75 * time.Millisecond
	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("slow"))
	if w.Code != 504 || second.Load() != 0 || !r.backends[0].healthy {
		t.Fatal("header timeout retried or demoted the backend")
	}
}

func TestDialTimeoutFailsOver(t *testing.T) {
	r, _ := testRouter(t, http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		t.Error("timed-out dial reached the backend")
	}), http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	transport := r.models[modelID].transport
	dial := transport.DialContext
	transport.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
		if address == r.backends[0].base.Host {
			return nil, &net.OpError{Op: "dial", Net: network, Err: context.DeadlineExceeded}
		}
		return dial(ctx, network, address)
	}
	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("sleeping"))
	if w.Code != 200 || w.Header().Get("X-Qwen-Backend") != "1" || r.backends[0].healthy {
		t.Fatal("timed-out dial did not fail over and demote")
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
	if r.models[modelID].pins["bad"].backend != r.backends[0] {
		t.Fatal("transient alternate changed a healthy pin")
	}
}

func TestRepeatedGatewayFailureAndProbeThreshold(t *testing.T) {
	var engineStatus atomic.Int32
	engineStatus.Store(http.StatusInternalServerError)
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		status := int(engineStatus.Load())
		w.WriteHeader(status)
		if status == http.StatusOK {
			fmt.Fprint(w, `{"choices":[{}]}`)
		}
	}))
	b := r.backends[0]
	for range gatewayFailureThreshold {
		r.ServeHTTP(httptest.NewRecorder(), chatReq("one-session"))
	}
	if !b.healthy {
		t.Fatal("one session opened the gateway circuit")
	}
	engineStatus.Store(http.StatusBadGateway)
	r.ServeHTTP(httptest.NewRecorder(), chatReq("second-session"))
	r.probe(b)
	if b.healthy {
		t.Fatal("catalogue success bypassed the gateway circuit breaker")
	}
	b.cooldownUntil = time.Now().Add(-time.Second)
	r.probe(b)
	if b.healthy {
		t.Fatal("catalogue success restored a backend with a dead engine")
	}
	engineStatus.Store(http.StatusOK)
	b.cooldownUntil = time.Now().Add(-time.Second)
	r.probe(b)
	if !b.healthy {
		t.Fatal("successful inference probe did not restore a cooled-down backend")
	}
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

func TestLoneSessionMovesAfterConfirmedGatewayFailure(t *testing.T) {
	var dead atomic.Bool
	var confirmations atomic.Int32
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		var payload struct {
			MaxTokens int `json:"max_tokens"`
		}
		if err := json.NewDecoder(req.Body).Decode(&payload); err != nil {
			t.Error(err)
		}
		if payload.MaxTokens == 1 {
			confirmations.Add(1)
			if !dead.Load() {
				fmt.Fprint(w, `{"choices":[{}]}`)
				return
			}
		}
		w.WriteHeader(http.StatusInternalServerError)
	}), http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		fmt.Fprint(w, `{"choices":[{}]}`)
	}))
	b := r.backends[0]
	for range gatewayFailureThreshold {
		r.ServeHTTP(httptest.NewRecorder(), chatReq("only-session"))
	}
	r.probe(b)
	if !b.healthy || confirmations.Load() != 1 {
		t.Fatal("successful confirmation should keep the pin's backend available")
	}
	r.probe(b)
	if confirmations.Load() != 1 {
		t.Fatal("a cleared streak should not trigger another inference probe")
	}
	dead.Store(true)
	for range gatewayFailureThreshold {
		r.ServeHTTP(httptest.NewRecorder(), chatReq("only-session"))
	}
	if !b.healthy {
		t.Fatal("one session demoted its backend without confirmation")
	}
	r.probe(b)
	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("only-session"))
	if b.healthy || confirmations.Load() != 2 || w.Code != 200 || w.Header().Get("X-Qwen-Backend") != "1" {
		t.Fatal("confirmed dead gateway did not move the lone session to the healthy backend")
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
		w.(http.Flusher).Flush()
		time.Sleep(140 * time.Millisecond)
		fmt.Fprintln(w, "data: {}")
		w.(http.Flusher).Flush()
		<-req.Context().Done()
	}), http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) { secondary.Add(1) }))
	r.upstreamIdle = 75 * time.Millisecond
	r.models[modelID].firstOutputTimeout = 600 * time.Millisecond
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
	data, err := io.ReadAll(resp.Body)
	if err == nil || !bytes.Contains(data, []byte("data: {}")) {
		t.Fatal("expected the slow first output followed by a stalled stream error")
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

	cfg.QueueLimit, cfg.QueueTimeoutMS = 1, 100
	cfg.Models = map[string]modelConfig{modelID: {MaxOutputTokens: 8192}}
	if _, err := newRouter(cfg); err == nil {
		t.Fatal("allowed an explicit model to silently discard the legacy queue")
	}
	cfg.Models = nil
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

func TestQueueTimeoutMSValidationBound(t *testing.T) {
	for _, ms := range []int{1, 8000, 10000, 30000, 45000, 60000, 120000} {
		route, err := newModelRoute(modelConfig{QueueLimit: 1, QueueTimeoutMS: ms})
		if err != nil {
			t.Errorf("queue timeout %d ms should be accepted, got %v", ms, err)
			continue
		}
		if route.queueWait != time.Duration(ms)*time.Millisecond {
			t.Errorf("queue timeout %d ms became %v", ms, route.queueWait)
		}
	}
	for _, ms := range []int{-1, -30000, 120001, 1200010} {
		if _, err := newModelRoute(modelConfig{QueueLimit: 1, QueueTimeoutMS: ms}); err == nil {
			t.Errorf("queue timeout %d ms should be rejected", ms)
		}
	}
	// Safe defaults stay intact: no queue unless both fields are set together.
	if _, err := newModelRoute(modelConfig{}); err != nil {
		t.Errorf("unset queue should stay disabled, got %v", err)
	}
	if _, err := newModelRoute(modelConfig{QueueLimit: 1}); err == nil {
		t.Error("queue limit without timeout should be rejected")
	}
	if _, err := newModelRoute(modelConfig{QueueTimeoutMS: 30000}); err == nil {
		t.Error("queue timeout without limit should be rejected")
	}
}
