package main

import (
	"bytes"
	"context"
	"crypto/sha256"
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
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	modelID      = "qwen4-35b-a3b"
	pinTTL       = 24 * time.Hour
	maxPins      = 65536
	probeEvery   = 5 * time.Second
	maxBodyBytes = 1 << 20
	// Active forwarding handlers and queued slot waiters draw from separate
	// budgets so a full queue cannot starve in-flight backend work. Together
	// they stay within the pids-limit 64 and 256m memory envelope.
	maxBufferedRequests     = 24
	maxQueuedRequests       = 64
	maxQueueLimit           = 64
	maxQueueTimeoutMS       = 300000
	probeFailureThreshold   = 2
	gatewayFailureThreshold = 3
	gatewayFailureWindow    = 30 * time.Second
)

type backendConfig struct {
	Name, URL, Model, KeyFile, Route string
	Limit                            int
	Enabled                          bool
}

type modelConfig struct {
	QueueLimit, QueueTimeoutMS int
	RequestTimeoutSeconds      int
	HeaderTimeoutSeconds       int
	FirstOutputTimeoutSeconds  int
	MaxOutputTokens            int
	ContextWindow              int
}

type config struct {
	Listen, KeyFile, PreviousKeyFile string
	QueueLimit, QueueTimeoutMS       int
	Models                           map[string]modelConfig
	Backends                         []backendConfig
}

type backend struct {
	backendConfig
	base       *url.URL
	key        string
	healthy    bool
	generation uint64
	active     int
	// confirming marks a slot reserved by an in-flight gateway confirmation
	// probe; chats must stay off the backend for the whole window even when
	// the configured limit leaves other slots free.
	confirming          bool
	probeFailures       int
	gatewayFailures     int
	lastGatewayFailure  time.Time
	firstFailureSession [32]byte
	diverseFailures     bool
	cooldownUntil       time.Time
	telemetry           backendTelemetry
}

type pin struct {
	backend *backend
	touched time.Time
}

type rejectionReason string

const (
	reasonAdmissionFull rejectionReason = "admission_full"
	reasonQueueTimeout  rejectionReason = "queue_timeout"
	reasonQueueFull     rejectionReason = "queue_full"
	reasonPinBusy       rejectionReason = "pin_busy"
	reasonNoBackend     rejectionReason = "no_backend"
)

var rejectionReasons = []rejectionReason{
	reasonAdmissionFull, reasonQueueTimeout, reasonQueueFull, reasonPinBusy, reasonNoBackend,
}

type modelRoute struct {
	backends           []*backend
	pins               map[string]pin
	next               int
	changed            chan struct{}
	waiting            chan struct{}
	queueWait          time.Duration
	requestTimeout     time.Duration
	firstOutputTimeout time.Duration
	headerTimeout      time.Duration
	transport          *http.Transport
	maxOutputTokens    int
	contextWindow      int
}

