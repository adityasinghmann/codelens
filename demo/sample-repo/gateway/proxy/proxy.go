// Package proxy forwards requests to the orders service.
package proxy

import (
	"net/http"
	"net/http/httputil"
	"net/url"
	"time"
)

// RetryingTransport retries idempotent requests (GET, HEAD) that fail with a
// network error or a 502/503/504 from upstream, waiting longer each time.
type RetryingTransport struct {
	Base    http.RoundTripper
	Retries int
}

func (t *RetryingTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	idempotent := req.Method == http.MethodGet || req.Method == http.MethodHead
	var resp *http.Response
	var err error
	for attempt := 0; ; attempt++ {
		resp, err = t.Base.RoundTrip(req)
		retryable := err != nil || (resp != nil && resp.StatusCode >= 502 && resp.StatusCode <= 504)
		if !idempotent || !retryable || attempt >= t.Retries {
			return resp, err
		}
		time.Sleep(time.Duration(100<<attempt) * time.Millisecond)
	}
}

// New builds a reverse proxy to target with retries for idempotent requests.
func New(target string, retries int) http.Handler {
	u, _ := url.Parse(target)
	p := httputil.NewSingleHostReverseProxy(u)
	p.Transport = &RetryingTransport{Base: http.DefaultTransport, Retries: retries}
	return p
}
