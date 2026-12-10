package main

import (
	"log"
	"net/http"
	"time"

	"acme/gateway/auth"
	"acme/gateway/health"
	"acme/gateway/proxy"
	"acme/gateway/ratelimit"
)

func main() {
	limiter := ratelimit.NewLimiter(20, 40)
	upstream := proxy.New("http://orders:8080", 3)
	mux := http.NewServeMux()
	mux.Handle("/healthz", health.Handler())
	mux.Handle("/", limiter.Middleware(auth.RequireJWT([]byte("dev-only-secret"), upstream)))
	srv := &http.Server{Addr: ":8000", Handler: mux, ReadTimeout: 10 * time.Second}
	log.Fatal(srv.ListenAndServe())
}
