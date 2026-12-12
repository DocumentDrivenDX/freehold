package main

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"
)

const (
	modelID    = "qwen4-35b-a3b"
	pinTTL     = 24 * time.Hour
	maxPins    = 65536
	probeEvery = 5 * time.Second
)

type backendConfig struct {
	Name, URL, Model, KeyFile string
	Limit                     int
	Enabled                   bool
}

type config struct {
	Listen, KeyFile            string
	QueueLimit, QueueTimeoutMS int
	Backends                   []backendConfig
}

type backend struct {
	backendConfig
	base       *url.URL
	key        string
	healthy    bool
	generation uint64
	active     int
	telemetry  backendTelemetry
}

type pin struct {
	backend *backend
	touched time.Time
}

type router struct {
	key       string
	backends  []*backend
	transport *http.Transport
	mu        sync.Mutex
	pins      map[string]pin
	next      int
	changed   chan struct{}
	waiting   chan struct{}
	queueWait time.Duration
	startedAt time.Time
}

func readKey(path string) (string, error) {
	info, err := os.Stat(path)
	if err != nil {
		return "", err
	}
	if !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 {
		return "", errors.New("key file must be a regular owner-only file")
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	key := strings.TrimSpace(string(data))
	if key == "" || strings.ContainsAny(key, " \r\n\t") {
		return "", errors.New("invalid key")
	}
	return key, nil
}

func newRouter(cfg config) (*router, error) {
	key, err := readKey(cfg.KeyFile)
	if err != nil {
		return nil, fmt.Errorf("router key: %w", err)
	}
	if cfg.QueueLimit < 0 || cfg.QueueLimit > 8 || cfg.QueueTimeoutMS < 0 || cfg.QueueTimeoutMS > 10000 ||
		(cfg.QueueLimit == 0) != (cfg.QueueTimeoutMS == 0) {
		return nil, errors.New("queue requires both a limit of 1–8 requests and a timeout of 1–10000 ms, or zero for both")
	}
	r := &router{
		key:       key,
		startedAt: time.Now(),
		pins:      make(map[string]pin),
		changed:   make(chan struct{}),
		waiting:   make(chan struct{}, cfg.QueueLimit),
		queueWait: time.Duration(cfg.QueueTimeoutMS) * time.Millisecond,
		transport: &http.Transport{
			DialContext:           (&net.Dialer{Timeout: 2 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
			TLSHandshakeTimeout:   3 * time.Second,
			ResponseHeaderTimeout: 3 * time.Minute,
			IdleConnTimeout:       30 * time.Second,
			MaxIdleConnsPerHost:   16,
			DisableCompression:    true,
		},
	}
	names := make(map[string]bool)
	for _, entry := range cfg.Backends {
		if !entry.Enabled {
			continue
		}
		if entry.Name == "" || names[entry.Name] || entry.Model == "" || entry.Limit < 1 || entry.Limit > 1024 {
			return nil, errors.New("invalid backend name, model or limit")
		}
		base, err := url.Parse(entry.URL)
		if err != nil || (base.Scheme != "http" && base.Scheme != "https") ||
			base.Host == "" || base.User != nil || base.RawQuery != "" || base.Fragment != "" {
			return nil, fmt.Errorf("invalid backend URL for %s", entry.Name)
		}
		key, err := readKey(entry.KeyFile)
		if err != nil {
			return nil, fmt.Errorf("key for %s: %w", entry.Name, err)
		}
		names[entry.Name] = true
		r.backends = append(r.backends, &backend{
			backendConfig: entry, base: base, key: key,
			telemetry: backendTelemetry{
				downSince: r.startedAt,
				probes:    make(map[outcome]uint64),
				chats:     make(map[outcome]uint64),
			},
		})
	}
	if len(r.backends) == 0 {
		return nil, errors.New("at least one backend must be enabled")
	}
	return r, nil
}

func (r *router) tryAcquire(session string, attempted map[*backend]bool) (*backend, int, <-chan struct{}) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b, status := r.acquire(session, attempted)
	return b, status, r.changed
}

func (r *router) waitForSlot(ctx context.Context, session string, attempted map[*backend]bool, deadline time.Time) (*backend, int) {
	b, status, changed := r.tryAcquire(session, attempted)
	if status != http.StatusTooManyRequests || !time.Now().Before(deadline) {
		return b, status
	}

	select {
	case r.waiting <- struct{}{}:
		defer func() { <-r.waiting }()
	default:
		return nil, http.StatusTooManyRequests
	}
	timer := time.NewTimer(time.Until(deadline))
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil, http.StatusTooManyRequests
		case <-timer.C:
			return nil, http.StatusTooManyRequests
		case <-changed:
			if ctx.Err() != nil || !time.Now().Before(deadline) {
				return nil, http.StatusTooManyRequests
			}
			b, status, changed = r.tryAcquire(session, attempted)
			if status != http.StatusTooManyRequests {
				return b, status
			}
		}
	}
}

