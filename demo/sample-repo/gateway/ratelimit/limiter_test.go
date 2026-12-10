package ratelimit

import (
	"testing"
	"time"
)

func TestBurstThenRefill(t *testing.T) {
	l := NewLimiter(1, 2)
	now := time.Unix(0, 0)
	if !l.Allow("a", now) || !l.Allow("a", now) {
		t.Fatal("burst of 2 should be allowed")
	}
	if l.Allow("a", now) {
		t.Fatal("third request should be limited")
	}
	if !l.Allow("a", now.Add(time.Second)) {
		t.Fatal("bucket should refill after a second")
	}
}
