package paxarc

import (
	"context"
	"encoding/json"
	"math"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestPassthroughUntouched(t *testing.T) {
	var events []Event
	mw, err := Middleware(Config{
		Service: "billing-api",
		Path:    "/_internal/recovery",
		OnEvent: func(e Event) { events = append(events, e) },
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}

	app := mw(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-App", "ok")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("hello world"))
	}))

	req := httptest.NewRequest(http.MethodGet, "/api/v1/health", nil)
	rec := httptest.NewRecorder()
	app.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK || rec.Body.String() != "hello world" {
		t.Fatalf("unexpected passthrough response: code=%d body=%q", rec.Code, rec.Body.String())
	}
	if rec.Header().Get("X-App") != "ok" {
		t.Fatalf("missing host header X-App")
	}
	if len(events) != 0 {
		t.Fatalf("expected 0 events on normal route, got %d", len(events))
	}

	// Optional features default to OFF: ?record=files, ?record=.env, ?record=tree return 404,
	// and /.env passes through without emitting file_probe.
	for _, q := range []string{"files", ".env", "tree"} {
		r := httptest.NewRequest(http.MethodGet, "/_internal/recovery?record="+q, nil)
		w := httptest.NewRecorder()
		app.ServeHTTP(w, r)
		if w.Code != http.StatusNotFound {
			t.Fatalf("expected 404 for disabled record=%s, got %d", q, w.Code)
		}
	}

	envReq := httptest.NewRequest(http.MethodGet, "/.env", nil)
	envRec := httptest.NewRecorder()
	app.ServeHTTP(envRec, envReq)
	if envRec.Code != http.StatusOK || envRec.Body.String() != "hello world" {
		t.Fatalf("expected /.env passthrough when FileProbeAlerts is off, got %d", envRec.Code)
	}
	if len(events) != 0 {
		t.Fatalf("expected 0 events when FileProbeAlerts is off, got %d", len(events))
	}
}

func TestConfigValidation(t *testing.T) {
	cases := []struct {
		name string
		cfg  Config
	}{
		{"empty service", Config{Service: "", Path: "/_decoy"}},
		{"invalid service", Config{Service: "bad service!", Path: "/_decoy"}},
		{"empty path", Config{Service: "api", Path: ""}},
		{"relative path", Config{Service: "api", Path: "decoy"}},
		{"trailing slash", Config{Service: "api", Path: "/_decoy/"}},
		{"notice equals path", Config{Service: "api", Path: "/_decoy", NoticePath: "/_decoy"}},
		{"invalid notice path", Config{Service: "api", Path: "/_decoy", NoticePath: "/bad path"}},
		{"duplicate ghost", Config{Service: "api", Path: "/_decoy", GhostPaths: []string{"/old", "/old"}}},
		{"ghost equals path", Config{Service: "api", Path: "/_decoy", GhostPaths: []string{"/_decoy"}}},
		{"too many ghosts", Config{Service: "api", Path: "/_decoy", GhostPaths: []string{"/g1", "/g2", "/g3", "/g4", "/g5", "/g6", "/g7", "/g8", "/g9"}}},
		{"negative tarpit", Config{Service: "api", Path: "/_decoy", TarpitSeconds: -1}},
		{"tarpit too high", Config{Service: "api", Path: "/_decoy", TarpitSeconds: 15.1}},
		{"tarpit NaN", Config{Service: "api", Path: "/_decoy", TarpitSeconds: math.NaN()}},
		{"tarpit Inf", Config{Service: "api", Path: "/_decoy", TarpitSeconds: math.Inf(1)}},
		{"tarpit max concurrent negative", Config{Service: "api", Path: "/_decoy", TarpitMaxConcurrent: -1}},
		{"tarpit max concurrent too high", Config{Service: "api", Path: "/_decoy", TarpitMaxConcurrent: 501}},
		{"http webhook rejected", Config{Service: "api", Path: "/_decoy", Webhook: "http://example.com/hook"}},
		{"webhook with credentials rejected", Config{Service: "api", Path: "/_decoy", Webhook: "https://user:pass@example.com/hook"}},
		{"webhook with fragment rejected", Config{Service: "api", Path: "/_decoy", Webhook: "https://example.com/hook#frag"}},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := Middleware(tc.cfg); err == nil {
				t.Fatalf("expected error for %s, got nil", tc.name)
			}
		})
	}
}