// acquire and notify require r.mu. Capturing the change channel under the
// same lock as admission prevents a release from being missed by a waiter.
func (r *router) notify() {
	close(r.changed)
	r.changed = make(chan struct{})
}

func (r *router) acquire(session string, attempted map[*backend]bool) (*backend, int) {
	now := time.Now()
	if old, ok := r.pins[session]; ok && now.Sub(old.touched) < pinTTL && old.backend.healthy && !attempted[old.backend] {
		r.pins[session] = pin{old.backend, now}
		if old.backend.active >= old.backend.Limit {
			return nil, http.StatusTooManyRequests
		}
		old.backend.active++
		return old.backend, 0
	}

	var best *backend
	index := r.next
	healthy := false
	for step := range r.backends {
		i := (r.next + step) % len(r.backends)
		b := r.backends[i]
		if !b.healthy || attempted[b] {
			continue
		}
		healthy = true
		if b.active < b.Limit && (best == nil || b.active*best.Limit < best.active*b.Limit) {
			best, index = b, i
		}
	}
	if best == nil {
		if healthy {
			return nil, http.StatusTooManyRequests
		}
		return nil, http.StatusServiceUnavailable
	}
	if session != "" {
		if _, exists := r.pins[session]; !exists && len(r.pins) >= maxPins {
			return nil, http.StatusTooManyRequests
		}
		r.pins[session] = pin{best, now}
	}
	best.active++
	r.next = (index + 1) % len(r.backends)
	return best, 0
}

func (r *router) setHealth(b *backend, healthy bool) {
	if b.healthy != healthy {
		b.healthy = healthy
		now := time.Now()
		if healthy {
			b.telemetry.unavailable += now.Sub(b.telemetry.downSince)
			b.telemetry.downSince = time.Time{}
		} else {
			b.telemetry.downSince = now
		}
		log.Printf("backend %s healthy=%t", b.Name, healthy)
	}
}

func (r *router) probe(b *backend) {
	r.mu.Lock()
	generation := b.generation
	r.mu.Unlock()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, b.base.JoinPath("models").String(), nil)
	if err != nil {
		return
	}
	req.Header.Set("Authorization", "Bearer "+b.key)
	response, err := r.transport.RoundTrip(req)
	result := otherFailure
	switch {
	case err != nil:
		result = failureOutcome(err)
	case response.StatusCode == http.StatusOK:
		var models struct{ Data []struct{ ID string } }
		err = json.NewDecoder(io.LimitReader(response.Body, 1<<20)).Decode(&models)
		if err != nil {
			result = failureOutcome(err)
		} else {
			result = modelMissing
			for _, model := range models.Data {
				if model.ID == b.Model {
					result = succeeded
					break
				}
			}
		}
	}
	if response != nil {
		defer response.Body.Close()
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	b.telemetry.probes[result]++
	healthy := result == succeeded
	if healthy {
		b.telemetry.lastProbeOK = time.Now()
	}
	if b.generation == generation && b.healthy != healthy {
		r.setHealth(b, healthy)
		r.notify()
	}
}

func (r *router) maintain() {
	for _, b := range r.backends {
		go func() {
			ticker := time.NewTicker(probeEvery)
			defer ticker.Stop()
			for {
				r.probe(b)
				<-ticker.C
			}
		}()
	}
	ticker := time.NewTicker(time.Minute)
	defer ticker.Stop()
	for now := range ticker.C {
		r.mu.Lock()
		for id, old := range r.pins {
			if now.Sub(old.touched) >= pinTTL && old.backend.active == 0 {
				delete(r.pins, id)
			}
		}
		r.mu.Unlock()
	}
}

func apiError(w http.ResponseWriter, status int, message string) {
	w.Header().Set("Content-Type", "application/json")
	if status == http.StatusTooManyRequests || status == http.StatusServiceUnavailable {
		w.Header().Set("Retry-After", "1")
	}
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]any{"error": map[string]string{
		"message": message, "type": http.StatusText(status),
	}})
}

