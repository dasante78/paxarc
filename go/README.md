# Paxarc Go Middleware

Zero-dependency Go `net/http` middleware for [Paxarc](https://paxarc.com) — inert decoys, sensitive file probe alerts, deterministic decoy keys, recursive virtual trees, bounded async tarpits, and permission-probing monitors.

- **Go stdlib only** (Go 1.22+, zero external dependencies)
- **Safe by default**: all optional features default to OFF; normal application routes are passed through untouched
- **Framework agnostic**: standard `func(http.Handler) http.Handler` compatible with `net/http`, **Chi**, **Gin**, **Echo**, and **Gorilla Mux**

## Installation

```bash
go get github.com/dasante78/paxarc/go
```

## Quick Start (`net/http`)

```go
package main

import (
	"log"
	"net/http"

	paxarc "github.com/dasante78/paxarc/go"
)

func main() {
	key, err := paxarc.NewDecoyKey("billing-api", "", paxarc.WithPlacement("dotenv"))
	if err != nil {
		log.Fatal(err)
	}

	mw, err := paxarc.Middleware(paxarc.Config{
		Service:             "billing-api",
		Path:                "/_maintenance/recovery",
		NoticePath:          "/_maintenance/notice",
		GhostPaths:          []string{"/v1/admin/export"},
		DecoyFiles:          true,
		DecoyEnv:            true,
		RecursiveTree:       true,
		FileProbeAlerts:     true,
		DecoyKey:            key,
		TarpitSeconds:       2,
		TarpitMaxConcurrent: 50,
	})
	if err != nil {
		log.Fatal(err)
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("ok"))
	})

	log.Fatal(http.ListenAndServe(":8080", mw(mux)))
}
```

## Framework Integration

### Chi

```go
r := chi.NewRouter()
mw, err := paxarc.Middleware(paxarc.Config{
	Service:         "orders-api",
	Path:            "/_internal/recovery",
	FileProbeAlerts: true,
})
if err != nil {
	log.Fatal(err)
}
r.Use(mw)
```

### Gin

Wrap the Gin engine with the standard `net/http` middleware before passing it to `http.Server`:

```go
engine := gin.Default()
engine.GET("/health", func(c *gin.Context) {
	c.String(http.StatusOK, "ok")
})

mw, err := paxarc.Middleware(paxarc.Config{
	Service:         "orders-api",
	Path:            "/_internal/recovery",
	FileProbeAlerts: true,
})
if err != nil {
	log.Fatal(err)
}

srv := &http.Server{
	Addr:    ":8080",
	Handler: mw(engine),
}
log.Fatal(srv.ListenAndServe())
```

### Echo

Use `echo.WrapMiddleware` to mount Paxarc directly on Echo:

```go
e := echo.New()
mw, err := paxarc.Middleware(paxarc.Config{
	Service:         "orders-api",
	Path:            "/_internal/recovery",
	FileProbeAlerts: true,
})
if err != nil {
	log.Fatal(err)
}
e.Use(echo.WrapMiddleware(mw))
```

## Decoy Keys & Permission Monitoring

```go
// 1. Observe only credentials your auth layer has already rejected:
if decoyKey.Observe(rejectedToken, "dotenv") {
	// Paxarc emits paxarc.decoy_key without logging the token value.
}

// 2. Track distinct denied actions per (account, workspace) in a sliding window:
mon, err := paxarc.NewPermissionMonitor(paxarc.DetectConfig{
	Service:   "billing-api",
	Actions:   []string{"billing.read", "keys.rotate", "audit.export", "users.delete"},
	Threshold: 3,
})
if err != nil {
	log.Fatal(err)
}
// Call after your authorization check returns 403:
mon.RecordDenied(accountID, workspaceID, "audit.export")
```