type router struct {
	keys            []string
	buffering       chan struct{}
	queued          chan struct{}
	upstreamIdle    time.Duration
	clientWriteIdle time.Duration
	backends        []*backend
	models          map[string]*modelRoute
	transport       *http.Transport
	mu              sync.Mutex
	queueWait       timing
	rejections      map[rejectionReason]uint64
	startedAt       time.Time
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

func newModelRoute(cfg modelConfig) (*modelRoute, error) {
	if cfg.QueueLimit < 0 || cfg.QueueLimit > maxQueueLimit || cfg.QueueTimeoutMS < 0 || cfg.QueueTimeoutMS > maxQueueTimeoutMS ||
		(cfg.QueueLimit == 0) != (cfg.QueueTimeoutMS == 0) {
		return nil, fmt.Errorf("queue requires both a limit of 1–%d requests and a timeout of 1–%d ms, or zero for both", maxQueueLimit, maxQueueTimeoutMS)
	}
	if cfg.HeaderTimeoutSeconds < 0 || cfg.HeaderTimeoutSeconds > 3600 ||
		cfg.FirstOutputTimeoutSeconds < 0 || cfg.FirstOutputTimeoutSeconds > 3600 ||
		cfg.RequestTimeoutSeconds < 0 || cfg.RequestTimeoutSeconds > 3600 || cfg.MaxOutputTokens < 0 ||
		cfg.ContextWindow < 0 || (cfg.ContextWindow > 0 && cfg.MaxOutputTokens >= cfg.ContextWindow) {
		return nil, errors.New("invalid request timeout or token limits")
	}
	headerTimeout := 360 * time.Second
	if cfg.HeaderTimeoutSeconds > 0 {
		headerTimeout = time.Duration(cfg.HeaderTimeoutSeconds) * time.Second
	}
	firstOutputTimeout := 360 * time.Second
	if cfg.FirstOutputTimeoutSeconds > 0 {
		firstOutputTimeout = time.Duration(cfg.FirstOutputTimeoutSeconds) * time.Second
	}
	return &modelRoute{
		headerTimeout: headerTimeout, firstOutputTimeout: firstOutputTimeout,
		pins: make(map[string]pin), changed: make(chan struct{}),
		waiting: make(chan struct{}, cfg.QueueLimit), queueWait: time.Duration(cfg.QueueTimeoutMS) * time.Millisecond,
		requestTimeout: time.Duration(cfg.RequestTimeoutSeconds) * time.Second, maxOutputTokens: cfg.MaxOutputTokens,
		contextWindow: cfg.ContextWindow,
	}, nil
}

func newRouter(cfg config) (*router, error) {
	key, err := readKey(cfg.KeyFile)
	if err != nil {
		return nil, fmt.Errorf("router key: %w", err)
	}
	keys := []string{key}
	if cfg.PreviousKeyFile != "" {
		old, err := readKey(cfg.PreviousKeyFile)
		if err != nil {
			return nil, fmt.Errorf("previous router key: %w", err)
		}
		if old == key {
			return nil, errors.New("router rotation keys must differ")
		}
		keys = append(keys, old)
	}
	r := &router{
		keys:            keys,
		buffering:       make(chan struct{}, maxBufferedRequests),
		queued:          make(chan struct{}, maxQueuedRequests),
		upstreamIdle:    90 * time.Second,
		clientWriteIdle: 20 * time.Second,
		startedAt:       time.Now(),
		models:          make(map[string]*modelRoute),
		rejections:      make(map[rejectionReason]uint64),
		transport: &http.Transport{
			DialContext:           (&net.Dialer{Timeout: 2 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
			TLSHandshakeTimeout:   3 * time.Second,
			ResponseHeaderTimeout: 6 * time.Minute,
			IdleConnTimeout:       10 * time.Second,
			MaxIdleConnsPerHost:   16,
			DisableCompression:    true,
		},
	}
	if _, explicit := cfg.Models[modelID]; !explicit {
		route, err := newModelRoute(modelConfig{QueueLimit: cfg.QueueLimit, QueueTimeoutMS: cfg.QueueTimeoutMS})
		if err != nil {
			return nil, err
		}
		r.models[modelID] = route
	}
	for model, policy := range cfg.Models {
		if model == modelID && (cfg.QueueLimit != 0 || cfg.QueueTimeoutMS != 0) {
			return nil, errors.New("configure the Qwen4 queue in either models or the top-level settings")
		}
		if model == "" || len(model) > 256 || strings.TrimSpace(model) != model {
			return nil, errors.New("invalid model handle")
		}
		route, err := newModelRoute(policy)
		if err != nil {
			return nil, fmt.Errorf("model %s: %w", model, err)
		}
		r.models[model] = route
	}
	for _, route := range r.models {
		route.transport = r.transport.Clone()
		route.transport.ResponseHeaderTimeout = route.headerTimeout
	}
	names := make(map[string]bool)
	endpoints := make(map[string]string)
	for _, entry := range cfg.Backends {
		if entry.Route == "" || entry.Model == "" {
			return nil, errors.New("each backend requires explicit route and upstream model handles")
		}
		route := r.models[entry.Route]
		if route == nil {
			return nil, fmt.Errorf("backend %s references an unknown model handle", entry.Name)
		}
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
		endpoint := base.JoinPath("chat", "completions").String()
		if previous := endpoints[endpoint]; previous != "" && previous != entry.Route {
			return nil, fmt.Errorf("backend %s shares an endpoint across model routes", entry.Name)
		}
		key, err := readKey(entry.KeyFile)
		if err != nil {
			return nil, fmt.Errorf("key for %s: %w", entry.Name, err)
		}
		names[entry.Name] = true
		endpoints[endpoint] = entry.Route
		b := &backend{
			backendConfig: entry, base: base, key: key,
			telemetry: backendTelemetry{
				downSince: r.startedAt,
				probes:    make(map[outcome]uint64),
				chats:     make(map[outcome]uint64),
			},
		}
		r.backends = append(r.backends, b)
		route.backends = append(route.backends, b)
	}
	if len(r.backends) == 0 {
		return nil, errors.New("at least one backend must be enabled")
	}
	return r, nil
}

func (r *router) tryAcquire(route *modelRoute, session string, attempted map[*backend]bool) (*backend, int, <-chan struct{}, rejectionReason) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b, status, reason := route.acquire(session, attempted)
	return b, status, route.changed, reason
}

// admission tracks which budget token a chat request holds while it moves
// between forwarding and queue waiting. A live request holds exactly one of
// the two tokens, and it must hold a forwarding token at the moment forward
// runs, so a promoted waiter can never bypass the forwarding cap.
type admission struct {
	buffering, queued chan struct{}

	forwarding bool
	inQueue    bool
}

// release drops whichever token the request still holds when it settles.
func (a *admission) release() {
	if a.forwarding {
		<-a.buffering
		a.forwarding = false
	}
	if a.inQueue {
		<-a.queued
		a.inQueue = false
	}
}

// enterQueue parks the request on the queue budget. A request that already
// holds a queue token keeps it. Otherwise the queue token is claimed before
// the forwarding token is returned, so a parked request never holds neither
// global token. A full queue budget leaves any forwarding token in place and
// reports failure; callers treat that as 429 rather than parking tokenless.
func (a *admission) enterQueue() bool {
	if !a.inQueue {
		select {
		case a.queued <- struct{}{}:
			a.inQueue = true
		default:
			return false
		}
	}
	if a.forwarding {
		<-a.buffering
		a.forwarding = false
	}
	return true
}

// promote swaps back onto the forwarding token before forwarding. It waits
// for budget instead of rejecting a parked waiter outright, because bouncing
// it would waste its queue turn; ctx and the queue deadline bound the wait.
// A canceled or expired request must never win promotion: the budget is
// re-checked right after the token is claimed and drained again if the
// request died in the meantime.
func (a *admission) promote(ctx context.Context, deadline time.Time, expired <-chan time.Time) bool {
	if a.forwarding {
		return true
	}
	if ctx.Err() != nil || !time.Now().Before(deadline) {
		return false
	}
	select {
	case a.buffering <- struct{}{}:
		if ctx.Err() != nil || !time.Now().Before(deadline) {
			// Canceled or expired while claiming the token: drain the buffering
			// channel so a dead request can never take over forwarding.
			<-a.buffering
			return false
		}
		// The swap happens only once the forwarding token is held. A caller
		// that then loses the slot and parks again must enterQueue, which
		// claims a queue token before giving this one back.
		a.forwarding = true
		if a.inQueue {
			<-a.queued
			a.inQueue = false
		}
		return true
	case <-ctx.Done():
		return false
	case <-expired:
		return false
	}
}

// waitForSlot acquires a backend slot, parking the request in the queue
// budget while every slot is busy. Arrivals without a forwarding token enroll
// and reclaim that token before touching any backend, so a queue-budget waiter
// never waits in promote outside route.enroll() nor pins a slot without one.
// Every acquisition retry follows the same order: promote onto the forwarding
// budget first, reserve the slot second, and enterQueue if the slot race was
// lost. enterQueue keeps or re-claims the queue token before the forwarding
// token is returned, so a parked request holds exactly one queue token and
// never drops out of both budgets. A full queue budget or a reached
// QueueLimit returns 429 instead of parking. Whatever path delivers a slot,
// the request holds a valid forwarding token by the time it returns, so
// forward never runs without one.
func (r *router) waitForSlot(ctx context.Context, route *modelRoute, session string, attempted map[*backend]bool, deadline time.Time, admit *admission) (*backend, int, rejectionReason) {
	start := time.Now()
	waited := false
	defer func() {
		if waited {
			r.recordQueueWait(time.Since(start))
		}
	}()
	timer := time.NewTimer(time.Until(deadline))
	defer timer.Stop()
	denial := rejectionReason("")
	timeoutReason := func() rejectionReason {
		if denial == reasonPinBusy {
			return reasonPinBusy
		}
		return reasonQueueTimeout
	}
	noteDenial := func(reason rejectionReason) {
		if reason == reasonPinBusy {
			denial = reasonPinBusy
		} else {
			denial = ""
		}
	}
	// park waits for a slot change, promotes, then reserves. Losing the race
	// demotes back onto the queue budget before the next wait, so the request
	// is never parked on a forwarding token or on no token at all.
	park := func(changed <-chan struct{}) (*backend, int, rejectionReason) {
		for {
			select {
			case <-ctx.Done():
				return nil, http.StatusTooManyRequests, timeoutReason()
			case <-timer.C:
				return nil, http.StatusTooManyRequests, timeoutReason()
			case <-changed:
				if ctx.Err() != nil || !time.Now().Before(deadline) {
					return nil, http.StatusTooManyRequests, timeoutReason()
				}
				// Claim the forwarding budget before reserving any backend
				// slot. A parked waiter must never hold a reservation while
				// it lacks a forwarding token.
				if !admit.promote(ctx, deadline, timer.C) {
					return nil, http.StatusTooManyRequests, timeoutReason()
				}
				b, status, next, reason := r.tryAcquire(route, session, attempted)
				if status != http.StatusTooManyRequests {
					return b, status, reason
				}
				noteDenial(reason)
				if !admit.enterQueue() {
					return nil, http.StatusTooManyRequests, reasonQueueFull
				}
				changed = next
			}
		}
	}
	if !admit.forwarding {
		// Queue-budget waiter: enroll first and claim the forwarding budget
		// before acquiring a backend slot. A miss demotes before parking, so
		// the waiter does not keep the forwarding token while it waits.
		if ctx.Err() != nil || !time.Now().Before(deadline) {
			return nil, http.StatusTooManyRequests, timeoutReason()
		}
		if !route.enroll() {
			return nil, http.StatusTooManyRequests, reasonQueueFull
		}
		waited = true
		defer route.unenroll()
		if !admit.promote(ctx, deadline, timer.C) {
			return nil, http.StatusTooManyRequests, timeoutReason()
		}
		b, status, changed, reason := r.tryAcquire(route, session, attempted)
		if status != http.StatusTooManyRequests {
			return b, status, reason
		}
		noteDenial(reason)
		if !admit.enterQueue() {
			return nil, http.StatusTooManyRequests, reasonQueueFull
		}
		return park(changed)
	}
	b, status, changed, reason := r.tryAcquire(route, session, attempted)
	if status != http.StatusTooManyRequests {
		return b, status, reason
	}
	noteDenial(reason)
	// Direct arrival: the slot is busy. Leave the forwarding budget before
	// parking. 429 when the queue budget is full or QueueLimit is reached.
	if !time.Now().Before(deadline) {
		return nil, http.StatusTooManyRequests, timeoutReason()
	}
	if !admit.enterQueue() {
		return nil, http.StatusTooManyRequests, reasonQueueFull
	}
	if !route.enroll() {
		return nil, http.StatusTooManyRequests, reasonQueueFull
	}
	waited = true
	defer route.unenroll()
	return park(changed)
}

// The per-route waiting channel keeps each model queue at its configured
// limit; enrolment adds the global waiter budget on top.
func (route *modelRoute) enroll() bool {
	select {
	case route.waiting <- struct{}{}:
		return true
	default:
		return false
	}
}

func (route *modelRoute) unenroll() { <-route.waiting }

// acquire and notify require r.mu. Capturing the change channel under the
// same lock as admission prevents a release from being missed by a waiter.
func (route *modelRoute) notify() {
	close(route.changed)
	route.changed = make(chan struct{})
}

func (route *modelRoute) acquire(session string, attempted map[*backend]bool) (*backend, int, rejectionReason) {
	now := time.Now()
	old, pinned := route.pins[session]
	keepPin := pinned && now.Sub(old.touched) < pinTTL && old.backend.healthy
	if keepPin {
		route.pins[session] = pin{old.backend, now}
		if !attempted[old.backend] {
			if old.backend.confirming || old.backend.active >= old.backend.Limit {
				return nil, http.StatusTooManyRequests, reasonPinBusy
			}
			old.backend.active++
			return old.backend, 0, ""
		}
	}

	var best *backend
	index := route.next
	healthy := false
	for step := range route.backends {
		i := (route.next + step) % len(route.backends)
		b := route.backends[i]
		if !b.healthy || attempted[b] {
			continue
		}
		healthy = true
		if b.active < b.Limit && !b.confirming && (best == nil || b.active*best.Limit < best.active*b.Limit) {
			best, index = b, i
		}
	}
	if best == nil {
		if healthy {
			return nil, http.StatusTooManyRequests, ""
		}
		return nil, http.StatusServiceUnavailable, reasonNoBackend
	}
	if session != "" && !keepPin {
		if !pinned && len(route.pins) >= maxPins {
			return nil, http.StatusTooManyRequests, ""
		}
		route.pins[session] = pin{best, now}
	}
	best.active++
	route.next = (index + 1) % len(route.backends)
	return best, 0, ""
}

func (r *router) recordQueueWait(elapsed time.Duration) {
	r.mu.Lock()
	r.queueWait.add(elapsed)
	r.mu.Unlock()
}

func (r *router) recordRejection(reason rejectionReason, status int, model string) {
	r.mu.Lock()
	if r.rejections == nil {
		r.rejections = make(map[rejectionReason]uint64)
	}
	r.rejections[reason]++
	r.mu.Unlock()
	if model == "" {
		model = "-"
	}
	log.Printf("chat rejected status=%d reason=%s model=%s", status, reason, model)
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
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, b.base.JoinPath("models").String(), nil)
	if err != nil {
		return
	}
	r.mu.Lock()
	generation := b.generation
	cooldown := b.cooldownUntil
	lastFailure := b.lastGatewayFailure
	reserve := cooldown.IsZero() && b.gatewayFailures >= gatewayFailureThreshold &&
		b.active == 0 && time.Since(lastFailure) <= gatewayFailureWindow
	if reserve {
		// Reserve the idle slot up front so concurrent chats cannot race the
		// confirmation already in flight; the reservation is released under
		// the same lock that applies the verdict.
		b.active++
		b.confirming = true
	}
	r.mu.Unlock()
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
		response.Body.Close()
	}
	recoverGateway := !cooldown.IsZero() && !time.Now().Before(cooldown)
	confirmGateway := reserve && result == succeeded
	var gatewayFailed bool
	if result == succeeded && (recoverGateway || confirmGateway) {
		result, gatewayFailed = r.probeGatewayEngine(b)
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if reserve {
		b.active--
		b.confirming = false
		// The confirmation window just closed; wake parked waiters so they can
		// retry even though the verdict left backend health unchanged.
		r.models[b.Route].notify()
	}
	b.telemetry.probes[result]++
	healthy := result == succeeded
	if healthy {
		b.telemetry.lastProbeOK = time.Now()
	}
	if b.generation != generation {
		return
	}
	if confirmGateway {
		// Discard evidence superseded by concurrent chat results. A probe
		// timeout can mean the engine is busy, so require an explicit 5xx.
		if b.gatewayFailures < gatewayFailureThreshold || b.lastGatewayFailure != lastFailure {
			return
		}
		b.gatewayFailures = 0
		b.diverseFailures = false
		b.probeFailures = 0
		if gatewayFailed {
			b.cooldownUntil = time.Now().Add(gatewayFailureWindow)
			b.generation++
			r.setHealth(b, false)
			r.models[b.Route].notify()
		}
		return
	}
	if healthy {
		b.probeFailures = 0
		if recoverGateway {
			b.cooldownUntil = time.Time{}
			b.gatewayFailures = 0
			b.diverseFailures = false
		}
	} else {
		if recoverGateway {
			b.cooldownUntil = time.Now().Add(gatewayFailureWindow)
		}
		b.probeFailures++
		if b.probeFailures < probeFailureThreshold {
			return
		}
	}
	healthy = healthy && !time.Now().Before(b.cooldownUntil)
	if b.healthy != healthy {
		r.setHealth(b, healthy)
		r.models[b.Route].notify()
	}
}

// A catalogue can stay healthy when the gateway's engine is down. Check
// the actual inference path to confirm failure or recovery.
func (r *router) probeGatewayEngine(b *backend) (outcome, bool) {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	body, _ := json.Marshal(map[string]any{
		"model": b.Model, "messages": []map[string]string{{"role": "user", "content": "Say OK."}},
		"max_tokens": 1, "chat_template_kwargs": map[string]bool{"enable_thinking": false},
	})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, b.base.JoinPath("chat", "completions").String(), bytes.NewReader(body))
	if err != nil {
		return otherFailure, false
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+b.key)
	resp, err := r.transport.RoundTrip(req)
	if err != nil {
		return failureOutcome(err), false
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return otherFailure, isGatewayFailure(resp.StatusCode)
	}
	var completion struct {
		Choices []json.RawMessage
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 64<<10)).Decode(&completion); err != nil {
		return failureOutcome(err), false
	}
	if len(completion.Choices) == 0 {
		return otherFailure, false
	}
	return succeeded, false
}

