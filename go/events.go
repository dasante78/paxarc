package paxarc

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sync"
	"time"
)

const (
	// SchemaVersion is the Paxarc structured event schema version.
	SchemaVersion = 1

	EventVisit           = "paxarc.visit"
	EventFile            = "paxarc.file"
	EventLabyrinth       = "paxarc.labyrinth"
	EventGhost           = "paxarc.ghost"
	EventGhostAction     = "paxarc.ghost_action"
	EventFileProbe       = "paxarc.file_probe"
	EventDecoyKey        = "paxarc.decoy_key"
	EventPermissionProbe = "paxarc.permission_probe"
	EventCanary          = "paxarc.canary"
)

var (
	serviceRe = regexp.MustCompile(`^[A-Za-z0-9_.-]{1,80}$`)
	pathRe    = regexp.MustCompile(`^(/[a-zA-Z0-9_-]+)+$`)
)

// Event represents a structured Paxarc security telemetry event.
// Events never include credentials, request bodies, or raw probed paths.
type Event struct {
	SchemaVersion int      `json:"schema_version"`
	Event         string   `json:"event"`
	ID            string   `json:"id"`
	Service       string   `json:"service"`
	OccurredAt    string   `json:"occurred_at"`
	At            string   `json:"at"`
	Path          string   `json:"path,omitempty"`
	Resource      string   `json:"resource,omitempty"`
	Method        string   `json:"method,omitempty"`
	Group         string   `json:"group,omitempty"`
	Actions       []string `json:"actions,omitempty"`
	Count         int      `json:"count,omitempty"`
	WindowSeconds int      `json:"window_seconds,omitempty"`
}

func validateService(service string) error {
	if !serviceRe.MatchString(service) {
		return errors.New("paxarc: service must match ^[A-Za-z0-9_.-]{1,80}$")
	}
	return nil
}

func validatePath(p string) error {
	if len(p) > 128 || !pathRe.MatchString(p) {
		return errors.New("paxarc: path must be an unused absolute path without trailing slash (max 128 chars)")
	}
	return nil
}

func validateWebhook(raw string) (*url.URL, error) {
	if raw == "" {
		return nil, nil
	}
	u, err := url.Parse(raw)
	if err != nil {
		return nil, fmt.Errorf("paxarc: invalid webhook URL: %w", err)
	}
	if u.Scheme != "https" || u.Hostname() == "" || u.User != nil || u.Fragment != "" || u.Port() == "0" {
		return nil, errors.New("paxarc: webhook must be an HTTPS URL without credentials or fragment")
	}
	return u, nil
}

func newEventID() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	return hex.EncodeToString(b[:])
}

func formatTimestamp(t time.Time) string {
	return t.UTC().Format("2006-01-02T15:04:05.000Z")
}

type emitter struct {
	service    string
	onEvent    func(Event)
	webhookURL string
	client     *http.Client
	slots      chan struct{}
	stderrMu   sync.Mutex
}

func newEmitter(service string, onEvent func(Event), webhook string, client *http.Client) (*emitter, error) {
	if err := validateService(service); err != nil {
		return nil, err
	}
	u, err := validateWebhook(webhook)
	if err != nil {
		return nil, err
	}
	e := &emitter{
		service: service,
		onEvent: onEvent,
		slots:   make(chan struct{}, 8),
	}
	if u != nil {
		e.webhookURL = u.String()
		if client != nil {
			e.client = client
		} else {
			e.client = &http.Client{Timeout: 3 * time.Second}
		}
	}
	return e, nil
}

func (e *emitter) emit(ev Event) {
	now := formatTimestamp(time.Now())
	ev.SchemaVersion = SchemaVersion
	if ev.ID == "" {
		ev.ID = newEventID()
	}
	ev.Service = e.service
	ev.OccurredAt = now
	ev.At = now

	if e.onEvent != nil {
		e.onEvent(ev)
	} else {
		e.logStderr(ev)
	}

	if e.webhookURL != "" {
		e.postWebhookAsync(ev)
	}
}

func (e *emitter) logStderr(ev Event) {
	data, err := json.Marshal(ev)
	if err != nil {
		return
	}
	data = append(data, '\n')
	e.stderrMu.Lock()
	_, _ = os.Stderr.Write(data)
	e.stderrMu.Unlock()
}

func (e *emitter) postWebhookAsync(ev Event) {
	data, err := json.Marshal(ev)
	if err != nil {
		return
	}
	select {
	case e.slots <- struct{}{}:
	default:
		// Webhook delivery queue is full; drop without blocking the caller.
		return
	}
	go func() {
		defer func() { <-e.slots }()
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, e.webhookURL, bytes.NewReader(data))
		if err != nil {
			return
		}
		req.Header.Set("Content-Type", "application/json")
		resp, err := e.client.Do(req)
		if err != nil {
			return
		}
		_ = resp.Body.Close()
	}()
}