func (r *router) forward(w http.ResponseWriter, req *http.Request, b *backend, payload map[string]json.RawMessage) (failed bool) {
	start := time.Now()
	result := otherFailure
	var observed responseObservation
	defer func() {
		observed.parse()
		if result == succeeded {
			switch {
			case observed.readErr != nil:
				result = failureOutcome(observed.readErr)
			case observed.streamError || req.Context().Err() != nil:
				result = otherFailure
			}
		}
		elapsed := time.Since(start)
		r.mu.Lock()
		defer r.mu.Unlock()
		b.telemetry.recordChat(result, start, elapsed, &observed)
		b.active--
		if failed {
			b.generation++
			r.setHealth(b, false)
		}
		r.notify()
	}()
	payload["model"], _ = json.Marshal(b.Model)
	body, _ := json.Marshal(payload)
	proxy := httputil.ReverseProxy{
		Transport:     r.transport,
		FlushInterval: -1,
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.Out.Header = make(http.Header)
			pr.Out.Header.Set("Content-Type", "application/json")
			pr.Out.Header.Set("Authorization", "Bearer "+b.key)
			pr.Out.URL = b.base.JoinPath("chat", "completions")
			pr.Out.Host = pr.Out.URL.Host
			pr.Out.Body = io.NopCloser(bytes.NewReader(body))
			pr.Out.ContentLength = int64(len(body))
		},
		ModifyResponse: func(resp *http.Response) error {
			if resp.StatusCode >= 502 && resp.StatusCode <= 504 {
				result = upstreamUnavailable
				return errors.New("backend unavailable")
			}
			if resp.StatusCode >= 200 && resp.StatusCode < 300 {
				result = succeeded
			}
			if resp.StatusCode != http.StatusSwitchingProtocols {
				observed.ReadCloser = resp.Body
				observed.stream = strings.HasPrefix(resp.Header.Get("Content-Type"), "text/event-stream")
				resp.Body = &observed
			}
			return nil
		},
		ErrorHandler: func(_ http.ResponseWriter, req *http.Request, err error) {
			failed = req.Context().Err() == nil
			if result != upstreamUnavailable {
				result = failureOutcome(err)
			}
		},
		ErrorLog: log.New(io.Discard, "", 0),
	}
	w.Header().Set("X-Qwen-Backend", b.Name)
	proxy.ServeHTTP(w, req)
	return failed
}