func isGatewayFailure(status int) bool {
	return status == http.StatusInternalServerError || status >= 502 && status <= 504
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
		for _, route := range r.models {
			for id, old := range route.pins {
				if now.Sub(old.touched) >= pinTTL && old.backend.active == 0 {
					delete(route.pins, id)
				}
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

func (r *router) forward(w http.ResponseWriter, req *http.Request, b *backend, payload map[string]json.RawMessage) (retry bool) {
	start := time.Now()
	route := r.models[b.Route]
	clientContext := req.Context()
	ctx := clientContext
	if timeout := route.requestTimeout; timeout != 0 {
		var cancelTimeout context.CancelFunc
		ctx, cancelTimeout = context.WithTimeout(ctx, timeout)
		defer cancelTimeout()
	}
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	req = req.WithContext(ctx)
	result := otherFailure
	var connectionFailed, gatewayFailed bool
	firstOutput := time.AfterFunc(time.Until(start.Add(route.firstOutputTimeout)), func() {
		cancel(context.DeadlineExceeded)
	})
	defer firstOutput.Stop()
	observed := responseObservation{
		readTimeout: r.upstreamIdle, firstOutputTimer: firstOutput, cancel: cancel,
	}
	deadlines := &writeDeadline{ResponseWriter: w, timeout: r.clientWriteIdle}
	defer func() {
		observed.parse()
		if result == succeeded {
			switch {
			case context.Cause(ctx) != nil:
				result = failureOutcome(context.Cause(ctx))
			case observed.readErr != nil:
				result = failureOutcome(observed.readErr)
			case observed.streamError || deadlines.failed.Load():
				result = otherFailure
			}
		} else if result == otherFailure && !gatewayFailed &&
			(deadlines.failed.Load() || errors.Is(observed.readErr, context.Canceled)) {
			// The downstream client walked away while a non-2xx body was being
			// copied. ReverseProxy aborts that copy without consulting
			// ErrorHandler, so reclassify here: the disconnect belongs to the
			// client bucket, not to the backend's failure record.
			result = clientCanceled
		}
		elapsed := time.Since(start)
		r.mu.Lock()
		defer r.mu.Unlock()
		b.telemetry.recordChat(result, start, elapsed, &observed)
		b.active--
		if result == succeeded {
			b.gatewayFailures = 0
			b.diverseFailures = false
		}
		if gatewayFailed {
			now := time.Now()
			session := sha256.Sum256([]byte(req.Header.Get("X-Session-Id")))
			if b.gatewayFailures == 0 || now.Sub(b.lastGatewayFailure) > gatewayFailureWindow {
				b.gatewayFailures = 0
				b.firstFailureSession = session
				b.diverseFailures = false
			}
			b.diverseFailures = b.diverseFailures || b.firstFailureSession != session
			b.gatewayFailures++
			b.lastGatewayFailure = now
			if b.gatewayFailures >= gatewayFailureThreshold && b.diverseFailures {
				b.cooldownUntil = now.Add(gatewayFailureWindow)
				b.generation++
				r.setHealth(b, false)
			}
		}
		if connectionFailed {
			b.generation++
			r.setHealth(b, false)
		}
		r.models[b.Route].notify()
	}()
	payload["model"], _ = json.Marshal(b.Model)
	body, _ := json.Marshal(payload)
	proxy := httputil.ReverseProxy{
		Transport:     route.transport,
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
			gatewayFailed = isGatewayFailure(resp.StatusCode)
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
		ErrorHandler: func(_ http.ResponseWriter, _ *http.Request, err error) {
			if result != upstreamUnavailable {
				result = failureOutcome(err)
				if context.Cause(ctx) == context.DeadlineExceeded {
					result = timedOut
				}
			}
			if clientContext.Err() != nil {
				// The downstream client left; unless the backend itself already
				// failed, charge the disconnect to its own bucket instead of
				// other_failure so it cannot trip failure or health thresholds.
				if !gatewayFailed && (result == otherFailure || result == unreachable) {
					result = clientCanceled
				}
				return
			}
			var op *net.OpError
			connectionFailed = errors.As(err, &op) && op.Op == "dial"
			retry = connectionFailed || result == upstreamUnavailable
			if !retry && result == timedOut {
				apiError(w, http.StatusGatewayTimeout, "backend timed out before sending headers")
			} else if !retry {
				apiError(w, http.StatusBadGateway, "backend could not send a response")
			}
		},
		ErrorLog: log.New(io.Discard, "", 0),
	}
	w.Header().Set("X-Qwen-Backend", b.Name)
	proxy.ServeHTTP(deadlines, req)
	return retry
}

func (r *router) ServeHTTP(w http.ResponseWriter, req *http.Request) {
	valid := 0
	for _, key := range r.keys {
		valid |= subtle.ConstantTimeCompare([]byte(req.Header.Get("Authorization")), []byte("Bearer "+key))
	}
	if valid != 1 {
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
		models := make([]string, 0, len(r.models))
		for model := range r.models {
			models = append(models, model)
		}
		slices.Sort(models)
		data := make([]map[string]any, 0, len(models))
		for _, model := range models {
			item := map[string]any{"id": model, "object": "model", "created": 0, "owned_by": "local"}
			if route := r.models[model]; route.contextWindow > 0 {
				item["context_window"] = route.contextWindow
				item["max_output_tokens"] = route.maxOutputTokens
			}
			data = append(data, item)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"object": "list", "data": data})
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
	// Admission prefers the forwarding budget. When it is exhausted the
	// request joins the queue budget instead of being rejected outright, so a
	// burst waits its turn whenever queue capacity remains; promotions later
	// swap back onto a forwarding token before any request forwards.
	admit := &admission{buffering: r.buffering, queued: r.queued}
	select {
	case r.buffering <- struct{}{}:
		admit.forwarding = true
	default:
		select {
		case r.queued <- struct{}{}:
			admit.inQueue = true
		default:
			apiError(w, http.StatusTooManyRequests, "router request buffering is full")
			r.recordRejection(reasonAdmissionFull, http.StatusTooManyRequests, "")
			return
		}
	}
	defer admit.release()
	body, err := io.ReadAll(http.MaxBytesReader(w, req.Body, maxBodyBytes))
	if err != nil {
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			apiError(w, http.StatusRequestEntityTooLarge, "request body exceeds 1 MiB")
		} else {
			apiError(w, http.StatusBadRequest, "could not read request body")
		}
		return
	}
	var payload map[string]json.RawMessage
	var model string
	if json.Unmarshal(body, &payload) != nil || json.Unmarshal(payload["model"], &model) != nil || model == "" {
		apiError(w, http.StatusBadRequest, "expected a JSON request with a model handle")
		return
	}
	route := r.models[model]
	if route == nil {
		apiError(w, http.StatusNotFound, "unknown model "+model+"; see GET /v1/models")
		return
	}
	if route.maxOutputTokens != 0 && !checkOutputLimit(payload, route.maxOutputTokens) {
		apiError(w, http.StatusBadRequest, fmt.Sprintf("output token limit for %s is %d", model, route.maxOutputTokens))
		return
	}
	for field := range payload {
		if !allowedChatFields[field] {
			delete(payload, field)
		}
	}
	attempted := make(map[*backend]bool)
	for range min(len(route.backends), 2) {
		if req.Context().Err() != nil {
			return
		}
		queueDeadline := time.Now().Add(route.queueWait)
		b, status, reason := r.waitForSlot(req.Context(), route, session, attempted, queueDeadline, admit)
		if b == nil {
			if req.Context().Err() != nil {
				return
			}
			if reason == "" {
				if status == http.StatusServiceUnavailable {
					reason = reasonNoBackend
				} else {
					reason = reasonQueueTimeout
				}
			}
			apiError(w, status, "no backend slot available")
			r.recordRejection(reason, status, model)
			return
		}
		if !r.forward(w, req, b, payload) {
			return
		}
		attempted[b] = true
		w.Header().Del("X-Qwen-Backend")
	}
	apiError(w, http.StatusServiceUnavailable, "no backend available for "+model)
	r.recordRejection(reasonNoBackend, http.StatusServiceUnavailable, model)
}

func checkOutputLimit(payload map[string]json.RawMessage, limit int) bool {
	output := limit
	for _, field := range []string{"max_tokens", "max_completion_tokens"} {
		raw, ok := payload[field]
		if !ok || bytes.Equal(raw, []byte("null")) {
			continue
		}
		var tokens int
		if json.Unmarshal(raw, &tokens) != nil || tokens < 1 || tokens > limit {
			return false
		}
		output = min(output, tokens)
	}
	payload["max_tokens"], _ = json.Marshal(output)
	delete(payload, "max_completion_tokens")
	return true
}

// These fields control OpenAI-style generation, tools, and reasoning. Gateway
// routing and credential overrides are never accepted from a client request.
var allowedChatFields = map[string]bool{
	"model": true, "messages": true, "tools": true, "tool_choice": true,
	"parallel_tool_calls": true, "functions": true, "function_call": true,
	"stream": true, "stream_options": true, "max_tokens": true, "max_completion_tokens": true,
	"temperature": true, "top_p": true, "top_k": true, "min_p": true, "seed": true,
	"stop": true, "n": true, "frequency_penalty": true, "presence_penalty": true,
	"repetition_penalty": true, "response_format": true, "logit_bias": true,
	"logprobs": true, "top_logprobs": true, "reasoning_effort": true,
	"chat_template_kwargs": true, "enable_thinking": true, "thinking_budget_tokens": true,
	"thinking_budget": true, "thinking_token_budget": true, "prompt_cache_key": true,
}

type writeDeadline struct {
	http.ResponseWriter
	timeout time.Duration
	failed  atomic.Bool
}

func (w *writeDeadline) Unwrap() http.ResponseWriter { return w.ResponseWriter }

func (w *writeDeadline) deadline() func() {
	controller := http.NewResponseController(w.ResponseWriter)
	_ = controller.SetWriteDeadline(time.Now().Add(w.timeout))
	return func() { _ = controller.SetWriteDeadline(time.Time{}) }
}

func (w *writeDeadline) WriteHeader(status int) {
	defer w.deadline()()
	w.ResponseWriter.WriteHeader(status)
}

func (w *writeDeadline) Write(data []byte) (int, error) {
	defer w.deadline()()
	n, err := w.ResponseWriter.Write(data)
	if err != nil {
		w.failed.Store(true)
	}
	return n, err
}

func (w *writeDeadline) FlushError() error {
	defer w.deadline()()
	err := http.NewResponseController(w.ResponseWriter).Flush()
	if err != nil {
		w.failed.Store(true)
	}
	return err
}

type outcome string

const (
	succeeded           outcome = "success"
	clientCanceled      outcome = "client_canceled"
	timedOut            outcome = "timeout"
	unreachable         outcome = "unreachable"
	modelMissing        outcome = "model_missing"
	upstreamUnavailable outcome = "upstream_502_504"
	otherFailure        outcome = "other_failure"
)

var probeOutcomes = []outcome{succeeded, timedOut, unreachable, modelMissing, otherFailure}

// client_canceled joins the legacy buckets in /v1/status without altering
// them; a downstream disconnect is never charged to the backend.
var chatOutcomes = []outcome{succeeded, clientCanceled, timedOut, unreachable, upstreamUnavailable, otherFailure}

type backendTelemetry struct {
	probes, chats map[outcome]uint64
	lastProbeOK   time.Time
	downSince     time.Time
	unavailable   time.Duration
	firstByte     timing
	total         timing
	usageSamples  uint64
	cachedSamples uint64
	cachedTokens  uint64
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
	CachedTokens          *uint64 `json:"cached_tokens"`
	CachedTokenSamples    uint64  `json:"cached_token_samples"`
	CachedTokensUnknown   uint64  `json:"cached_tokens_unknown"`
	OutputTokens          uint64  `json:"output_tokens"`
	TotalTokens           uint64  `json:"total_tokens"`
	DurationMS            float64 `json:"duration_ms"`
	OutputTokensPerSecond float64 `json:"output_tokens_per_second"`
}

type backendStatus struct {
	Name             string             `json:"name"`
	Model            string             `json:"model"`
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

type queueStatus struct {
	Wait       timingStatus      `json:"wait"`
	Rejections map[string]uint64 `json:"rejections"`
}

func (r *router) statusSnapshot() any {
	r.mu.Lock()
	defer r.mu.Unlock()
	now := time.Now()
	rejections := make(map[string]uint64, len(rejectionReasons))
	for _, reason := range rejectionReasons {
		rejections[string(reason)] = r.rejections[reason]
	}
	status := struct {
		StartedAt  time.Time       `json:"started_at"`
		ObservedAt time.Time       `json:"observed_at"`
		Queue      queueStatus     `json:"queue"`
		Backends   []backendStatus `json:"backends"`
	}{
		StartedAt: r.startedAt, ObservedAt: now,
		Queue:    queueStatus{Wait: r.queueWait.status(), Rejections: rejections},
		Backends: make([]backendStatus, 0, len(r.backends)),
	}
	for _, b := range r.backends {
		t := b.telemetry
		s := backendStatus{
			Name: b.Name, Model: b.Route, Up: b.healthy, UnavailableMS: milliseconds(t.unavailable),
			Probes: outcomeSnapshot(t.probes, probeOutcomes), Chats: outcomeSnapshot(t.chats, chatOutcomes),
			FirstByte: t.firstByte.status(), Total: t.total.status(),
			Usage: usageStatus{
				Samples: t.usageSamples, PromptTokens: t.promptTokens,
				CachedTokenSamples: t.cachedSamples, CachedTokensUnknown: t.chats[succeeded] - t.cachedSamples,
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
		if t.cachedSamples > 0 {
			s.Usage.CachedTokens = &t.cachedTokens
		}
		if t.outputTime > 0 {
			s.Usage.OutputTokensPerSecond = float64(t.outputTokens) / t.outputTime.Seconds()
		}
		status.Backends = append(status.Backends, s)
	}
	return status
}

func failureOutcome(err error) outcome {
	if errors.Is(err, context.Canceled) {
		return clientCanceled
	}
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
	Prompt        uint64  `json:"prompt_tokens"`
	Completion    *uint64 `json:"completion_tokens"`
	Total         uint64  `json:"total_tokens"`
	PromptDetails struct {
		Cached *uint64 `json:"cached_tokens"`
	} `json:"prompt_tokens_details"`
}

type responseObservation struct {
	io.ReadCloser
	stream           bool
	readTimeout      time.Duration
	firstOutputTimer *time.Timer
	cancel           context.CancelCauseFunc
	first            time.Time
	readErr          error
	streamError      bool
	usage            *tokenUsage
	cached           *uint64
	buffer           []byte
	skip             bool
}

func (o *responseObservation) Read(p []byte) (int, error) {
	if !o.first.IsZero() {
		timer := time.AfterFunc(o.readTimeout, func() { o.cancel(context.DeadlineExceeded) })
		defer timer.Stop()
	}
	n, err := o.ReadCloser.Read(p)
	if n > 0 {
		if o.first.IsZero() {
			o.firstOutputTimer.Stop()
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
	if event.Usage != nil {
		if event.Usage.Completion != nil {
			o.usage = event.Usage
		}
		if event.Usage.PromptDetails.Cached != nil {
			o.cached = event.Usage.PromptDetails.Cached
		}
	}
}

func (t *backendTelemetry) recordChat(result outcome, start time.Time, elapsed time.Duration, body *responseObservation) {
	t.chats[result]++
	t.total.add(elapsed)
	if !body.first.IsZero() {
		t.firstByte.add(body.first.Sub(start))
	}
	if result == succeeded && body.cached != nil {
		t.cachedSamples++
		t.cachedTokens += *body.cached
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
	args := os.Args[1:]
	checkOnly := len(args) == 2 && args[0] == "--check-config"
	if checkOnly {
		args = args[1:]
	}
	if len(args) != 1 {
		log.Fatal("usage: router [--check-config] CONFIG.json")
	}
	data, err := os.ReadFile(args[0])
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
	if checkOnly {
		fmt.Println("configuration valid")
		return
	}
	go r.maintain()
	server := &http.Server{
		Addr: cfg.Listen, Handler: r, ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout: 30 * time.Second, IdleTimeout: 90 * time.Second, MaxHeaderBytes: 16 << 10,
	}
	log.Fatal(server.ListenAndServe())
}

var _, tailnetIPv4, _ = net.ParseCIDR("100.64.0.0/10")