func TestNoticeRouteAndRedemption(t *testing.T) {
	var events []Event
	mw, err := Middleware(Config{
		Service:    "orders",
		Path:       "/_maint/recovery",
		NoticePath: "/_maint/notice",
		OnEvent:    func(e Event) { events = append(events, e) },
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}
	h := mw(http.NotFoundHandler())

	// GET notice route
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/_maint/notice", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf("notice status = %d, want 200", rec.Code)
	}
	var payload map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &payload); err != nil {
		t.Fatalf("unmarshal notice: %v", err)
	}
	if payload["recovery"] != "/_maint/recovery" {
		t.Fatalf("notice recovery = %v, want /_maint/recovery", payload["recovery"])
	}
	if rec.Header().Get("Cache-Control") != "private, no-store" {
		t.Fatalf("missing Cache-Control header")
	}
	if len(events) != 1 || events[0].Event != EventVisit || events[0].Path != "/_maint/notice" {
		t.Fatalf("unexpected notice events: %+v", events)
	}

	// POST redeem always returns 403 Access denied
	redeemReq := httptest.NewRequest(http.MethodPost, "/_maint/recovery", nil)
	redeemReq.Header.Set("X-Recovery-Action", "redeem")
	redeemReq.Header.Set("X-Recovery-Code", "rcv_deadbeef")
	redeemRec := httptest.NewRecorder()
	h.ServeHTTP(redeemRec, redeemReq)
	if redeemRec.Code != http.StatusForbidden {
		t.Fatalf("redeem status = %d, want 403", redeemRec.Code)
	}
	if !strings.Contains(redeemRec.Body.String(), "Access denied") {
		t.Fatalf("redeem body = %q, want Access denied", redeemRec.Body.String())
	}
	if len(events) != 2 || events[1].Event != EventCanary {
		t.Fatalf("expected paxarc.canary event, got %+v", events)
	}
	rawEv, _ := json.Marshal(events[1])
	if strings.Contains(string(rawEv), "rcv_deadbeef") {
		t.Fatalf("redeem event must never log submitted code: %s", rawEv)
	}
}

