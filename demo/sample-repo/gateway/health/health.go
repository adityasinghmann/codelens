// Package health exposes a liveness endpoint for the load balancer.
package health

import (
	"encoding/json"
	"net/http"
	"time"
)

var started = time.Now()

// Handler reports that the gateway is up and for how long.
func Handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"ok": true, "uptime_s": int(time.Since(started).Seconds())})
	})
}
