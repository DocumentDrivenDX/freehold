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
	"sync"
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

func TestQueueLimitValidationBoundRaisedToSixtyFour(t *testing.T) {
	for _, limit := range []int{1, 8, 16, 24, 64} {
		route, err := newModelRoute(modelConfig{QueueLimit: limit, QueueTimeoutMS: 30000})
		if err != nil {
			t.Errorf("queue limit %d should be accepted, got %v", limit, err)
			continue
		}
		if cap(route.waiting) != limit {
			t.Errorf("queue limit %d became waiter capacity %d", limit, cap(route.waiting))
		}
	}
	for _, limit := range []int{-1, -16, 65, 640} {
		if _, err := newModelRoute(modelConfig{QueueLimit: limit, QueueTimeoutMS: 30000}); err == nil {
			t.Errorf("queue limit %d should be rejected", limit)
		}
	}
}

// Active handlers hold forwarding tokens while queued waiters draw from the
// separate queue budget, so a full queue cannot starve in-flight work and no
// request is rejected merely for waiting.
func TestQueuedWaitersDoNotStarveActiveHandlers(t *testing.T) {
	const activeSlots = 13
	for _, queueLimit := range []int{16, 24} {
		t.Run(fmt.Sprintf("queueLimit%d", queueLimit), func(t *testing.T) {
			var mu sync.Mutex
			arrivals, peak, inHandler := 0, 0, 0
			release := make(chan struct{})
			key := filepath.Join(t.TempDir(), "key")
			if err := os.WriteFile(key, []byte("current-fixture"), 0600); err != nil {
				t.Fatal(err)
			}
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				if req.URL.Path == "/v1/models" {
					fmt.Fprint(w, `{"data":[{"id":"upstream"}]}`)
					return
				}
				_, _ = io.Copy(io.Discard, req.Body)
				mu.Lock()
				arrivals++
				inHandler++
				peak = max(peak, inHandler)
				block := arrivals <= activeSlots
				mu.Unlock()
				if block {
					<-release
				}
				mu.Lock()
				inHandler--
				mu.Unlock()
				w.WriteHeader(http.StatusOK)
			}))
			t.Cleanup(upstream.Close)
			r, err := newRouter(config{
				KeyFile: key, QueueLimit: queueLimit, QueueTimeoutMS: 30000,
				Backends: []backendConfig{{
					Name: "0", URL: upstream.URL + "/v1", Model: "upstream", Route: modelID,
					KeyFile: key, Limit: activeSlots, Enabled: true,
				}},
			})
			if err != nil {
				t.Fatal(err)
			}
			r.probe(r.backends[0])

			var wg sync.WaitGroup
			for i := range activeSlots {
				wg.Add(1)
				go func(i int) {
					defer wg.Done()
					r.ServeHTTP(httptest.NewRecorder(), chatReq(fmt.Sprintf("slot-%d", i)))
				}(i)
			}
			filled := time.Now().Add(4 * time.Second)
			for {
				r.mu.Lock()
				active := r.backends[0].active
				r.mu.Unlock()
				if active == activeSlots {
					break
				}
				if time.Now().After(filled) {
					t.Fatal("configured slots did not fill")
				}
				time.Sleep(5 * time.Millisecond)
			}

			var completed atomic.Int32
			codes := make([]int, queueLimit)
			for i := range queueLimit {
				wg.Add(1)
				go func(i int) {
					defer wg.Done()
					rec := httptest.NewRecorder()
					r.ServeHTTP(rec, chatReq(fmt.Sprintf("waiter-%d", i)))
					codes[i] = rec.Code
					completed.Add(1)
				}(i)
			}
			// Waiters must stay parked in the queue instead of being rejected
			// for lack of forwarding budget or completing early with an error.
			time.Sleep(300 * time.Millisecond)
			if completed.Load() != 0 {
				t.Fatalf("%d waiters settled before any slot freed", completed.Load())
			}
			close(release)
			settled := time.Now().Add(10 * time.Second)
			for completed.Load() < int32(queueLimit) && time.Now().Before(settled) {
				time.Sleep(5 * time.Millisecond)
			}
			if completed.Load() != int32(queueLimit) {
				t.Fatalf("only %d of %d waiters finished", completed.Load(), queueLimit)
			}
			for i, code := range codes {
				if code != http.StatusOK {
					t.Fatalf("waiter %d received %d instead of 200", i, code)
				}
			}
			wg.Wait()
			mu.Lock()
			peakConcurrency := peak
			mu.Unlock()
			if peakConcurrency > activeSlots {
				t.Fatalf("handler concurrency peaked at %d above %d configured slots", peakConcurrency, activeSlots)
			}
			r.mu.Lock()
			active := r.backends[0].active
			r.mu.Unlock()
			if active != 0 {
				t.Fatalf("%d slots stayed occupied after draining", active)
			}
		})
	}
}

