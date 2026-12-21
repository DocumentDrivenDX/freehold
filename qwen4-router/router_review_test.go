package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"testing/synctest"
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
	for _, ms := range []int{1, 8000, 10000, 30000, 45000, 60000, 120000, 120001, 150000, 180000, 300000} {
		route, err := newModelRoute(modelConfig{QueueLimit: 1, QueueTimeoutMS: ms})
		if err != nil {
			t.Errorf("queue timeout %d ms should be accepted, got %v", ms, err)
			continue
		}
		if route.queueWait != time.Duration(ms)*time.Millisecond {
			t.Errorf("queue timeout %d ms became %v", ms, route.queueWait)
		}
	}
	for _, ms := range []int{-1, -30000, 300001, 3000000} {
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

func setRouteQueue(r *router, limit int, timeout time.Duration) *modelRoute {
	route := r.models[modelID]
	route.waiting = make(chan struct{}, limit)
	route.queueWait = timeout
	return route
}

func fetchQueueStatus(t *testing.T, r *router) queueStatus {
	t.Helper()
	w := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodGet, "/v1/status", nil)
	req.Header.Set("Authorization", "Bearer current-fixture")
	r.ServeHTTP(w, req)
	if w.Code != http.StatusOK {
		t.Fatalf("status returned %d", w.Code)
	}
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(w.Body.Bytes(), &raw); err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{"started_at", "observed_at", "queue", "backends"} {
		if _, ok := raw[key]; !ok {
			t.Fatalf("status omitted legacy field %s", key)
		}
	}
	var snapshot struct {
		StartedAt  string            `json:"started_at"`
		ObservedAt string            `json:"observed_at"`
		Backends   []json.RawMessage `json:"backends"`
		Queue      queueStatus       `json:"queue"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &snapshot); err != nil {
		t.Fatal(err)
	}
	if snapshot.StartedAt == "" || snapshot.ObservedAt == "" || len(snapshot.Backends) != len(r.backends) {
		t.Fatal("status lost legacy timestamps or backend entries")
	}
	if len(snapshot.Queue.Rejections) != len(rejectionReasons) {
		t.Fatalf("status returned %d rejection reasons, want %d", len(snapshot.Queue.Rejections), len(rejectionReasons))
	}
	for _, reason := range rejectionReasons {
		if _, ok := snapshot.Queue.Rejections[string(reason)]; !ok {
			t.Fatalf("status omitted rejection reason %s", reason)
		}
	}
	return snapshot.Queue
}

func captureRejectionLog(t *testing.T, fn func()) string {
	t.Helper()
	var buf bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&buf)
	defer log.SetOutput(prev)
	fn()
	return buf.String()
}

func TestStatusQueueWaitAndRejectionReasons(t *testing.T) {
	t.Run("initial", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			w.WriteHeader(http.StatusOK)
		}))
		q := fetchQueueStatus(t, r)
		if q.Wait.Samples != 0 || q.Wait.TotalMS != 0 || q.Wait.MaxMS != 0 {
			t.Fatalf("fresh queue wait stats nonzero: %+v", q.Wait)
		}
		for _, reason := range rejectionReasons {
			if q.Rejections[string(reason)] != 0 {
				t.Fatalf("fresh rejection %s=%d", reason, q.Rejections[string(reason)])
			}
		}
	})

	t.Run("admission_full", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			w.WriteHeader(http.StatusOK)
		}))
		r.buffering = make(chan struct{}, 1)
		r.buffering <- struct{}{}
		r.queued = make(chan struct{}, 1)
		r.queued <- struct{}{}
		w := httptest.NewRecorder()
		logged := captureRejectionLog(t, func() { r.ServeHTTP(w, chatReq("admit")) })
		if w.Code != http.StatusTooManyRequests {
			t.Fatalf("full admission returned %d", w.Code)
		}
		q := fetchQueueStatus(t, r)
		if q.Rejections[string(reasonAdmissionFull)] != 1 {
			t.Fatalf("admission_full=%d", q.Rejections[string(reasonAdmissionFull)])
		}
		if !strings.Contains(logged, "status=429 reason=admission_full model=-") {
			t.Fatalf("missing structured rejection log: %q", logged)
		}
	})

	t.Run("queue_full", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			w.WriteHeader(http.StatusOK)
		}))
		route := setRouteQueue(r, 1, 2*time.Second)
		r.mu.Lock()
		r.backends[0].active = r.backends[0].Limit
		r.mu.Unlock()

		first := make(chan int, 1)
		go func() {
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, chatReq("waiter"))
			first <- rec.Code
		}()
		deadline := time.Now().Add(2 * time.Second)
		for len(route.waiting) != 1 {
			if time.Now().After(deadline) {
				t.Fatal("first waiter never enrolled in the queue")
			}
			time.Sleep(2 * time.Millisecond)
		}
		w := httptest.NewRecorder()
		logged := captureRejectionLog(t, func() { r.ServeHTTP(w, chatReq("overflow")) })
		if w.Code != http.StatusTooManyRequests {
			t.Fatalf("overflow waiter returned %d", w.Code)
		}
		q := fetchQueueStatus(t, r)
		if q.Rejections[string(reasonQueueFull)] != 1 {
			t.Fatalf("queue_full=%d", q.Rejections[string(reasonQueueFull)])
		}
		if !strings.Contains(logged, "status=429 reason=queue_full model="+modelID) {
			t.Fatalf("missing structured queue_full log: %q", logged)
		}
		r.mu.Lock()
		r.backends[0].active--
		route.notify()
		r.mu.Unlock()
		select {
		case code := <-first:
			if code != http.StatusOK {
				t.Fatalf("parked waiter returned %d after release", code)
			}
		case <-time.After(2 * time.Second):
			t.Fatal("parked waiter did not finish after release")
		}
	})

	t.Run("queue_timeout_and_wait_stats", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			w.WriteHeader(http.StatusOK)
		}))
		setRouteQueue(r, 2, 80*time.Millisecond)
		r.mu.Lock()
		r.backends[0].active = r.backends[0].Limit
		r.mu.Unlock()
		w := httptest.NewRecorder()
		logged := captureRejectionLog(t, func() { r.ServeHTTP(w, chatReq("timeout")) })
		if w.Code != http.StatusTooManyRequests || !strings.Contains(w.Body.String(), "no backend slot available") {
			t.Fatalf("timed-out wait returned %d %s", w.Code, w.Body.String())
		}
		q := fetchQueueStatus(t, r)
		if q.Rejections[string(reasonQueueTimeout)] != 1 {
			t.Fatalf("queue_timeout=%d", q.Rejections[string(reasonQueueTimeout)])
		}
		if q.Wait.Samples != 1 || q.Wait.TotalMS <= 0 || q.Wait.MaxMS < q.Wait.TotalMS {
			t.Fatalf("timed-out queue wait stats wrong: %+v", q.Wait)
		}
		if !strings.Contains(logged, "status=429 reason=queue_timeout model="+modelID) {
			t.Fatalf("missing structured queue_timeout log: %q", logged)
		}
	})

	t.Run("successful_queue_wait", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			w.WriteHeader(http.StatusOK)
		}))
		route := setRouteQueue(r, 2, 2*time.Second)
		r.mu.Lock()
		r.backends[0].active = r.backends[0].Limit
		r.mu.Unlock()
		done := make(chan int, 1)
		go func() {
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, chatReq("waiter-ok"))
			done <- rec.Code
		}()
		deadline := time.Now().Add(2 * time.Second)
		for len(route.waiting) != 1 {
			if time.Now().After(deadline) {
				t.Fatal("waiter never enrolled")
			}
			time.Sleep(2 * time.Millisecond)
		}
		time.Sleep(20 * time.Millisecond)
		r.mu.Lock()
		r.backends[0].active--
		route.notify()
		r.mu.Unlock()
		select {
		case code := <-done:
			if code != http.StatusOK {
				t.Fatalf("waiter returned %d", code)
			}
		case <-time.After(2 * time.Second):
			t.Fatal("waiter did not finish")
		}
		q := fetchQueueStatus(t, r)
		if q.Wait.Samples != 1 || q.Wait.TotalMS <= 0 || q.Wait.MaxMS < q.Wait.TotalMS {
			t.Fatalf("successful queue wait stats wrong: %+v", q.Wait)
		}
		for _, reason := range rejectionReasons {
			if q.Rejections[string(reason)] != 0 {
				t.Fatalf("successful wait counted rejection %s=%d", reason, q.Rejections[string(reason)])
			}
		}
	})

	t.Run("pin_busy", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			w.WriteHeader(http.StatusOK)
		}))
		route := setRouteQueue(r, 2, 60*time.Millisecond)
		warm := httptest.NewRecorder()
		r.ServeHTTP(warm, chatReq("pinned"))
		if warm.Code != http.StatusOK {
			t.Fatalf("pin warmup returned %d", warm.Code)
		}
		r.mu.Lock()
		if route.pins["pinned"].backend != r.backends[0] {
			r.mu.Unlock()
			t.Fatal("warmup did not pin backend 0")
		}
		r.backends[0].active = r.backends[0].Limit
		r.mu.Unlock()
		w := httptest.NewRecorder()
		logged := captureRejectionLog(t, func() { r.ServeHTTP(w, chatReq("pinned")) })
		if w.Code != http.StatusTooManyRequests {
			t.Fatalf("busy pin returned %d", w.Code)
		}
		q := fetchQueueStatus(t, r)
		if q.Rejections[string(reasonPinBusy)] != 1 || q.Rejections[string(reasonQueueTimeout)] != 0 {
			t.Fatalf("pin rejection counts wrong: %+v", q.Rejections)
		}
		if !strings.Contains(logged, "status=429 reason=pin_busy model="+modelID) {
			t.Fatalf("missing structured pin_busy log: %q", logged)
		}
	})

	t.Run("no_backend", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			w.WriteHeader(http.StatusOK)
		}))
		r.mu.Lock()
		r.backends[0].healthy = false
		r.mu.Unlock()
		w := httptest.NewRecorder()
		logged := captureRejectionLog(t, func() { r.ServeHTTP(w, chatReq("down")) })
		if w.Code != http.StatusServiceUnavailable || !strings.Contains(w.Body.String(), "no backend slot available") {
			t.Fatalf("down pool returned %d %s", w.Code, w.Body.String())
		}
		q := fetchQueueStatus(t, r)
		if q.Rejections[string(reasonNoBackend)] != 1 {
			t.Fatalf("no_backend=%d", q.Rejections[string(reasonNoBackend)])
		}
		if !strings.Contains(logged, "status=503 reason=no_backend model="+modelID) {
			t.Fatalf("missing structured no_backend log: %q", logged)
		}
	})

	t.Run("no_backend_after_failover", func(t *testing.T) {
		r, _ := testRouter(t,
			http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				w.WriteHeader(http.StatusBadGateway)
			}),
			http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				w.WriteHeader(http.StatusBadGateway)
			}),
		)
		w := httptest.NewRecorder()
		r.ServeHTTP(w, chatReq("exhausted"))
		if w.Code != http.StatusServiceUnavailable || !strings.Contains(w.Body.String(), "no backend available") {
			t.Fatalf("exhausted pool returned %d %s", w.Code, w.Body.String())
		}
		q := fetchQueueStatus(t, r)
		if q.Rejections[string(reasonNoBackend)] != 1 {
			t.Fatalf("exhausted no_backend=%d", q.Rejections[string(reasonNoBackend)])
		}
	})
}

func TestFailoverGetsFreshQueueDeadline(t *testing.T) {
	firstReached := make(chan struct{})
	releaseFirst := make(chan struct{})
	r, _ := testRouter(t,
		http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			_, _ = io.Copy(io.Discard, req.Body)
			close(firstReached)
			<-releaseFirst
			w.WriteHeader(http.StatusBadGateway)
		}),
		http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			_, _ = io.Copy(io.Discard, req.Body)
			w.WriteHeader(http.StatusOK)
		}),
	)
	route := setRouteQueue(r, 2, 100*time.Millisecond)
	type result struct {
		code    int
		backend string
	}
	done := make(chan result, 1)
	go func() {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, chatReq("failover"))
		done <- result{rec.Code, rec.Header().Get("X-Qwen-Backend")}
	}()
	select {
	case <-firstReached:
	case <-time.After(2 * time.Second):
		t.Fatal("first attempt never reached upstream")
	}
	// Occupy the alternate slot while the first attempt outlives the original
	// queue deadline, so the retry must wait under a refreshed deadline.
	r.mu.Lock()
	r.backends[1].active = r.backends[1].Limit
	r.mu.Unlock()
	time.Sleep(250 * time.Millisecond)
	close(releaseFirst)

	parked := time.Now().Add(2 * time.Second)
	for len(route.waiting) != 1 {
		select {
		case res := <-done:
			t.Fatalf("failover did not get a fresh queue deadline; finished %d via %q", res.code, res.backend)
		default:
		}
		if time.Now().After(parked) {
			t.Fatal("failover retry never parked behind the occupied alternate")
		}
		time.Sleep(2 * time.Millisecond)
	}
	r.mu.Lock()
	r.backends[1].active--
	route.notify()
	r.mu.Unlock()
	select {
	case res := <-done:
		if res.code != http.StatusOK || res.backend != "1" {
			t.Fatalf("refreshed-deadline retry returned %d via %q", res.code, res.backend)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("refreshed-deadline retry did not finish")
	}
	q := fetchQueueStatus(t, r)
	if q.Wait.Samples != 1 || q.Rejections[string(reasonQueueTimeout)] != 0 {
		t.Fatalf("failover telemetry wrong: wait=%+v rejections=%+v", q.Wait, q.Rejections)
	}
}

// Active handlers hold forwarding tokens while queued waiters draw from the
// separate queue budget. Channel gates make every assertion deterministic: no
// elapsed-time releases, no oversized slot counts. The tests saturate the
// forwarding budget, prove queue-budget waiters cannot exceed QueueLimit, and
// prove a canceled or expired waiter hands its token back even when the
// forwarding channel is momentarily ready.
func TestQueuedWaitersRespectQueueLimit(t *testing.T) {
	const queueLimit = 3
	gate := make(chan struct{})
	var entered atomic.Int32
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if req.URL.Path == "/v1/models" {
			fmt.Fprint(w, `{"data":[{"id":"upstream"}]}`)
			return
		}
		_, _ = io.Copy(io.Discard, req.Body)
		entered.Add(1)
		select {
		case <-gate:
		case <-req.Context().Done():
		}
		w.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(upstream.Close)
	// The gate must open even when an assertion fails mid-test, or the blocked
	// handler keeps the test server alive through its cleanup.
	var gateOnce sync.Once
	releaseGate := func() { gateOnce.Do(func() { close(gate) }) }
	t.Cleanup(releaseGate)

	key := filepath.Join(t.TempDir(), "key")
	if err := os.WriteFile(key, []byte("current-fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	r, err := newRouter(config{
		KeyFile: key,
		Models:  map[string]modelConfig{modelID: {QueueLimit: queueLimit, QueueTimeoutMS: 30000}},
		Backends: []backendConfig{{
			Name: "0", URL: upstream.URL + "/v1", Model: "upstream", Route: modelID,
			KeyFile: key, Limit: 1, Enabled: true,
		}},
	})
	if err != nil {
		t.Fatal(err)
	}
	r.probe(r.backends[0])
	// Saturate the forwarding budget before any chat arrives: one live handler
	// will claim the last free token, leaving every later request in the queue.
	r.buffering = make(chan struct{}, maxBufferedRequests)
	for range maxBufferedRequests - 1 {
		r.buffering <- struct{}{}
	}

	held := make(chan int, 1)
	go func() {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, chatReq("holder"))
		held <- rec.Code
	}()
	filled := time.Now().Add(4 * time.Second)
	for entered.Load() != 1 {
		if time.Now().After(filled) {
			t.Fatal("the holder never reached the gated upstream")
		}
		time.Sleep(5 * time.Millisecond)
	}

	var wg sync.WaitGroup
	codes := make([]int, queueLimit)
	for i := range queueLimit {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, chatReq(fmt.Sprintf("waiter-%d", i)))
			codes[i] = rec.Code
		}(i)
	}
	parked := time.Now().Add(4 * time.Second)
	for len(r.models[modelID].waiting) < queueLimit {
		if time.Now().After(parked) {
			t.Fatalf("only %d of %d waiters enrolled in the queue budget", len(r.models[modelID].waiting), queueLimit)
		}
		time.Sleep(5 * time.Millisecond)
	}

	// One more arrival beyond QueueLimit must be rejected outright instead of
	// squeezing past the queue cap.
	extra := make(chan int, 1)
	go func() {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, chatReq("overflow"))
		extra <- rec.Code
	}()
	select {
	case code := <-extra:
		if code != http.StatusTooManyRequests {
			t.Fatalf("waiter beyond QueueLimit received %d instead of 429", code)
		}
	case <-time.After(4 * time.Second):
		t.Fatal("waiter beyond QueueLimit was neither rejected nor parked")
	}

	releaseGate()
	finished := make(chan struct{})
	go func() { wg.Wait(); close(finished) }()
	select {
	case <-finished:
	case <-time.After(10 * time.Second):
		t.Fatal("queued waiters did not settle after the gate opened")
	}
	for i, code := range codes {
		if code != http.StatusOK {
			t.Fatalf("waiter %d received %d instead of 200", i, code)
		}
	}
	select {
	case code := <-held:
		if code != http.StatusOK {
			t.Fatalf("holder received %d instead of 200", code)
		}
	default:
		t.Fatal("holder did not finish with the gate open")
	}
	r.mu.Lock()
	active := r.backends[0].active
	r.mu.Unlock()
	if active != 0 || len(r.models[modelID].waiting) != 0 || len(r.queued) != 0 {
		t.Fatalf("budget leaked after draining: active=%d waiting=%d queued=%d", active, len(r.models[modelID].waiting), len(r.queued))
	}
}

// A waiter whose context was canceled or whose queue deadline passed must never
// win promotion, even when the forwarding channel is momentarily ready; it hands
// its queue token back so the budgets stay usable.
func TestCanceledOrExpiredWaiterReturnsTokenWhenForwardingReady(t *testing.T) {
	canceled, cancel := context.WithCancel(context.Background())
	cancel()
	for _, tc := range []struct {
		name     string
		ctx      context.Context
		deadline time.Time
	}{
		{"canceled", canceled, time.Now().Add(time.Minute)},
		{"expired", context.Background(), time.Now().Add(-time.Second)},
	} {
		t.Run(tc.name, func(t *testing.T) {
			buf := make(chan struct{}, maxBufferedRequests)
			q := make(chan struct{}, maxQueuedRequests)
			// The forwarding channel has room, so the send inside promote would
			// succeed if the waiter were allowed to claim the token.
			admit := &admission{buffering: buf, queued: q, inQueue: true}
			q <- struct{}{}
			if admit.promote(tc.ctx, tc.deadline, make(chan time.Time)) {
				t.Fatal("dead waiter won promotion against a ready forwarding channel")
			}
			if len(buf) != 0 {
				t.Fatal("dead waiter claimed a forwarding token before dying")
			}
			admit.release()
			if admit.forwarding || admit.inQueue || len(buf) != 0 || len(q) != 0 {
				t.Fatal("dead waiter leaked a budget token")
			}
		})
	}
	// Control: a live waiter within its deadline promotes onto the same channel.
	buf := make(chan struct{}, 1)
	q := make(chan struct{}, 1)
	admit := &admission{buffering: buf, queued: q, inQueue: true}
	q <- struct{}{}
	if !admit.promote(context.Background(), time.Now().Add(time.Minute), make(chan time.Time)) {
		t.Fatal("live waiter failed to promote onto a ready forwarding channel")
	}
	admit.release()
	if len(buf) != 0 || len(q) != 0 {
		t.Fatal("promoted waiter leaked a budget token")
	}
}

// A request that dropped its forwarding token when it joined the queue must
// reclaim that token before it reserves any backend slot. The bubble's Wait
// returns only once the waiter has consumed the wake and blocked inside
// promote's send, with the slot already free. Reserve-first code would have
// active > 0 or a finished result at that barrier, so the failure does not
// depend on a sleep window. The gate stays shut until that barrier passes.
func TestQueueEntryWaiterPromotesBeforeReservingSlot(t *testing.T) {
	key := filepath.Join(t.TempDir(), "key")
	if err := os.WriteFile(key, []byte("current-fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	synctest.Test(t, func(t *testing.T) {
		// No probe: acquire only reads the healthy flag and the slot count,
		// and a bubble must not dial a real server.
		r, err := newRouter(config{
			KeyFile: key,
			Models:  map[string]modelConfig{modelID: {QueueLimit: 1, QueueTimeoutMS: 30000}},
			Backends: []backendConfig{{
				Name: "0", URL: "http://127.0.0.1:1/v1", Model: "upstream", Route: modelID,
				KeyFile: key, Limit: 1, Enabled: true,
			}},
		})
		if err != nil {
			t.Fatal(err)
		}
		b := r.backends[0]
		route := r.models[modelID]
		buf := make(chan struct{}, 1)
		q := make(chan struct{}, maxQueuedRequests)
		// The arrival owns the last free forwarding token and finds the single
		// backend slot held by an in-flight handler, so it must drop its token
		// into the queue budget at enterQueue().
		admit := &admission{buffering: buf, queued: q, forwarding: true}
		buf <- struct{}{}
		r.mu.Lock()
		b.healthy = true
		b.active++
		r.mu.Unlock()

		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		// A failed assertion still has to unblock the waiter. Draining the
		// forwarding token and canceling the context cover both selects.
		defer func() {
			select {
			case <-buf:
			default:
			}
		}()

		type slotResult struct {
			backend *backend
			status  int
		}
		results := make(chan slotResult, 1)
		go func() {
			slot, status, _ := r.waitForSlot(ctx, route, "", map[*backend]bool{}, time.Now().Add(30*time.Second), admit)
			results <- slotResult{slot, status}
		}()
		synctest.Wait()
		if len(q) == 0 || len(route.waiting) == 0 || len(buf) != 0 || admit.forwarding || !admit.inQueue {
			t.Fatal("arrival never swapped its forwarding token for the queue budget")
		}
		// The freed slot is published with the wake, but the forwarding
		// channel is filled first. Wait returns only after the waiter has
		// taken the wake and blocked in promote's send. The gate is still
		// shut, so a reservation here can only come from reserve-first code.
		buf <- struct{}{}
		r.mu.Lock()
		b.active--
		route.notify()
		r.mu.Unlock()
		synctest.Wait()
		r.mu.Lock()
		active := b.active
		r.mu.Unlock()
		if active != 0 || admit.forwarding || !admit.inQueue || len(q) != 1 || len(buf) != 1 {
			t.Fatalf("waiter left the queue budget or reserved early: active=%d forwarding=%t inQueue=%t buffering=%d queued=%d", active, admit.forwarding, admit.inQueue, len(buf), len(q))
		}
		select {
		case res := <-results:
			t.Fatalf("waiter settled with status %d without a promotable forwarding token", res.status)
		default:
		}
		// Open the gate: the pending send completes, promotion drains the
		// queue token, and only then may the slot be reserved.
		<-buf
		res := <-results
		if res.status != 0 || res.backend != b {
			t.Fatalf("waiter woke with backend %v status %d instead of the reserved slot", res.backend, res.status)
		}
		if len(route.waiting) != 0 {
			t.Fatal("queue enrollment leaked after the wakeup")
		}
		r.mu.Lock()
		active = b.active
		r.mu.Unlock()
		if active != 1 {
			t.Fatalf("promoted waiter holds active=%d slots, want 1", active)
		}
		if len(buf) != 1 || len(q) != 0 || !admit.forwarding || admit.inQueue {
			t.Fatalf("waiter finished with buffering=%d queued=%d forwarding=%t inQueue=%t, want one forwarding token", len(buf), len(q), admit.forwarding, admit.inQueue)
		}
		admit.release()
		r.mu.Lock()
		b.active--
		r.mu.Unlock()
		if len(buf) != 0 || len(q) != 0 {
			t.Fatal("promoted waiter leaked a budget token")
		}
	})
}

// A waiter whose queue deadline passed while its promotion send was already
// committed must hand the claimed forwarding token straight back. Occupying
// the channel keeps the send parked inside the select with a live context and
// a dead expiry channel. Wait proves that select is entered while the
// deadline is still in the future, so a pre-check return cannot satisfy the
// test; the clock then passes the deadline underneath the parked send, and
// only the post-claim re-check can drain the token.
func TestExpiredWaiterDrainsTokenClaimedMidPromotion(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		buf := make(chan struct{}, 1)
		q := make(chan struct{}, maxQueuedRequests)
		admit := &admission{buffering: buf, queued: q, inQueue: true}
		q <- struct{}{}   // the parked waiter's queue token survives a failed promote
		buf <- struct{}{} // occupancy: the claim completes only when this test drains it
		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		defer func() {
			select {
			case <-buf:
			default:
			}
		}()
		deadline := time.Now().Add(time.Hour)
		expired := make(chan time.Time)
		done := make(chan bool, 1)
		go func() { done <- admit.promote(ctx, deadline, expired) }()
		// The send cannot finish, the context stays live, and expired never
		// fires, so Wait returns only when promote is blocked in its select.
		// The deadline is still ahead, so this cannot be the pre-check
		// return; that path would already have delivered done.
		synctest.Wait()
		if !time.Now().Before(deadline) {
			t.Fatal("deadline passed before the waiter entered select")
		}
		select {
		case ok := <-done:
			t.Fatalf("promote returned %t before the forwarding gate opened", ok)
		default:
		}
		// The parked select does not watch the deadline. Advancing the clock
		// leaves the goroutine inside the send, past the pre-check.
		synctest.Sleep(time.Until(deadline) + time.Nanosecond)
		if time.Now().Before(deadline) {
			t.Fatal("queue deadline did not pass while the waiter was parked in select")
		}
		select {
		case ok := <-done:
			t.Fatalf("promote returned %t at the pre-check after the deadline; the post-claim drain never ran", ok)
		default:
		}
		<-buf // the gate opens: the pending send now claims the token
		if <-done {
			t.Fatal("expired waiter won promotion past its deadline")
		}
		if len(buf) != 0 {
			t.Fatal("expired waiter kept the forwarding token it claimed after dying")
		}
		if !admit.inQueue || len(q) != 1 {
			t.Fatal("expired waiter dropped its queue token before release")
		}
		admit.release()
		if admit.inQueue || len(buf) != 0 || len(q) != 0 {
			t.Fatal("expired waiter leaked a budget token")
		}
	})
}

// leaveMidResponse dials the router over a raw connection, sends a chat
// request, reads until the marker shows up in the response, then hangs up so
// the router observes a downstream disconnect mid-body copy.
func leaveMidResponse(t *testing.T, s *httptest.Server, id, marker string) {
	t.Helper()
	conn, err := net.Dial("tcp", strings.TrimPrefix(s.URL, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	req := chatReq(id)
	req.URL.Scheme, req.URL.Host = "http", strings.TrimPrefix(s.URL, "http://")
	if err := req.Write(conn); err != nil {
		t.Fatal(err)
	}
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	buf := make([]byte, 0, 512)
	chunk := make([]byte, 256)
	for !bytes.Contains(buf, []byte(marker)) {
		n, err := conn.Read(chunk)
		if err != nil {
			t.Fatalf("expected %q in the response body, got %v", marker, err)
		}
		buf = append(buf, chunk[:n]...)
	}
	conn.Close() // Downstream client walks away mid-response.
}

// checkLegacyStatusBuckets verifies every legacy /v1/status chat key exactly:
// the known buckets carry the expected counts and no unknown key leaks through.
func checkLegacyStatusBuckets(t *testing.T, r *router, want map[string]uint64) {
	t.Helper()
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
	if len(attempts) != len(chatOutcomes) {
		t.Fatalf("status exposed %d chat buckets, expected the %d legacy keys", len(attempts), len(chatOutcomes))
	}
	for bucket, expected := range want {
		got, present := attempts[bucket]
		if !present || got != expected {
			t.Fatalf("status bucket %s = %d (present %t), want %d", bucket, got, present, expected)
		}
	}
}

// A downstream disconnect is charged to client_canceled, never to the backend,
// whether it lands mid-stream on a 2xx response or mid-copy of a non-2xx body.
func TestClientCancelIsNotChargedToBackend(t *testing.T) {
	assertCanceled := func(t *testing.T, r *router) {
		t.Helper()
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
		checkLegacyStatusBuckets(t, r, map[string]uint64{
			"client_canceled": 1, "success": 0, "other_failure": 0,
			"timeout": 0, "unreachable": 0, "upstream_502_504": 0,
		})
	}

	t.Run("stream", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			_, _ = io.Copy(io.Discard, req.Body)
			w.Header().Set("Content-Type", "text/event-stream")
			fmt.Fprintln(w, "data: {}")
			w.(http.Flusher).Flush()
			<-req.Context().Done()
		}))
		s := httptest.NewServer(r)
		defer s.Close()
		leaveMidResponse(t, s, "leaver", "data: {}")
		assertCanceled(t, r)
	})

	t.Run("non-2xx-body", func(t *testing.T) {
		r, _ := testRouter(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			_, _ = io.Copy(io.Discard, req.Body)
			w.Header().Set("Content-Type", "text/plain")
			w.WriteHeader(http.StatusBadRequest)
			fmt.Fprint(w, "partial-error-body ")
			if f, ok := w.(http.Flusher); ok {
				f.Flush()
			}
			chunk := bytes.Repeat([]byte("x"), 64<<10)
			for i := 0; i < 40; i++ { // Keep the error body streaming past the marker.
				if _, err := w.Write(chunk); err != nil {
					return
				}
				if f, ok := w.(http.Flusher); ok {
					f.Flush()
				}
				time.Sleep(20 * time.Millisecond)
			}
		}))
		s := httptest.NewServer(r)
		defer s.Close()
		leaveMidResponse(t, s, "leaver-non2xx", "partial-error-body")
		assertCanceled(t, r)
	})
}

// A confirmation probe reserves the idle slot before the catalogue call, so a
// concurrent chat can neither race the verdict nor squeeze onto the backend —
// even on a multi-slot backend where free slots remain — and parked requests
// wake when the reservation releases.
func TestGatewayConfirmationReservesIdleSlot(t *testing.T) {
	const slots = 4       // Exclusion must not rely on a fully occupied backend.
	var mode atomic.Int32 // 0 => dead engine, 1 => recovered
	var mu sync.Mutex
	normalChats, confirmations := 0, 0
	catalogueHold := false
	catalogueSeen := make(chan struct{}, 1)
	catalogueGate := make(chan struct{})
	confirmEntered := make(chan struct{}, 1)
	releaseConfirm := make(chan struct{})

	key := filepath.Join(t.TempDir(), "key")
	if err := os.WriteFile(key, []byte("current-fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if req.URL.Path == "/v1/models" {
			mu.Lock()
			hold := catalogueHold
			mu.Unlock()
			if hold {
				select {
				case catalogueSeen <- struct{}{}:
				default:
				}
				<-catalogueGate
			}
			fmt.Fprint(w, `{"data":[{"id":"upstream"}]}`)
			return
		}
		var payload struct {
			MaxTokens int `json:"max_tokens"`
		}
		_ = json.NewDecoder(req.Body).Decode(&payload)
		// Never hold mu across a gate wait: the test reads these counters
		// while the confirmation handler is parked.
		if payload.MaxTokens == 1 && mode.Load() == 1 {
			mu.Lock()
			confirmations++
			mu.Unlock()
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
		mu.Lock()
		normalChats++
		mu.Unlock()
		fmt.Fprint(w, `{"choices":[{}]}`)
	}))
	t.Cleanup(upstream.Close)
	// Gates open even when an assertion fails mid-test, so blocked handlers
	// cannot keep the test server alive through its cleanup.
	var catalogueOnce, confirmOnce sync.Once
	releaseCatalogue := func() { catalogueOnce.Do(func() { close(catalogueGate) }) }
	releaseConfirmation := func() { confirmOnce.Do(func() { close(releaseConfirm) }) }
	t.Cleanup(releaseCatalogue)
	t.Cleanup(releaseConfirmation)
	r, err := newRouter(config{
		KeyFile: key,
		Models:  map[string]modelConfig{modelID: {QueueLimit: 1, QueueTimeoutMS: 30000}},
		Backends: []backendConfig{{
			Name: "0", URL: upstream.URL + "/v1", Model: "upstream", Route: modelID,
			KeyFile: key, Limit: slots, Enabled: true,
		}},
	})
	if err != nil {
		t.Fatal(err)
	}
	b := r.backends[0]
	mode.Store(0)
	r.probe(b)
	if !b.healthy {
		t.Fatal("setup probe did not mark the backend healthy")
	}

	// Three gateway failures from one session build a streak without opening
	// the circuit, so the next probe owes an inference confirmation.
	for range gatewayFailureThreshold {
		r.ServeHTTP(httptest.NewRecorder(), chatReq("streak-session"))
	}
	r.mu.Lock()
	streak, healthy, cooled := b.gatewayFailures, b.healthy, !b.cooldownUntil.IsZero()
	r.mu.Unlock()
	if streak != gatewayFailureThreshold || !healthy || cooled {
		t.Fatalf("setup failed: streak=%d healthy=%t cooled-down=%t", streak, healthy, cooled)
	}

	// Gate the catalogue deterministically: the probe holds its reservation
	// across the whole confirmation window, catalogue call included.
	mode.Store(1)
	mu.Lock()
	catalogueHold = true
	mu.Unlock()
	probeDone := make(chan struct{})
	go func() {
		defer close(probeDone)
		r.probe(b)
	}()
	select {
	case <-catalogueSeen:
	case <-time.After(4 * time.Second):
		t.Fatal("confirmation never reached the gated catalogue call")
	}
	r.mu.Lock()
	active, confirming := b.active, b.confirming
	r.mu.Unlock()
	if active != 1 || !confirming {
		t.Fatalf("reservation not held during the catalogue phase: active=%d confirming=%t", active, confirming)
	}

	// One request parks behind the reserved multi-slot backend; the queue is
	// then full, so any further chat is rejected without reaching upstream.
	parked := make(chan int, 1)
	go func() {
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, chatReq("parker"))
		parked <- rec.Code
	}()
	enrolled := time.Now().Add(4 * time.Second)
	for {
		r.mu.Lock()
		waiting := len(r.models[modelID].waiting)
		r.mu.Unlock()
		if waiting == 1 {
			break
		}
		if time.Now().After(enrolled) {
			t.Fatal("chat never parked behind the confirmed backend")
		}
		time.Sleep(5 * time.Millisecond)
	}
	w := httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("overflow"))
	mu.Lock()
	reached := normalChats
	mu.Unlock()
	if w.Code != http.StatusTooManyRequests || reached != 0 {
		t.Fatalf("chat squeezed onto the confirmed multi-slot backend with %d and reached upstream %d times", w.Code, reached)
	}

	// A previously pinned session must face the same exclusion as fresh ones.
	w = httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("streak-session"))
	mu.Lock()
	reached = normalChats
	mu.Unlock()
	if w.Code != http.StatusTooManyRequests || reached != 0 {
		t.Fatalf("pinned session squeezed onto the confirmed multi-slot backend with %d and reached upstream %d times", w.Code, reached)
	}

	// Release the catalogue; the confirmation inference begins under the same
	// reservation and a second overflow attempt must stay rejected.
	releaseCatalogue()
	select {
	case <-confirmEntered:
	case <-time.After(4 * time.Second):
		t.Fatal("gateway confirmation never reached the inference path")
	}
	w = httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("overflow-again"))
	mu.Lock()
	reached = normalChats
	mu.Unlock()
	if w.Code != http.StatusTooManyRequests || reached != 0 {
		t.Fatalf("confirmation-phase chat raced the reservation with %d and reached upstream %d times", w.Code, reached)
	}

	// The pinned session stays excluded through the whole confirmation window.
	w = httptest.NewRecorder()
	r.ServeHTTP(w, chatReq("streak-session"))
	mu.Lock()
	reached = normalChats
	mu.Unlock()
	if w.Code != http.StatusTooManyRequests || reached != 0 {
		t.Fatalf("pinned session raced the confirmation with %d and reached upstream %d times", w.Code, reached)
	}

	releaseConfirmation()
	select {
	case <-probeDone:
	case <-time.After(4 * time.Second):
		t.Fatal("confirmation probe hung")
	}
	select {
	case code := <-parked:
		if code != http.StatusOK {
			t.Fatalf("parked waiter woke to %d instead of 200", code)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("parked waiter never woke when the confirmation released its lock")
	}
	mu.Lock()
	reached, confirmed := normalChats, confirmations
	mu.Unlock()
	if reached != 1 || confirmed != 1 {
		t.Fatalf("parked wakeup served %d normal chats (want 1) after %d confirmations (want 1)", reached, confirmed)
	}
	r.mu.Lock()
	active, healthy, failures, confirming := b.active, b.healthy, b.gatewayFailures, b.confirming
	waiting := len(r.models[modelID].waiting)
	r.mu.Unlock()
	if active != 0 || confirming || !healthy || failures != 0 {
		t.Fatalf("reservation left active=%d confirming=%t healthy=%t gateway_failures=%d", active, confirming, healthy, failures)
	}
	if waiting != 0 {
		t.Fatal("queue did not drain after the wakeup")
	}
}