func (r *router) ServeHTTP(w http.ResponseWriter, req *http.Request) {
	if subtle.ConstantTimeCompare([]byte(req.Header.Get("Authorization")), []byte("Bearer "+r.key)) != 1 {
		w.Header().Set("WWW-Authenticate", "Bearer")
		apiError(w, http.StatusUnauthorized, "valid bearer key required")
		return
	}
	switch {
	case req.Method == http.MethodGet && req.URL.Path == "/v1/status":
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Cache-Control", "no-store")
		_ = json.NewEncoder(w).Encode(r.statusSnapshot())
		return
	case req.Method == http.MethodGet && req.URL.Path == "/v1/models":
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"object":"list","data":[{"id":"qwen4-35b-a3b","object":"model","created":0,"owned_by":"local"}]}`)
		return
	case req.Method == http.MethodPost && req.URL.Path == "/v1/chat/completions":
	default:
		apiError(w, http.StatusNotFound, "unknown endpoint")
		return
	}
	session := req.Header.Get("X-Session-Id")
	if len(session) > 256 {
		apiError(w, http.StatusBadRequest, "session identifier is too long")
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, req.Body, 8<<20))
	if err != nil {
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			apiError(w, http.StatusRequestEntityTooLarge, "request body exceeds 8 MiB")
		} else {
			apiError(w, http.StatusBadRequest, "could not read request body")
		}
		return
	}
	var payload map[string]json.RawMessage
	var model string
	if json.Unmarshal(body, &payload) != nil || json.Unmarshal(payload["model"], &model) != nil || model != modelID {
		apiError(w, http.StatusBadRequest, "expected a JSON request for "+modelID)
		return
	}
	attempted := make(map[*backend]bool)
	queueDeadline := time.Now().Add(r.queueWait)
	for range r.backends {
		if req.Context().Err() != nil {
			return
		}
		b, status := r.waitForSlot(req.Context(), session, attempted, queueDeadline)
		if b == nil {
			if req.Context().Err() != nil {
				return
			}
			apiError(w, status, "no backend slot available")
			return
		}
		if !r.forward(w, req, b, payload) {
			return
		}
		attempted[b] = true
		w.Header().Del("X-Qwen-Backend")
	}
	apiError(w, http.StatusServiceUnavailable, "all attempted backends failed")
}

type outcome string

const (
	succeeded           outcome = "success"
	timedOut            outcome = "timeout"
	unreachable         outcome = "unreachable"
	modelMissing        outcome = "model_missing"
	upstreamUnavailable outcome = "upstream_502_504"
	otherFailure        outcome = "other_failure"
)

var probeOutcomes = []outcome{succeeded, timedOut, unreachable, modelMissing, otherFailure}
var chatOutcomes = []outcome{succeeded, timedOut, unreachable, upstreamUnavailable, otherFailure}

type backendTelemetry struct {
	probes, chats map[outcome]uint64
	lastProbeOK   time.Time
	downSince     time.Time
	unavailable   time.Duration
	firstByte     timing
	total         timing
	usageSamples  uint64
	promptTokens  uint64
	outputTokens  uint64
	totalTokens   uint64
	outputTime    time.Duration
}

type timing struct {
	count uint64
	sum   time.Duration
	max   time.Duration
}

type timingStatus struct {
	Samples uint64  `json:"samples"`
	TotalMS float64 `json:"total_ms"`
	MaxMS   float64 `json:"max_ms"`
}

func (t *timing) add(d time.Duration) {
	t.count++
	t.sum += d
	t.max = max(t.max, d)
}

func (t timing) status() timingStatus {
	return timingStatus{t.count, milliseconds(t.sum), milliseconds(t.max)}
}

func milliseconds(d time.Duration) float64 {
	return float64(d) / float64(time.Millisecond)
}

type usageStatus struct {
	Samples               uint64  `json:"samples"`
	PromptTokens          uint64  `json:"prompt_tokens"`
	OutputTokens          uint64  `json:"output_tokens"`
	TotalTokens           uint64  `json:"total_tokens"`
	DurationMS            float64 `json:"duration_ms"`
	OutputTokensPerSecond float64 `json:"output_tokens_per_second"`
}

type backendStatus struct {
	Name             string             `json:"name"`
	Up               bool               `json:"up"`
	LastProbeSuccess *time.Time         `json:"last_successful_probe"`
	DownSince        *time.Time         `json:"down_since"`
	UnavailableMS    float64            `json:"unavailable_ms"`
	Probes           map[outcome]uint64 `json:"probes"`
	Chats            map[outcome]uint64 `json:"chat_attempts"`
	FirstByte        timingStatus       `json:"first_response_byte"`
	Total            timingStatus       `json:"total_duration"`
	Usage            usageStatus        `json:"usage"`
}

func outcomeSnapshot(counts map[outcome]uint64, outcomes []outcome) map[outcome]uint64 {
	snapshot := make(map[outcome]uint64, len(outcomes))
	for _, result := range outcomes {
		snapshot[result] = counts[result]
	}
	return snapshot
}

func (r *router) statusSnapshot() any {
	r.mu.Lock()
	defer r.mu.Unlock()
	now := time.Now()
	status := struct {
		StartedAt  time.Time       `json:"started_at"`
		ObservedAt time.Time       `json:"observed_at"`
		Backends   []backendStatus `json:"backends"`
	}{StartedAt: r.startedAt, ObservedAt: now, Backends: make([]backendStatus, 0, len(r.backends))}
	for _, b := range r.backends {
		t := b.telemetry
		s := backendStatus{
			Name: b.Name, Up: b.healthy, UnavailableMS: milliseconds(t.unavailable),
			Probes: outcomeSnapshot(t.probes, probeOutcomes), Chats: outcomeSnapshot(t.chats, chatOutcomes),
			FirstByte: t.firstByte.status(), Total: t.total.status(),
			Usage: usageStatus{
				Samples: t.usageSamples, PromptTokens: t.promptTokens,
				OutputTokens: t.outputTokens, TotalTokens: t.totalTokens,
				DurationMS: milliseconds(t.outputTime),
			},
		}
		if !t.lastProbeOK.IsZero() {
			s.LastProbeSuccess = &t.lastProbeOK
		}
		if !t.downSince.IsZero() {
			s.DownSince = &t.downSince
			s.UnavailableMS += milliseconds(now.Sub(t.downSince))
		}
		if t.outputTime > 0 {
			s.Usage.OutputTokensPerSecond = float64(t.outputTokens) / t.outputTime.Seconds()
		}
		status.Backends = append(status.Backends, s)
	}
	return status
}

func failureOutcome(err error) outcome {
	var networkError net.Error
	if errors.Is(err, context.DeadlineExceeded) || errors.As(err, &networkError) && networkError.Timeout() {
		return timedOut
	}
	var connectionError *net.OpError
	var dnsError *net.DNSError
	if errors.As(err, &connectionError) || errors.As(err, &dnsError) {
		return unreachable
	}
	return otherFailure
}

type tokenUsage struct {
	Prompt     uint64  `json:"prompt_tokens"`
	Completion *uint64 `json:"completion_tokens"`
	Total      uint64  `json:"total_tokens"`
}

type responseObservation struct {
	io.ReadCloser
	stream      bool
	first       time.Time
	readErr     error
	streamError bool
	usage       *tokenUsage
	buffer      []byte
	skip        bool
}

func (o *responseObservation) Read(p []byte) (int, error) {
	n, err := o.ReadCloser.Read(p)
	if n > 0 {
		if o.first.IsZero() {
			o.first = time.Now()
		}
		o.observe(p[:n])
	}
	if err != nil && err != io.EOF {
		o.readErr = err
	}
	return n, err
}

func (o *responseObservation) observe(chunk []byte) {
	if !o.stream {
		o.append(chunk, 1<<20)
		return
	}
	for len(chunk) > 0 {
		line, rest, end := bytes.Cut(chunk, []byte{'\n'})
		o.append(line, 256<<10)
		if end {
			o.parse()
			o.buffer = o.buffer[:0]
			o.skip = false
		}
		chunk = rest
	}
}

func (o *responseObservation) append(data []byte, limit int) {
	if o.skip {
		return
	}
	if len(o.buffer)+len(data) > limit {
		o.skip = true
		o.buffer = nil
		return
	}
	o.buffer = append(o.buffer, data...)
}

func (o *responseObservation) parse() {
	if o.skip || len(o.buffer) == 0 {
		return
	}
	data := o.buffer
	if o.stream {
		var ok bool
		data, ok = bytes.CutPrefix(data, []byte("data:"))
		if !ok {
			return
		}
	}
	var event struct {
		Usage *tokenUsage     `json:"usage"`
		Error json.RawMessage `json:"error"`
	}
	if json.Unmarshal(data, &event) != nil {
		return
	}
	if len(event.Error) > 0 && !bytes.Equal(event.Error, []byte("null")) {
		o.streamError = true
	}
	if event.Usage != nil && event.Usage.Completion != nil {
		o.usage = event.Usage
	}
}

func (t *backendTelemetry) recordChat(result outcome, start time.Time, elapsed time.Duration, body *responseObservation) {
	t.chats[result]++
	t.total.add(elapsed)
	if !body.first.IsZero() {
		t.firstByte.add(body.first.Sub(start))
	}
	if result == succeeded && body.usage != nil {
		t.usageSamples++
		t.promptTokens += body.usage.Prompt
		t.outputTokens += *body.usage.Completion
		t.totalTokens += body.usage.Total
		t.outputTime += elapsed
	}
}

func main() {
	if len(os.Args) != 2 {
		log.Fatal("usage: router CONFIG.json")
	}
	data, err := os.ReadFile(os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	var cfg config
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&cfg); err != nil {
		log.Fatal(err)
	}
	host, port, err := net.SplitHostPort(cfg.Listen)
	ip := net.ParseIP(host)
	if err != nil || port == "" || ip == nil || (!ip.IsLoopback() && !tailnetIPv4.Contains(ip)) {
		log.Fatal("listen must use an explicit loopback or Tailscale IPv4 address and port")
	}
	r, err := newRouter(cfg)
	if err != nil {
		log.Fatal(err)
	}
	go r.maintain()
	server := &http.Server{
		Addr: cfg.Listen, Handler: r, ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout: 30 * time.Second, IdleTimeout: 90 * time.Second, MaxHeaderBytes: 16 << 10,
	}
	log.Fatal(server.ListenAndServe())
}

var _, tailnetIPv4, _ = net.ParseCIDR("100.64.0.0/10")
