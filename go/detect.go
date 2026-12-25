package paxarc

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"regexp"
	"sort"
	"sync"
	"time"
)

const (
	detectDefaultWindow   = 60 * time.Second
	detectDefaultCooldown = 60 * time.Second
	detectCapacity        = 1024
	detectMaxCooldowns    = 60
)

var (
	detectIDRe     = regexp.MustCompile(`^[A-Za-z0-9_.:-]{1,128}$`)
	detectActionRe = regexp.MustCompile(`^[a-z][a-z0-9_.-]{0,47}$`)
)

// DetectConfig configures a PermissionMonitor.
type DetectConfig struct {
	Service       string
	Actions       []string
	Threshold     int
	Window        time.Duration
	Cooldown      time.Duration
	OnEvent       func(Event)
	Webhook       string
	WebhookClient *http.Client
}

type recentEntry struct {
	updated time.Time
	seen    map[string]time.Time
}

// PermissionMonitor tracks distinct denied actions per (workspace, account) pair
// over a sliding window and emits paxarc.permission_probe when the threshold is reached.
type PermissionMonitor struct {
	actions   map[string]struct{}
	threshold int
	window    time.Duration
	cooldown  time.Duration
	emitter   *emitter
	secret    []byte

	mu        sync.Mutex
	recent    map[string]*recentEntry
	cooldowns map[string]time.Time
	nowFunc   func() time.Time
}

// NewPermissionMonitor validates cfg and creates a PermissionMonitor.
func NewPermissionMonitor(cfg DetectConfig) (*PermissionMonitor, error) {
	if len(cfg.Actions) < 2 || len(cfg.Actions) > 32 {
		return nil, errors.New("paxarc: choose 2-32 distinct fixed action labels")
	}
	actionSet := make(map[string]struct{}, len(cfg.Actions))
	for _, a := range cfg.Actions {
		if !detectActionRe.MatchString(a) {
			return nil, errors.New("paxarc: action labels must match ^[a-z][a-z0-9_.-]{0,47}$")
		}
		if _, dup := actionSet[a]; dup {
			return nil, errors.New("paxarc: action labels must be distinct")
		}
		actionSet[a] = struct{}{}
	}
	threshold := cfg.Threshold
	if threshold == 0 {
		threshold = 4
	}
	if threshold < 2 || threshold > len(actionSet) {
		return nil, errors.New("paxarc: threshold must be between 2 and len(Actions)")
	}
	window := cfg.Window
	if window <= 0 {
		window = detectDefaultWindow
	}
	cooldown := cfg.Cooldown
	if cooldown <= 0 {
		cooldown = detectDefaultCooldown
	}

	em, err := newEmitter(cfg.Service, cfg.OnEvent, cfg.Webhook, cfg.WebhookClient)
	if err != nil {
		return nil, err
	}

	secret := make([]byte, 32)
	if _, err := rand.Read(secret); err != nil {
		return nil, err
	}

	return &PermissionMonitor{
		actions:   actionSet,
		threshold: threshold,
		window:    window,
		cooldown:  cooldown,
		emitter:   em,
		secret:    secret,
		recent:    make(map[string]*recentEntry),
		cooldowns: make(map[string]time.Time),
		nowFunc:   time.Now,
	}, nil
}

// GroupID returns a local 32-char hex correlation label scoped to this monitor's lifetime.
func (m *PermissionMonitor) GroupID(workspace, account string) string {
	if !detectIDRe.MatchString(workspace) || !detectIDRe.MatchString(account) {
		return ""
	}
	mac := hmac.New(sha256.New, m.secret)
	mac.Write([]byte(workspace))
	mac.Write([]byte{0})
	mac.Write([]byte(account))
	return hex.EncodeToString(mac.Sum(nil))[:32]
}

// RecordDenied records a denied action for (account, workspace).
// Returns true and emits paxarc.permission_probe when distinct denied actions in the
// sliding window reach the configured threshold (outside of cooldown).
func (m *PermissionMonitor) RecordDenied(account, workspace, action string) bool {
	if len(action) > 48 {
		return false
	}
	if _, ok := m.actions[action]; !ok {
		return false
	}
	group := m.GroupID(workspace, account)
	if group == "" {
		return false
	}

	m.mu.Lock()
	now := m.nowFunc()
	labels := m.observeLocked(group, action, now)
	m.mu.Unlock()

	if len(labels) == 0 {
		return false
	}

	windowSec := int(m.window.Seconds())
	if windowSec < 1 {
		windowSec = 1
	}
	m.emitter.emit(Event{
		Event:         EventPermissionProbe,
		Group:         group,
		Actions:       labels,
		Count:         len(labels),
		WindowSeconds: windowSec,
	})
	return true
}

func (m *PermissionMonitor) observeLocked(group, action string, now time.Time) []string {
	cutoff := now.Add(-m.window)
	cooldownCutoff := now.Add(-m.cooldown)

	for g, at := range m.cooldowns {
		if !at.After(cooldownCutoff) {
			delete(m.cooldowns, g)
		}
	}
	for g, entry := range m.recent {
		if !entry.updated.After(cutoff) {
			delete(m.recent, g)
		}
	}

	if _, cooling := m.cooldowns[group]; cooling {
		return nil
	}

	entry, ok := m.recent[group]
	if !ok {
		if len(m.recent) >= detectCapacity {
			m.evictOldestRecentLocked()
		}
		entry = &recentEntry{seen: make(map[string]time.Time)}
		m.recent[group] = entry
	}
	for label, at := range entry.seen {
		if !at.After(cutoff) {
			delete(entry.seen, label)
		}
	}
	entry.seen[action] = now
	entry.updated = now

	if len(entry.seen) >= m.threshold && len(m.cooldowns) < detectMaxCooldowns {
		labels := make([]string, 0, len(entry.seen))
		for label := range entry.seen {
			labels = append(labels, label)
		}
		sort.Strings(labels)
		delete(m.recent, group)
		m.cooldowns[group] = now
		return labels
	}
	return nil
}

func (m *PermissionMonitor) evictOldestRecentLocked() {
	var oldestKey string
	var oldestTime time.Time
	first := true
	for k, v := range m.recent {
		if first || v.updated.Before(oldestTime) {
			oldestKey = k
			oldestTime = v.updated
			first = false
		}
	}
	if !first {
		delete(m.recent, oldestKey)
	}
}