func TestDecoyFilesEnvAndDecoyKey(t *testing.T) {
	seed := strings.Repeat("ab", 32)
	var keyEvents []Event
	dk, err := NewDecoyKey(
		"vault-api",
		seed,
		WithPlacement("dotenv"),
		WithKeyOnEvent(func(e Event) { keyEvents = append(keyEvents, e) }),
	)
	if err != nil {
		t.Fatalf("NewDecoyKey() error = %v", err)
	}
	// Verify deterministic generation
	dk2, err := NewDecoyKey("vault-api", seed, WithPlacement("dotenv"))
	if err != nil {
		t.Fatalf("NewDecoyKey() second error = %v", err)
	}
	if dk.Value() != dk2.Value() {
		t.Fatalf("DecoyKey not deterministic: %q != %q", dk.Value(), dk2.Value())
	}
	if !strings.HasPrefix(dk.Value(), "mtk_") || len(dk.Value()) != 68 {
		t.Fatalf("unexpected DecoyKey format: %q", dk.Value())
	}

	var mwEvents []Event
	mw, err := Middleware(Config{
		Service:    "vault-api",
		Path:       "/_maint/recover",
		DecoyFiles: true,
		DecoyEnv:   true,
		DecoyKey:   dk,
		OnEvent:    func(e Event) { mwEvents = append(mwEvents, e) },
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}
	h := mw(http.NotFoundHandler())

	// Check DecoyFiles index and config.json
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/_maint/recover?record=files", nil))
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "config.json") {
		t.Fatalf("unexpected files index: code=%d body=%s", rec.Code, rec.Body.String())
	}

	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/_maint/recover?record=config.json", nil))
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), dk.Value()) {
		t.Fatalf("config.json should embed decoy key: code=%d body=%s", rec.Code, rec.Body.String())
	}

	// Check DecoyEnv .env and credentials.json
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/_maint/recover?record=.env", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf(".env status = %d", rec.Code)
	}
	var envPayload struct {
		Content string            `json:"content"`
		Data    map[string]string `json:"data"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &envPayload); err != nil {
		t.Fatalf("unmarshal .env: %v", err)
	}
	embedded := envPayload.Data["MAINTENANCE_API_KEY"]
	if embedded != dk.Value() || !strings.Contains(envPayload.Content, dk.Value()) {
		t.Fatalf(".env missing embedded DecoyKey")
	}

	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/_maint/recover?record=credentials.json", nil))
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), dk.Value()) {
		t.Fatalf("credentials.json missing embedded DecoyKey: code=%d", rec.Code)
	}

	// Observe constant-time match on embedded key
	if dk.Observe("mtk_"+strings.Repeat("00", 32), "dotenv") {
		t.Fatalf("Observe matched wrong key")
	}
	if len(keyEvents) != 0 {
		t.Fatalf("wrong key should not emit event")
	}
	if !dk.Observe(embedded, "dotenv") {
		t.Fatalf("Observe did not match embedded decoy key")
	}
	if len(keyEvents) != 1 || keyEvents[0].Event != EventDecoyKey || keyEvents[0].Resource != "dotenv" {
		t.Fatalf("unexpected decoy key event: %+v", keyEvents)
	}
	rawKeyEv, _ := json.Marshal(keyEvents[0])
	if strings.Contains(string(rawKeyEv), dk.Value()) {
		t.Fatalf("decoy key event leaked credential: %s", rawKeyEv)
	}
}

func TestRecursiveTreeDeterminismAndDepthCap(t *testing.T) {
	var events []Event
	mw, err := Middleware(Config{
		Service:       "repo-svc",
		Path:          "/_decoy/tree",
		RecursiveTree: true,
		OnEvent:       func(e Event) { events = append(events, e) },
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}
	h := mw(http.NotFoundHandler())

	fetch := func(target string) (int, []byte, map[string]any) {
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, target, nil))
		var m map[string]any
		_ = json.Unmarshal(rec.Body.Bytes(), &m)
		return rec.Code, rec.Body.Bytes(), m
	}

	code1, body1, page1 := fetch("/_decoy/tree?record=tree")
	code2, body2, _ := fetch("/_decoy/tree?record=tree")
	if code1 != http.StatusOK || code2 != http.StatusOK {
		t.Fatalf("tree root status = %d / %d", code1, code2)
	}
	if string(body1) != string(body2) {
		t.Fatalf("tree root not deterministic")
	}
	if len(body1) >= 1024 {
		t.Fatalf("tree root body too large: %d bytes", len(body1))
	}
	if len(events) < 1 || events[0].Event != EventLabyrinth {
		t.Fatalf("expected paxarc.labyrinth event, got %+v", events)
	}

	// Walk down to max depth 12
	cur := page1
	for d := 0; d < TreeMaxDepth; d++ {
		if int(cur["depth"].(float64)) != d {
			t.Fatalf("expected depth %d, got %v", d, cur["depth"])
		}
		links := cur["links"].(map[string]any)
		var nextURL string
		for _, v := range links {
			nextURL = v.(string)
			break
		}
		code, raw, nextPage := fetch(nextURL)
		if code != http.StatusOK {
			t.Fatalf("depth %d fetch failed: %d", d+1, code)
		}
		if len(raw) >= 1024 {
			t.Fatalf("depth %d response exceeded 1024 bytes: %d", d+1, len(raw))
		}
		cur = nextPage
	}

	if int(cur["depth"].(float64)) != TreeMaxDepth {
		t.Fatalf("expected final depth %d, got %v", TreeMaxDepth, cur["depth"])
	}
	leafLinks := cur["links"].(map[string]any)
	if leafLinks["root"] != "/_decoy/tree?record=tree" {
		t.Fatalf("leaf node should link back to root, got %v", leafLinks)
	}

	// Depth 13 must be rejected with 404
	code13, _, _ := fetch("/_decoy/tree?record=tree.13.abcdef012345")
	if code13 != http.StatusNotFound {
		t.Fatalf("depth 13 should return 404, got %d", code13)
	}
}

func TestGhostPaths(t *testing.T) {
	var events []Event
	mw, err := Middleware(Config{
		Service:    "edge",
		Path:       "/_decoy",
		GhostPaths: []string{"/v1/admin/export", "/v1/debug/vars"},
		OnEvent:    func(e Event) { events = append(events, e) },
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}
	h := mw(http.NotFoundHandler())

	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/v1/admin/export", nil))
	if rec.Code != http.StatusGone {
		t.Fatalf("ghost GET status = %d, want 410", rec.Code)
	}
	if len(events) != 1 || events[0].Event != EventGhost || events[0].Path != "/v1/admin/export" || events[0].Method != "GET" {
		t.Fatalf("unexpected ghost GET event: %+v", events)
	}

	rec2 := httptest.NewRecorder()
	h.ServeHTTP(rec2, httptest.NewRequest(http.MethodPost, "/v1/debug/vars", nil))
	if rec2.Code != http.StatusGone {
		t.Fatalf("ghost POST status = %d, want 410", rec2.Code)
	}
	if len(events) != 2 || events[1].Event != EventGhostAction || events[1].Method != "POST" {
		t.Fatalf("unexpected ghost POST event: %+v", events)
	}
}

func TestFileProbeAlerts(t *testing.T) {
	var mu sync.Mutex
	var events []Event
	mw, err := Middleware(Config{
		Service:         "web",
		Path:            "/_decoy",
		FileProbeAlerts: true,
		OnEvent: func(e Event) {
			mu.Lock()
			events = append(events, e)
			mu.Unlock()
		},
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}

	hostCalled := false
	h := mw(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hostCalled = true
		w.WriteHeader(http.StatusNotFound)
	}))

	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/.env.production", nil))
	if !hostCalled || rec.Code != http.StatusNotFound {
		t.Fatalf("FileProbeAlerts must pass through to host handler: called=%v code=%d", hostCalled, rec.Code)
	}

	mu.Lock()
	defer mu.Unlock()
	if len(events) != 1 {
		t.Fatalf("expected 1 file_probe event, got %d", len(events))
	}
	ev := events[0]
	if ev.Event != EventFileProbe || ev.Resource != "environment" {
		t.Fatalf("unexpected file_probe event: %+v", ev)
	}
	if ev.Path != "" {
		t.Fatalf("file_probe event must omit raw Path, got %q", ev.Path)
	}
	raw, _ := json.Marshal(ev)
	if strings.Contains(string(raw), ".env") {
		t.Fatalf("file_probe JSON must not contain raw path: %s", raw)
	}
}

func TestTarpitDelayCapAndCancellation(t *testing.T) {
	mw, err := Middleware(Config{
		Service:             "slow-svc",
		Path:                "/_decoy",
		TarpitSeconds:       0.12,
		TarpitMaxConcurrent: 1,
		OnEvent:             func(Event) {},
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}
	h := mw(http.NotFoundHandler())

	// 1. First request occupies the single tarpit slot (~120ms).
	//    Concurrent second request must fall back immediately (<40ms).
	var wg sync.WaitGroup
	wg.Add(1)
	started := make(chan struct{})
	var firstDur time.Duration
	go func() {
		defer wg.Done()
		close(started)
		start := time.Now()
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/_decoy", nil))
		firstDur = time.Since(start)
	}()
	<-started
	time.Sleep(25 * time.Millisecond)

	startSecond := time.Now()
	rec2 := httptest.NewRecorder()
	h.ServeHTTP(rec2, httptest.NewRequest(http.MethodGet, "/_decoy", nil))
	secondDur := time.Since(startSecond)
	wg.Wait()

	if firstDur < 90*time.Millisecond {
		t.Fatalf("first tarpit request finished too quickly: %v", firstDur)
	}
	if secondDur > 60*time.Millisecond {
		t.Fatalf("capped second request should fall back immediately, took %v", secondDur)
	}
	if rec2.Code != http.StatusOK {
		t.Fatalf("second request status = %d, want 200", rec2.Code)
	}

	// 2. Context cancellation wakes tarpit immediately.
	ctx, cancel := context.WithTimeout(context.Background(), 25*time.Millisecond)
	defer cancel()
	req3 := httptest.NewRequest(http.MethodGet, "/_decoy", nil).WithContext(ctx)
	startCancel := time.Now()
	rec3 := httptest.NewRecorder()
	h.ServeHTTP(rec3, req3)
	cancelDur := time.Since(startCancel)
	if cancelDur > 80*time.Millisecond {
		t.Fatalf("cancelled request should abort tarpit promptly, took %v", cancelDur)
	}
}

func TestPermissionMonitorThresholdAndCooldown(t *testing.T) {
	var events []Event
	mon, err := NewPermissionMonitor(DetectConfig{
		Service:   "iam-api",
		Actions:   []string{"billing.read", "keys.rotate", "audit.export", "users.delete"},
		Threshold: 3,
		Window:    60 * time.Second,
		Cooldown:  60 * time.Second,
		OnEvent:   func(e Event) { events = append(events, e) },
	})
	if err != nil {
		t.Fatalf("NewPermissionMonitor() error = %v", err)
	}

	now := time.Date(2026, 12, 25, 12, 0, 0, 0, time.UTC)
	mon.nowFunc = func() time.Time { return now }

	// Repeated same action does not trigger threshold
	if mon.RecordDenied("acct-1", "ws-1", "billing.read") {
		t.Fatal("should not trigger on 1st action")
	}
	if mon.RecordDenied("acct-1", "ws-1", "billing.read") {
		t.Fatal("should not trigger on duplicate action")
	}
	if mon.RecordDenied("acct-1", "ws-1", "keys.rotate") {
		t.Fatal("should not trigger on 2nd distinct action")
	}
	// 3rd distinct action triggers!
	if !mon.RecordDenied("acct-1", "ws-1", "audit.export") {
		t.Fatal("expected trigger on 3rd distinct action")
	}
	if len(events) != 1 {
		t.Fatalf("expected 1 permission_probe event, got %d", len(events))
	}
	ev := events[0]
	if ev.Event != EventPermissionProbe || ev.Count != 3 || ev.WindowSeconds != 60 || len(ev.Group) != 32 {
		t.Fatalf("unexpected permission_probe event: %+v", ev)
	}
	if strings.Join(ev.Actions, ",") != "audit.export,billing.read,keys.rotate" {
		t.Fatalf("expected sorted actions, got %v", ev.Actions)
	}

	// During cooldown, further denials do not re-trigger
	now = now.Add(30 * time.Second)
	for _, a := range []string{"billing.read", "keys.rotate", "users.delete"} {
		if mon.RecordDenied("acct-1", "ws-1", a) {
			t.Fatalf("should not trigger during cooldown")
		}
	}

	// After cooldown expires, a fresh burst triggers again
	now = now.Add(35 * time.Second)
	mon.RecordDenied("acct-1", "ws-1", "billing.read")
	mon.RecordDenied("acct-1", "ws-1", "keys.rotate")
	if !mon.RecordDenied("acct-1", "ws-1", "users.delete") {
		t.Fatalf("expected trigger after cooldown expired")
	}
	if len(events) != 2 {
		t.Fatalf("expected 2 events after cooldown, got %d", len(events))
	}
}

func TestEventJSONSchemaAndWebhook(t *testing.T) {
	received := make(chan Event, 1)
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var ev Event
		if err := json.NewDecoder(r.Body).Decode(&ev); err == nil {
			received <- ev
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer srv.Close()

	var captured Event
	mw, err := Middleware(Config{
		Service:       "checkout-api",
		Path:          "/_decoy",
		Webhook:       srv.URL + "/alerts",
		WebhookClient: srv.Client(),
		OnEvent:       func(e Event) { captured = e },
	})
	if err != nil {
		t.Fatalf("Middleware() error = %v", err)
	}

	h := mw(http.NotFoundHandler())
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/_decoy", nil))

	raw, err := json.Marshal(captured)
	if err != nil {
		t.Fatalf("marshal event: %v", err)
	}
	var m map[string]any
	if err := json.Unmarshal(raw, &m); err != nil {
		t.Fatalf("unmarshal event map: %v", err)
	}

	if int(m["schema_version"].(float64)) != 1 {
		t.Fatalf("schema_version = %v, want 1", m["schema_version"])
	}
	if m["event"] != EventVisit {
		t.Fatalf("event = %v, want %s", m["event"], EventVisit)
	}
	if m["service"] != "checkout-api" {
		t.Fatalf("service = %v, want checkout-api", m["service"])
	}
	idRe := regexp.MustCompile(`^[a-f0-9]{32}$`)
	if !idRe.MatchString(m["id"].(string)) {
		t.Fatalf("invalid id format: %v", m["id"])
	}
	tsRe := regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$`)
	if !tsRe.MatchString(m["occurred_at"].(string)) || !tsRe.MatchString(m["at"].(string)) {
		t.Fatalf("invalid timestamp format: occurred_at=%v at=%v", m["occurred_at"], m["at"])
	}

	select {
	case whEv := <-received:
		if whEv.ID != captured.ID || whEv.Service != "checkout-api" {
			t.Fatalf("webhook payload mismatch: %+v", whEv)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("timed out waiting for async webhook delivery")
	}
}
