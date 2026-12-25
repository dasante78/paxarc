package paxarc

import (
	"context"
	"errors"
	"math"
	"time"
)

const (
	// MaxTarpitSeconds is the maximum permitted tarpit delay in seconds.
	MaxTarpitSeconds = 15
	// MaxTarpitConcurrent is the maximum permitted concurrent tarpit slots.
	MaxTarpitConcurrent = 500
	// DefaultTarpitMaxConcurrent is used when TarpitMaxConcurrent is zero.
	DefaultTarpitMaxConcurrent = 50
)

// tarpit implements a bounded async delay with a strict concurrency cap.
// When all slots are occupied, Wait falls back immediately with zero wait.
type tarpit struct {
	delay time.Duration
	sem   chan struct{}
}

func newTarpit(seconds float64, maxConcurrent int) (*tarpit, error) {
	if math.IsNaN(seconds) || math.IsInf(seconds, 0) || seconds < 0 || seconds > MaxTarpitSeconds {
		return nil, errors.New("paxarc: TarpitSeconds must be between 0 and 15")
	}
	if maxConcurrent == 0 {
		maxConcurrent = DefaultTarpitMaxConcurrent
	}
	if maxConcurrent < 1 || maxConcurrent > MaxTarpitConcurrent {
		return nil, errors.New("paxarc: TarpitMaxConcurrent must be between 1 and 500")
	}
	if seconds == 0 {
		return nil, nil
	}
	return &tarpit{
		delay: time.Duration(seconds * float64(time.Second)),
		sem:   make(chan struct{}, maxConcurrent),
	}, nil
}

// wait holds a concurrency slot for t.delay or until ctx is cancelled.
// Returns true if the full delay elapsed, or false if the cap was full or ctx ended early.
func (t *tarpit) wait(ctx context.Context) bool {
	if t == nil || t.delay <= 0 {
		return false
	}
	select {
	case t.sem <- struct{}{}:
		defer func() { <-t.sem }()
	default:
		return false
	}

	timer := time.NewTimer(t.delay)
	defer timer.Stop()

	select {
	case <-timer.C:
		return true
	case <-ctx.Done():
		return false
	}
}