func TestClientCancelIsNotChargedToBackend(t *testing.T) {
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		_, _ = io.Copy(io.Discard, req.Body)
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprintln(w, "data: {}")
		w.(http.Flusher).Flush()
		<-req.Context().Done()
	}))
	s := httptest.NewServer(r)
	defer s.Close()
	conn, err := net.Dial("tcp", strings.TrimPrefix(s.URL, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	req := chatReq("leaver")
	req.URL.Scheme, req.URL.Host = "http", strings.TrimPrefix(s.URL, "http://")
	if err := req.Write(conn); err != nil {
		t.Fatal(err)
	}
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	buf := make([]byte, 0, 512)
	chunk := make([]byte, 256)
	for !bytes.Contains(buf, []byte("data: {}")) {
		n, err := conn.Read(chunk)
		if err != nil {
			t.Fatalf("expected the first streamed event, got %v", err)
		}
		buf = append(buf, chunk[:n]...)
	}
	conn.Close() // Downstream client walks away mid-stream.
	waitAttempt(t, r)

	r.mu.Lock()
	b := r.backends[0]
	chats := b.telemetry.chats
	healthy, failures := b.healthy, b.gatewayFailures
	r.mu.Unlock()
	if !healthy || failures != 0 {
		t.Fatal("a client disconnect disturbed backend health or the gateway streak")
	}
	if chats[clientCanceled] != 1 || chats[otherFailure] != 0 || chats[succeeded] != 0 {
		t.Fatalf("cancel charged as success=%d other_failure=%d client_canceled=%d", chats[succeeded], chats[otherFailure], chats[clientCanceled])
	}

	w := httptest.NewRecorder()
	statusReq := httptest.NewRequest(http.MethodGet, "/v1/status", nil)
	statusReq.Header.Set("Authorization", "Bearer current-fixture")
	r.ServeHTTP(w, statusReq)
	var snapshot struct {
		Backends []struct {
			Name  string            `json:"name"`
			Chats map[string]uint64 `json:"chat_attempts"`
		} `json:"backends"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &snapshot); err != nil {
		t.Fatal(err)
	}
	if len(snapshot.Backends) != 1 {
		t.Fatalf("expected one backend in status, got %d", len(snapshot.Backends))
	}
	attempts := snapshot.Backends[0].Chats
	for bucket, want := range map[string]uint64{"client_canceled": 1, "other_failure": 0, "success": 0, "timeout": 0, "unreachable": 0} {
		got, present := attempts[bucket]
		if !present || got != want {
			t.Fatalf("status bucket %s = %d (present %t), want %d", bucket, got, present, want)
		}
	}
}

// A confirmation probe reserves the idle slot before the catalogue call, so a
// concurrent chat can neither race the verdict nor squeeze onto the backend.
func TestGatewayConfirmationReservesIdleSlot(t *testing.T) {
	var mode atomic.Int32 // 0 => dead engine, 1 => recovered
	var normalChats atomic.Int32
	confirmEntered := make(chan struct{}, 1)
	releaseConfirm := make(chan struct{})
	r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		var payload struct {
			MaxTokens int `json:"max_tokens"`
		}
		_ = json.NewDecoder(req.Body).Decode(&payload)
		if payload.MaxTokens == 1 && mode.Load() == 1 {
			select {
			case confirmEntered <- struct{}{}:
			default:
			}
			<-releaseConfirm
			fmt.Fprint(w, `{"choices":[{}]}`)
			return
		}
		if mode.Load() == 0 {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		normalChats.Add(1)
		fmt.Fprint(w, `{"choices":[{}]}`)
	}))
	b := r.backends[0]
	mode.Store(0)
	for range gatewayFailureThreshold {
		r.ServeHTTP(httptest.NewRecorder(), chatReq("race-session"))
	}
	r.mu.Lock()
	streak := b.gatewayFailures
	r.mu.Unlock()
	if streak != gatewayFailureThreshold || !b.healthy {
		t.Fatalf("setup failed: streak=%d healthy=%t", streak, b.healthy)
	}
	mode.Store(1)
	probeDone := make(chan struct{})
	go func() {
		defer close(probeDone)
		r.probe(b)
	}()
	select {
	case <-confirmEntered:
	case <-time.After(4 * time.Second):
		t.Fatal("gateway confirmation never reached the inference path")
	}

	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("intruder"))
	if w.Code != http.StatusTooManyRequests || normalChats.Load() != 0 {
		t.Fatalf("concurrent chat raced the reserved slot with %d and reached the backend %d times", w.Code, normalChats.Load())
	}
	close(releaseConfirm)
	select {
	case <-probeDone:
	case <-time.After(4 * time.Second):
		t.Fatal("confirmation probe hung")
	}
	r.mu.Lock()
	active, healthy, failures := b.active, b.healthy, b.gatewayFailures
	r.mu.Unlock()
	if active != 0 || !healthy || failures != 0 {
		t.Fatalf("reservation left active=%d healthy=%t gateway_failures=%d", active, healthy, failures)
	}
	w = httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("afterward"))
	if w.Code != http.StatusOK || normalChats.Load() != 1 {
		t.Fatalf("confirmed backend served %d with %d normal chats", w.Code, normalChats.Load())
	}
}
