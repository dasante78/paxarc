package paxarc

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"regexp"
	"sync"
	"time"
)

var (
	placementRe = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,32}$`)
	seedHexRe   = regexp.MustCompile(`^[0-9a-f]{64}$`)
)

// KeyOption configures a DecoyKey.
type KeyOption func(*keyOptions)

type keyOptions struct {
	placement     string
	onEvent       func(Event)
	webhook       string
	webhookClient *http.Client
	cooldown      time.Duration
}

// WithPlacement sets the placement label recorded in paxarc.decoy_key events.
func WithPlacement(placement string) KeyOption {
	return func(o *keyOptions) {
		o.placement = placement
	}
}

// WithKeyOnEvent sets a custom event callback for DecoyKey alerts.
func WithKeyOnEvent(fn func(Event)) KeyOption {
	return func(o *keyOptions) {
		o.onEvent = fn
	}
}

// WithKeyWebhook sets an optional HTTPS webhook for DecoyKey alerts.
func WithKeyWebhook(webhook string) KeyOption {
	return func(o *keyOptions) {
		o.webhook = webhook
	}
}

// WithKeyWebhookClient sets a custom HTTP client for DecoyKey webhook delivery.
func WithKeyWebhookClient(client *http.Client) KeyOption {
	return func(o *keyOptions) {
		o.webhookClient = client
	}
}

// WithKeyCooldown overrides the default 60-second alert cooldown on a DecoyKey.
func WithKeyCooldown(d time.Duration) KeyOption {
	return func(o *keyOptions) {
		o.cooldown = d
	}
}

// DecoyKey is an inert inventory marker derived deterministically from a service name,
// placement label, and 32-byte hex seed. Only observe candidates the host has already rejected.
type DecoyKey struct {
	value     string
	placement string
	emitter   *emitter
	cooldown  time.Duration
	mu        sync.Mutex
	nextAlert time.Time
}

// NewDecoyKey creates a deterministic inert decoy key.
// If seed is empty, a random 32-byte seed is generated.
func NewDecoyKey(service, seed string, opts ...KeyOption) (*DecoyKey, error) {
	cfg := keyOptions{
		placement: "maintenance",
		cooldown:  60 * time.Second,
	}
	for _, opt := range opts {
		if opt != nil {
			opt(&cfg)
		}
	}
	if !placementRe.MatchString(cfg.placement) {
		return nil, errors.New("paxarc: placement must match ^[a-zA-Z0-9_-]{1,32}$")
	}
	if seed == "" {
		var raw [32]byte
		if _, err := rand.Read(raw[:]); err != nil {
			return nil, fmt.Errorf("paxarc: generate seed: %w", err)
		}
		seed = hex.EncodeToString(raw[:])
	}
	if !seedHexRe.MatchString(seed) {
		return nil, errors.New("paxarc: seed must be a 32-byte lowercase hex string (64 chars)")
	}
	seedBytes, err := hex.DecodeString(seed)
	if err != nil {
		return nil, fmt.Errorf("paxarc: decode seed: %w", err)
	}
	em, err := newEmitter(service, cfg.onEvent, cfg.webhook, cfg.webhookClient)
	if err != nil {
		return nil, err
	}

	mac := hmac.New(sha256.New, seedBytes)
	_, _ = fmt.Fprintf(mac, "paxarc:inventory:v1:%s:%s", service, cfg.placement)
	value := "mtk_" + hex.EncodeToString(mac.Sum(nil))

	return &DecoyKey{
		value:     value,
		placement: cfg.placement,
		emitter:   em,
		cooldown:  cfg.cooldown,
	}, nil
}

// Value returns the inert decoy key string for placement in fictional inventory.
// Never register this value with a real credential issuer.
func (k *DecoyKey) Value() string {
	return k.value
}

// Placement returns the configured placement label.
func (k *DecoyKey) Placement() string {
	return k.placement
}

// Observe compares candidate against the decoy key in constant time.
// When matched, it emits a paxarc.decoy_key event (without logging any credential)
// and returns true.
func (k *DecoyKey) Observe(candidate, placement string) bool {
	if len(candidate) != len(k.value) || !isASCII(candidate) {
		return false
	}
	if subtle.ConstantTimeCompare([]byte(k.value), []byte(candidate)) != 1 {
		return false
	}

	res := k.placement
	if placement != "" && placementRe.MatchString(placement) {
		res = placement
	}

	k.mu.Lock()
	now := time.Now()
	shouldEmit := !now.Before(k.nextAlert)
	if shouldEmit {
		k.nextAlert = now.Add(k.cooldown)
	}
	k.mu.Unlock()

	if shouldEmit {
		k.emitter.emit(Event{
			Event:    EventDecoyKey,
			Resource: res,
		})
	}
	return true
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] > 0x7f {
			return false
		}
	}
	return true
}
